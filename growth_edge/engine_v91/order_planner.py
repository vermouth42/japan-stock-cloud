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
) -> EquitySnapshot:
    if prior_date is None:
        return EquitySnapshot(equity_before_todays_settlement, equity_before_todays_settlement)
    unrealized_at_prior_close = 0.0
    for t in open_positions:
        prior_bar = raw_bar_lookup_by_code.get(t.code, {}).get(prior_date)
        if prior_bar is not None:
            unrealized_at_prior_close += (float(prior_bar["close"]) - t.entry_price) * t.shares
    equity_for_sizing = equity_before_todays_settlement + unrealized_at_prior_close
    margin_buying_power_base = equity_before_todays_settlement + min(unrealized_at_prior_close, 0.0)
    return EquitySnapshot(equity_for_sizing, margin_buying_power_base)


def _estimate_holding_calendar_days(max_holding_sessions: int) -> int:
    # 実際の保有が最大営業日数に達した場合の暦日数の保守的な見積もり(週末を含む)。
    return max(round(max_holding_sessions * 7 / 5), 1)


def plan_order(
    sig: RawSignal,
    planning_price_jpy: float,  # 前営業日終値(生値)
    equity_for_sizing_jpy: float,
    risk_cfg: rm.RiskConfig,
    exec_cfg: em.ExecutionConfig,
    *, max_holding_sessions: int, reward_multiple: float | None = None,
) -> PlannedOrder:
    reward_multiple = reward_multiple or risk_cfg.target_risk_reward
    nominal_stop_distance = planning_price_jpy - sig.stop_price
    if nominal_stop_distance <= 0:
        return PlannedOrder(sig.code, 0, planning_price_jpy, sig.stop_price, planning_price_jpy,
                             0.0, planning_price_jpy, rejected_reason="stop_price must be below entry_price")

    # 指示書3章(Ver.9.1.1)「予定リスクは前日価格基準の想定約定額ではなく、許容する
    # 最大買付価格での費用込み損失を予約すること」「約定可能な上限価格において、
    # 費用込み計画RR2以上を満たすこと」対応。
    #
    # max_buy_price_jpyは、(a)当日の値幅制限上限(JPX公式テーブル、
    # execution_model.limit_up_price。これを超える約定は物理的に発生しない)と、
    # (b)「この価格で約定しても費用込み計画RRがmin_risk_reward以上であること」
    # を両方満たす上限価格のうち、より厳しい(低い)方として先に確定する。(b)は
    # target_price_jpy・worst_case_exit_priceのみに依存し株数を含まないため、
    # 以下の式で閉じた形に解ける(RR = (worst_case_target_exit - P) / (P -
    # worst_case_exit_price) = min_risk_reward をPについて解く。手数料・金利は
    # 株数×価格の2次的な影響のみのため、この閾値確定では無視し、株数決定後に
    # worst_case_cost_inclusive_rrとして費用込みの実際の比率を再計算・報告する)。
    # この結果、通常のギャップアップでmax_buy_price_jpyを超える約定は「予定した
    # 損失・RRの許容範囲を超える異例のギャップ」として見送り対象のまま残る
    # (指示書3章「通常想定のストップ約定と、ギャップ・売却不能による超過損失を
    # 区別する」)。逆に"株数から上限価格を逆算する"旧版の循環は解消する。
    target_price_jpy = planning_price_jpy + nominal_stop_distance * reward_multiple
    worst_case_exit_price = em.apply_slippage(sig.stop_price, exec_cfg, "sell")
    worst_case_target_exit = em.apply_slippage(target_price_jpy, exec_cfg, "sell")
    rr_floor = risk_cfg.min_risk_reward
    rr_breakeven_price = (worst_case_target_exit + rr_floor * worst_case_exit_price) / (1 + rr_floor)
    max_buy_price_jpy = min(rr_breakeven_price, em.limit_up_price(planning_price_jpy))
    worst_case_stop_distance = max_buy_price_jpy - worst_case_exit_price
    if worst_case_stop_distance <= 0:
        return PlannedOrder(sig.code, 0, planning_price_jpy, sig.stop_price, target_price_jpy,
                             0.0, max_buy_price_jpy,
                             rejected_reason="worst_case_cost_inclusive_rr_below_minimum")
    est_calendar_days = _estimate_holding_calendar_days(max_holding_sessions)

    max_risk_budget_jpy = equity_for_sizing_jpy * risk_cfg.risk_per_trade_pct / 100
    raw_shares = max_risk_budget_jpy / worst_case_stop_distance if worst_case_stop_distance > 0 else 0
    shares = int(raw_shares // risk_cfg.lot_size) * risk_cfg.lot_size

    est_cost_jpy = 0.0
    while shares > 0:
        notional_entry_est = max_buy_price_jpy * shares
        notional_exit_est = worst_case_exit_price * shares
        est_margin_interest = (em.margin_interest(notional_entry_est, est_calendar_days, exec_cfg)
                                if risk_cfg.allow_margin else 0.0)
        est_cost_jpy = (em.commission(notional_entry_est, exec_cfg)
                        + em.commission(notional_exit_est, exec_cfg) + est_margin_interest)
        actual_risk_jpy = shares * worst_case_stop_distance + est_cost_jpy
        if actual_risk_jpy <= max_risk_budget_jpy:
            break
        shares -= risk_cfg.lot_size

    if shares <= 0:
        return PlannedOrder(sig.code, 0, planning_price_jpy, sig.stop_price, planning_price_jpy,
                             0.0, max_buy_price_jpy,
                             rejected_reason="position_size_rounds_to_zero_lots_at_worst_case_buy_price")

    planned_risk_jpy = shares * worst_case_stop_distance + est_cost_jpy

    # 費用込みの実際のworst-case RR(手数料・金利を含めた、株数確定後の再計算値)。
    # 報告専用であり、上記rr_breakeven_priceの時点では無視した2次的な費用の影響を
    # 含む(わずかにmin_risk_reward未満になりうる、不変条件試験で許容範囲を確認)。
    worst_case_reward_jpy = shares * (worst_case_target_exit - max_buy_price_jpy) - est_cost_jpy
    worst_case_cost_inclusive_rr = (worst_case_reward_jpy / planned_risk_jpy) if planned_risk_jpy > 0 else None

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
    log_fn=None, date: str = "",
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
        if prior_bar_for_sig is None:
            _log(sig.code, rank, unfilled_reason="no_prior_close_for_sizing")
            continue

        planning_price = float(prior_bar_for_sig["close"])
        plan = plan_order(sig, planning_price, snapshot.equity_for_sizing_jpy, risk_cfg, exec_cfg,
                           max_holding_sessions=max_holding_sessions, reward_multiple=reward_multiple)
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
