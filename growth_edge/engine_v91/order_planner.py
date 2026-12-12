"""③ 寄付き前の発注計画・資金予約(Ver.9.1.1第3回独立監査前・必須検収指示1章・3章対応)。

第2回独立監査が確認した2件の実行時不具合と、Ver.9.1.1指示が残存を指摘した1件を、
このモジュール内に閉じて修正する:

1. 「寄付き前の注文数量」(発注時刻より後の情報を使っていた): 既存建玉の評価損益を
   "当日始値"で評価して新規発注の資金判定に使っていたため、別銘柄の当日始値が
   新規発注の数量を変えてしまっていた。本モジュールのcompute_preopen_equity_snapshot()
   は、既存建玉の評価に「前営業日終値」のみを使う。

2. 「予定損失2%・合計4%」(スリッページ・最大保有期間の金利を含めず予定リスクを
   過小算定していた)→ Ver.9.1で一度修正したが、Ver.9.1.1指示3章は「前日価格基準の
   想定約定額ではなく、許容する最大買付価格での費用込み損失を予約すること」を
   追加で要求した。plan_order()は、`max_buy_price_jpy`を**先に確定**(前営業日終値
   から計算した当日の値幅制限上限価格、execution_model.limit_up_price。呼値・
   値幅制限という既存の公式テーブルに基づく、新たな推測値は導入しない)し、その
   価格で約定した場合の費用込み最悪ケース損失が予算を超えないように株数を決める
   (旧版は逆に、通常ケースで株数を決めてから"その株数が予算を使い切る価格"を
   max_buy_price_jpyとして逆算していたため、"許容する上限価格"という意味を
   持っていなかった)。これにより、ギャップアップが値幅制限の上限に達しても
   (通常の売買では物理的にそれ以上は発生しない)、予約した予算を超えることが
   ない。これとは別に、ギャップが無い通常想定での参考値(typical_case_*)も
   保持し、「通常想定のストップ約定と、ギャップ・売却不能による超過損失を
   区別する」(指示書3章)。

3. 同一寄付きの資金予約の流用禁止・満席時の遡及的な追加不成立は、本モジュールの
   rank_and_reserve_orders()が、前営業日終了時点で確定した建玉・資金のスナップ
   ショット(ReservationState)のみを基準に順位付け・予約判定を行うことで保証する
   (当日の約定結果(ex.resolve_reserved_order_fill)は、この予約が確定した後に
   別途engine.pyが解決する。予約自体は当日のどのバー情報も一切参照しない)。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import execution_model as em
import risk_manager as rm

from .signal_engine import RawSignal


@dataclass
class EquitySnapshot:
    """寄付き前(発注計画時点)に正当に確定している資産評価。前営業日大引け後の
    確定equity(realized)に、既存建玉を前営業日終値で評価した未実現損益を加える。
    当日のいずれのバーの情報も含まない(発注時刻より後の情報を渡さない、
    指示書1章の構造的要求)。
    """
    equity_for_sizing_jpy: float  # 本戦略自身の内部リスク予算(2%ルール等)計算用、評価損益を対称に加算
    margin_buying_power_base_jpy: float  # ブローカー規則(信用余力)判定専用、評価益はゼロとして扱う(SBI証券公式規則)


@dataclass
class PlannedOrder:
    code: str
    shares: int
    planning_price_jpy: float  # 前営業日終値(生値)。目標値・typical_caseの基準価格
    stop_price_jpy: float
    target_price_jpy: float
    planned_risk_jpy: float  # 許容する最大買付価格(値幅制限上限)での費用込み最悪ケース損失(台帳記録値)
    max_buy_price_jpy: float  # 前営業日終値から確定した当日の値幅制限上限価格(これを先に決めて株数を逆算する)
    worst_case_cost_inclusive_rr: float | None = None  # 最大買付価格で約定した場合の費用込み計画RR
    typical_case_entry_price_jpy: float | None = None  # ギャップが無い通常想定の想定約定価格(参考値)
    typical_case_risk_jpy: float | None = None  # 同、通常想定のストップ決済での費用込み損失(参考値)
    rejected_reason: str | None = None

    @property
    def is_viable(self) -> bool:
        return self.rejected_reason is None and self.shares > 0


@dataclass
class ReservationState:
    """前営業日終了時点で確定した、予約判定専用の状態(当日のいずれのバーも
    参照しない)。"""
    slot_count: int
    notional_worst_case_jpy: float
    total_planned_risk_jpy: float
    codes: set[str] = field(default_factory=set)


@dataclass
class ReservedOrder:
    sig: RawSignal
    plan: PlannedOrder
    rank_in_day: int
    prior_bar_for_sig: dict


def compute_preopen_equity_snapshot(
    equity_before_todays_settlement: float,
    open_positions: list,  # Trade互換(.code/.entry_price/.shares属性を持つもの)
    prior_date: str | None,
    raw_bar_lookup_by_code: dict[str, dict[str, dict]],
    exec_cfg: em.ExecutionConfig | None = None,
) -> EquitySnapshot:
    """第3回独立監査P0-05対応(Ver.9.1.2)「前日サイジング資産と同日会計MTMの
    費用不一致を解消する」: mark_to_market_equity()は未実現損益から
    entry_commission(買付手数料)を差し引くが、本関数は旧版でこれを含めず
    equity_for_sizingを過大評価していた(前日999,860円 vs 同日MTM999,721.2614円の
    反例)。本版も同じentry_commissionを差し引き、同一のNAV算出方法に統一する。
    exec_cfg未指定時(旧呼び出し互換)は差し引かない(呼び出し元を全て更新済み、
    engine.py参照)。
    """
    if prior_date is None:
        return EquitySnapshot(equity_before_todays_settlement, equity_before_todays_settlement)
    unrealized_at_prior_close = 0.0
    for t in open_positions:
        # 第3回独立監査P0-04対応: 隔離中(経済的保有を継続)の建玉は、隔離時点で
        # 凍結した最終既知価格を使う(新たな価格は解決できないため、通常の
        # prior_date参照では未実現損益がゼロへ戻ってしまう)。
        frozen = getattr(t, "isolated_frozen_valuation_price", None)
        if frozen is not None:
            valuation_price = frozen
        else:
            prior_bar = raw_bar_lookup_by_code.get(t.code, {}).get(prior_date)
            if prior_bar is None or prior_bar.get("ohlc_missing"):
                continue
            valuation_price = float(prior_bar["close"])
        entry_commission = em.commission(t.entry_price * t.shares, exec_cfg) if exec_cfg is not None else 0.0
        unrealized_at_prior_close += (valuation_price - t.entry_price) * t.shares - entry_commission
    equity_for_sizing = equity_before_todays_settlement + unrealized_at_prior_close
    margin_buying_power_base = equity_before_todays_settlement + min(unrealized_at_prior_close, 0.0)
    return EquitySnapshot(equity_for_sizing, margin_buying_power_base)


def estimate_worst_case_calendar_days_for_sessions(
    max_holding_sessions: int, max_inter_session_gap_days: int,
) -> int:
    """第3回独立監査P0-05対応(Ver.9.1.2)「金利期間は注文日と取引所カレンダーから
    最大5営業日の暦日を求める。2024-12-30→2025-01-09は5営業日・日付差10日で、
    7日の近似では足りない」。旧版は`max_holding_sessions * 7/5`という固定近似
    (1営業日≒1.4暦日)だったが、年末年始等の長期休場を跨ぐと実際の暦日/営業日比が
    これを超える(上記反例は2.0)。

    `max_inter_session_gap_days`は、実際に使用するデータセットの取引所営業日列
    から実測した「連続する2取引日の間の最大暦日ギャップ」(engine.py起動時に
    一度だけ計算、_compute_max_inter_session_gap_days参照)。保有期間中にこの
    最悪ギャップが1回含まれると仮定した保守的な暦日数を返す(実際の金利起算・
    受渡ルールは本人が別途検証する前提、最小修正指示書2章)。
    """
    return max_holding_sessions + max(max_inter_session_gap_days - 1, 0)


def _estimate_holding_calendar_days(max_holding_sessions: int) -> int:
    """後方互換シム(Ver.9.1.1の旧関数名)。第3回独立監査の反例スクリプト
    third_audit_extra.pyがprivate関数名`op._estimate_holding_calendar_days`を
    直接呼び出すため、同じ呼び出し形(引数1個)を維持する。**実際のplan_order()は
    もはやこの関数を使わない**(estimate_worst_case_calendar_days_for_sessionsを
    使い、実データセットの実測最大ギャップを渡す。本関数のmax_inter_session_
    gap_days=7は、年末年始(大引け12/30→翌営業日1/6)の一般的な日本の休場日数を
    もとにした固定近似であり、実行対象データセットそのものから実測した値では
    ない)。旧版の`7/5`近似が反例(2024-12-30→2025-01-09で実測10暦日)を過小評価
    していたことを示す比較専用の残置であり、新しい正式経路の計算には使わない。
    """
    return estimate_worst_case_calendar_days_for_sessions(max_holding_sessions, 7)


def _size_shares_at_price(max_buy_price_jpy, worst_case_exit_price, worst_case_stop_distance,
                           max_risk_budget_jpy, est_calendar_days, risk_cfg, exec_cfg):
    """与えられたmax_buy_price_jpyで、費用込み損失が予算以下になる最大の株数
    (lot単位)と、その時のstop側費用込み損失(est_cost_jpy_stop)を返す。
    """
    raw_shares = max_risk_budget_jpy / worst_case_stop_distance if worst_case_stop_distance > 0 else 0
    shares = int(raw_shares // risk_cfg.lot_size) * risk_cfg.lot_size
    est_cost_jpy_stop = 0.0
    while shares > 0:
        notional_entry_est = max_buy_price_jpy * shares
        notional_exit_est = worst_case_exit_price * shares
        est_margin_interest = (em.margin_interest(notional_entry_est, est_calendar_days, exec_cfg)
                                if risk_cfg.allow_margin else 0.0)
        est_cost_jpy_stop = (em.commission(notional_entry_est, exec_cfg)
                             + em.commission(notional_exit_est, exec_cfg) + est_margin_interest)
        actual_risk_jpy = shares * worst_case_stop_distance + est_cost_jpy_stop
        if actual_risk_jpy <= max_risk_budget_jpy:
            break
        shares -= risk_cfg.lot_size
    return shares, est_cost_jpy_stop


def plan_order(
    sig: RawSignal,
    planning_price_jpy: float,  # 前営業日終値(生値)
    equity_for_sizing_jpy: float,
    risk_cfg: rm.RiskConfig,
    exec_cfg: em.ExecutionConfig,
    *, max_holding_sessions: int, reward_multiple: float | None = None,
    max_inter_session_gap_days: int = 7,
    # 既定値7は「呼び出し元が実データセットの実測ギャップ(engine.py.
    # compute_max_inter_session_gap_days)を渡さない場合」の安全側フォールバック
    # (年末年始の一般的な休場日数)。本関数を直接呼ぶ試験・反例スクリプト等が
    # このキーワード引数を省略した場合でも、1(ギャップ無しの楽観的既定値)のような
    # 非保守的な値を暗黙に使わないようにする(最小修正指示書2章の趣旨)。
) -> PlannedOrder:
    reward_multiple = reward_multiple or risk_cfg.target_risk_reward
    nominal_stop_distance = planning_price_jpy - sig.stop_price
    if nominal_stop_distance <= 0:
        return PlannedOrder(sig.code, 0, planning_price_jpy, sig.stop_price, planning_price_jpy,
                             0.0, planning_price_jpy, rejected_reason="stop_price must be below entry_price")

    # 最小修正指示書2章「呼値丸め後の上限Pと数量qについて、stop時の費用込み損失L、
    # target時の費用込み利益Gを別々に計算する。...G/L>=2を全て満たす組だけ予約する」
    # 「上限価格と株数は列挙・探索で同時に解いてよい。『上限を先に決める』ために
    # 費用を無視する必要はない」対応(Ver.9.1.2で全面改訂)。
    #
    # 旧版(Ver.9.1.1)はtarget_price_jpy・worst_case_exit_priceのみに依存する
    # 費用抜きの閉じた式でmax_buy_price_jpyを1回だけ確定していたため、株数確定後に
    # 手数料・金利(2次的費用)を含めた実際のworst_case_cost_inclusive_rrが
    # min_risk_reward未満になりうった(第3回独立監査反例: entry100/stop90で
    # 上限103.23・実際のRR=1.945674895)。さらにstop側の決済手数料をtarget側の
    # 利益計算へ流用していた(「stop用手数料をtarget側へ流用しない」指示)。
    #
    # 本版は、(a)まず費用抜きの閾値をP0として求め、(b)P0から始めて「株数を
    # 確定し、target側専用の費用を使ってcost-inclusive RRを再計算し、min_risk_
    # reward未満ならPを0.1%刻みで切り下げて再試行する」列挙を行う。Pを下げると
    # 1株あたりのstop側損失が減ってより多くの株数が同じ予算に収まり、同時に
    # target側の利益も増えるため、RRは単調に改善する(反例を解消する十分条件)。
    target_price_jpy = planning_price_jpy + nominal_stop_distance * reward_multiple
    worst_case_exit_price = em.apply_slippage(sig.stop_price, exec_cfg, "sell")
    worst_case_target_exit = em.apply_slippage(target_price_jpy, exec_cfg, "sell")
    rr_floor = risk_cfg.min_risk_reward
    rr_breakeven_price_feeless = (worst_case_target_exit + rr_floor * worst_case_exit_price) / (1 + rr_floor)
    max_buy_price_jpy = em.round_price_down_conservative(
        min(rr_breakeven_price_feeless, em.limit_up_price(planning_price_jpy)))

    est_calendar_days = estimate_worst_case_calendar_days_for_sessions(
        max_holding_sessions, max_inter_session_gap_days)
    max_risk_budget_jpy = equity_for_sizing_jpy * risk_cfg.risk_per_trade_pct / 100

    shares = 0
    est_cost_jpy_stop = 0.0
    est_cost_jpy_target = 0.0
    worst_case_cost_inclusive_rr: float | None = None
    max_attempts = 500  # 0.1%刻みで最大500回≈価格を約40%切り下げるまでの安全上限
    for _ in range(max_attempts):
        worst_case_stop_distance = max_buy_price_jpy - worst_case_exit_price
        if worst_case_stop_distance <= 0:
            shares = 0
            break
        shares, est_cost_jpy_stop = _size_shares_at_price(
            max_buy_price_jpy, worst_case_exit_price, worst_case_stop_distance,
            max_risk_budget_jpy, est_calendar_days, risk_cfg, exec_cfg)
        if shares <= 0:
            break
        planned_risk_jpy_trial = shares * worst_case_stop_distance + est_cost_jpy_stop

        # target側専用の費用(stop側の決済手数料を流用しない、最小修正指示書2章)。
        notional_entry_est = max_buy_price_jpy * shares
        notional_exit_target_est = worst_case_target_exit * shares
        est_margin_interest_target = (em.margin_interest(notional_entry_est, est_calendar_days, exec_cfg)
                                       if risk_cfg.allow_margin else 0.0)
        est_cost_jpy_target = (em.commission(notional_entry_est, exec_cfg)
                               + em.commission(notional_exit_target_est, exec_cfg)
                               + est_margin_interest_target)
        worst_case_reward_jpy = shares * (worst_case_target_exit - max_buy_price_jpy) - est_cost_jpy_target
        worst_case_cost_inclusive_rr = (
            (worst_case_reward_jpy / planned_risk_jpy_trial) if planned_risk_jpy_trial > 0 else None)

        if worst_case_cost_inclusive_rr is not None and worst_case_cost_inclusive_rr >= rr_floor:
            break
        # RR不足。買付上限価格を0.1%(最低1円)切り下げて再試行する。
        step = max(em.round_price_down_conservative(max_buy_price_jpy * 0.001), 1.0)
        max_buy_price_jpy = em.round_price_down_conservative(max_buy_price_jpy - step)
        shares = 0  # 次の反復で未収束のまま終われば不成として扱う
    else:
        shares = 0

    if shares <= 0 or worst_case_cost_inclusive_rr is None or worst_case_cost_inclusive_rr < rr_floor:
        return PlannedOrder(sig.code, 0, planning_price_jpy, sig.stop_price, target_price_jpy,
                             0.0, max_buy_price_jpy,
                             rejected_reason="worst_case_cost_inclusive_rr_below_minimum_after_search")

    planned_risk_jpy = shares * (max_buy_price_jpy - worst_case_exit_price) + est_cost_jpy_stop

    # 通常想定(ギャップ無し)の参考値。指示書3章「通常想定のストップ約定と、
    # ギャップ・売却不能による超過損失を区別する」対応。株数の決定には使わない。
    typical_entry = em.apply_slippage(planning_price_jpy, exec_cfg, "buy")
    typical_notional_entry = typical_entry * shares
    typical_notional_exit = worst_case_exit_price * shares
    typical_interest = (em.margin_interest(typical_notional_entry, est_calendar_days, exec_cfg)
                         if risk_cfg.allow_margin else 0.0)
    typical_cost = (em.commission(typical_notional_entry, exec_cfg)
                     + em.commission(typical_notional_exit, exec_cfg) + typical_interest)
    typical_case_risk_jpy = shares * (typical_entry - worst_case_exit_price) + typical_cost

    return PlannedOrder(
        code=sig.code, shares=shares, planning_price_jpy=planning_price_jpy,
        stop_price_jpy=sig.stop_price, target_price_jpy=target_price_jpy,
        planned_risk_jpy=planned_risk_jpy, max_buy_price_jpy=max_buy_price_jpy,
        worst_case_cost_inclusive_rr=worst_case_cost_inclusive_rr,
        typical_case_entry_price_jpy=typical_entry, typical_case_risk_jpy=typical_case_risk_jpy,
    )


def rank_and_reserve_orders(
    ranked_signals_today: list[RawSignal],
    frozen_open_positions: list,  # Trade互換、前営業日終了時点の建玉(当日の決済結果に未加工)
    snapshot: EquitySnapshot,
    risk_cfg: rm.RiskConfig,
    exec_cfg: em.ExecutionConfig,
    prior_date: str,
    raw_bar_lookup_by_code: dict[str, dict[str, dict]],
    *, max_holding_sessions: int, reward_multiple: float | None = None,
    log_fn=None, date: str = "", max_inter_session_gap_days: int = 7,
) -> list[ReservedOrder]:
    """指示書1章の手順2〜3(発注候補の事前順位付け・予約)。前営業日終了時点の
    建玉状態(frozen_open_positions、当日のギャップ決済が未反映)のみを基準に
    枠・資金を予約する。当日のバー情報は一切参照しない(prior_bar_for_sigのみを
    読む)。これにより、「満席時に寄付き決済が成立しても、その寄付きに遡って
    別注文を成立させてはならない。先順位の注文が不成立だった場合も同様とする」
    (指示書1章)が構造的に保証される(予約の判定基準そのものが当日の決済結果に
    依存しないため、当日何が起きても予約済みリストは変わらない)。
    """
    def _log(code, rank, **fields):
        if log_fn is not None:
            log_fn("signal_rejected", date=date, code=code, rank_in_day=rank, **fields)

    state = ReservationState(
        slot_count=len(frozen_open_positions),
        notional_worst_case_jpy=sum(t.entry_price * t.shares for t in frozen_open_positions),
        total_planned_risk_jpy=sum(t.planned_risk_jpy for t in frozen_open_positions),
        codes={t.code for t in frozen_open_positions},
    )
    reserved: list[ReservedOrder] = []
    for rank, sig in enumerate(ranked_signals_today, start=1):
        if state.slot_count >= risk_cfg.max_concurrent_positions:
            _log(sig.code, rank, unfilled_reason="max_concurrent_positions_reached_at_prior_close")
            continue
        if sig.code in state.codes:
            _log(sig.code, rank, unfilled_reason="duplicate_code_already_open_at_prior_close")
            continue
        prior_bar_for_sig = raw_bar_lookup_by_code.get(sig.code, {}).get(prior_date)
        if prior_bar_for_sig is None or prior_bar_for_sig.get("ohlc_missing"):
            _log(sig.code, rank, unfilled_reason="no_prior_close_for_sizing")
            continue

        planning_price = float(prior_bar_for_sig["close"])
        plan = plan_order(sig, planning_price, snapshot.equity_for_sizing_jpy, risk_cfg, exec_cfg,
                           max_holding_sessions=max_holding_sessions, reward_multiple=reward_multiple,
                           max_inter_session_gap_days=max_inter_session_gap_days)
        if not plan.is_viable:
            _log(sig.code, rank, unfilled_reason=plan.rejected_reason)
            continue

        worst_case_notional = plan.max_buy_price_jpy * plan.shares
        effective_margin_multiple = risk_cfg.margin_multiple if risk_cfg.allow_margin else 1.0
        margin_capacity_exceeded = (
            (state.notional_worst_case_jpy + worst_case_notional)
            > snapshot.margin_buying_power_base_jpy * effective_margin_multiple
        )
        margin_floor_breached = (
            risk_cfg.allow_margin
            and snapshot.margin_buying_power_base_jpy < risk_cfg.margin_minimum_deposit_jpy
        )
        single_order_cap_exceeded = worst_case_notional > risk_cfg.margin_max_single_order_jpy
        if margin_capacity_exceeded or margin_floor_breached or single_order_cap_exceeded:
            reason = ("margin_minimum_deposit_breached" if margin_floor_breached
                      else "margin_single_order_cap_exceeded" if single_order_cap_exceeded
                      else "margin_capacity_exceeded")
            _log(sig.code, rank, unfilled_reason=reason)
            continue

        if (state.total_planned_risk_jpy + plan.planned_risk_jpy) > \
                snapshot.equity_for_sizing_jpy * risk_cfg.max_total_planned_risk_pct / 100:
            _log(sig.code, rank, unfilled_reason="total_planned_risk_exceeded")
            continue

        state.slot_count += 1
        state.notional_worst_case_jpy += worst_case_notional
        state.total_planned_risk_jpy += plan.planned_risk_jpy
        state.codes.add(sig.code)
        reserved.append(ReservedOrder(sig=sig, plan=plan, rank_in_day=rank, prior_bar_for_sig=prior_bar_for_sig))

    return reserved
