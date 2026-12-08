"""③ 寄付き前の発注計画・資金予約(Ver.9.1エンジン再設計指示2章・4章対応)。

第2回独立監査が確認した2件の実行時不具合を、このモジュール内に閉じて修正する:

1. 「寄付き前の注文数量」(発注時刻より後の情報を使っていた): 既存建玉の評価損益を
   "当日始値"で評価して新規発注の資金判定に使っていたため、別銘柄の当日始値が
   新規発注の数量を変えてしまっていた(発注時刻=前営業日大引け後〜当日寄付き前
   のいずれの時点でも、当日の実際の始値はまだ観測できない)。本モジュールの
   compute_preopen_equity_snapshot()は、既存建玉の評価に「前営業日終値」のみを使う
   (前営業日終値は前日の大引け時点で既に確定しており、発注計画時点で正当に
   参照できる唯一の最新の評価額)。

2. 「予定損失2%・合計4%」(スリッページ・最大保有期間の金利を含めず予定リスクを
   過小算定していた): plan_order()は、ストップ決済時の想定約定価格に売り
   スリッページを適用し(実際の約定でも同じモデルを使う、execution_sim.pyと
   同一関数)、信用金利は1日分ではなく最大保有期間(max_holding_sessions)分で
   見積もる。この「コスト込みの最悪ケース損失」をそのまま`planned_risk_jpy`
   として台帳に記録する(台帳の予定リスク・資金予約・Rの分母の定義を一致させる、
   指示書4章の明示的要求)。

同一寄付きの資金予約の流用禁止(指示書2章「同一寄付きで約定しなかった注文の予約
資金・枠を、その寄付きに遡って別注文に流用しない」)は、呼び出し側
(engine.py)が本モジュールのPlannedOrderを順次処理し、約定が確定した注文のみを
running total(open_notional・total_planned_risk等)に加算する既存の設計(旧
backtest.pyから継続)で既に満たされている(却下された注文はrunning totalに
一切加算されないため、遡っての流用がそもそも発生しない)。
"""
from __future__ import annotations

from dataclasses import dataclass

import execution_model as em
import risk_manager as rm

from .signal_engine import RawSignal


@dataclass
class EquitySnapshot:
    """寄付き前(発注計画時点)に正当に確定している資産評価。前営業日大引け後の
    確定equity(realized)に、既存建玉を前営業日終値で評価した未実現損益を加える。
    当日のいずれのバーの情報も含まない(発注時刻より後の情報を渡さない、
    指示書2章の構造的要求)。
    """
    equity_for_sizing_jpy: float  # 本戦略自身の内部リスク予算(2%ルール等)計算用、評価損益を対称に加算
    margin_buying_power_base_jpy: float  # ブローカー規則(信用余力)判定専用、評価益はゼロとして扱う(SBI証券公式規則)


@dataclass
class PlannedOrder:
    code: str
    shares: int
    planning_price_jpy: float  # 前営業日終値(生値)。数量・目標値の基準価格
    stop_price_jpy: float
    target_price_jpy: float
    planned_risk_jpy: float  # コスト・スリッページ込みの最悪ケース損失(台帳記録値)
    max_buy_price_jpy: float  # 寄付き前に確定した買付上限価格(これを超えるギャップアップは見送る)
    rejected_reason: str | None = None

    @property
    def is_viable(self) -> bool:
        return self.rejected_reason is None and self.shares > 0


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

    # 指示書4章「予定損失にはスリッページ・最大保有期間の金利を反映する」対応。
    # ストップ決済時の想定約定価格には、実際の約定(execution_sim.py)と同一の
    # 売りスリッページモデルを適用する(ストップ価格そのものでは約定できない)。
    # 同様に、新規発注自体も通常は買いスリッページ込みで約定する(ギャップが
    # 無くても前日終値そのままでは約定しない)ため、株数・コストの算定基準には
    # 「ギャップが無い場合に通常発生する」買いスリッページ込みの想定約定価格
    # (expected_entry_price)を使う。これにより、通常の(ギャップの無い)約定は
    # 常にmax_buy_price_jpy以下になる(下記の不等式変形により保証される)。
    # max_buy_price_jpyは、この通常ケースを超える異例のギャップアップのみを
    # 見送り対象とする("スリッページは既に反映済み"という設計意図、DECISION_LOG.md)。
    expected_entry_price = em.apply_slippage(planning_price_jpy, exec_cfg, "buy")
    worst_case_exit_price = em.apply_slippage(sig.stop_price, exec_cfg, "sell")
    worst_case_stop_distance = expected_entry_price - worst_case_exit_price
    est_calendar_days = _estimate_holding_calendar_days(max_holding_sessions)

    max_risk_budget_jpy = equity_for_sizing_jpy * risk_cfg.risk_per_trade_pct / 100
    raw_shares = max_risk_budget_jpy / worst_case_stop_distance if worst_case_stop_distance > 0 else 0
    shares = int(raw_shares // risk_cfg.lot_size) * risk_cfg.lot_size

    est_cost_jpy = 0.0
    while shares > 0:
        notional_entry_est = expected_entry_price * shares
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
                             0.0, planning_price_jpy,
                             rejected_reason="position_size_rounds_to_zero_lots_after_cost_buffer")

    planned_risk_jpy = shares * worst_case_stop_distance + est_cost_jpy
    target_price_jpy = planning_price_jpy + nominal_stop_distance * reward_multiple
    # 寄付き前に確定した買付上限価格: これを超えるギャップアップで約定した場合、
    # 想定より高い取得原価になり予定リスク予算を超過するため見送る(指示書対応)。
    max_buy_price_jpy = worst_case_exit_price + (max_risk_budget_jpy - est_cost_jpy) / shares

    return PlannedOrder(
        code=sig.code, shares=shares, planning_price_jpy=planning_price_jpy,
        stop_price_jpy=sig.stop_price, target_price_jpy=target_price_jpy,
        planned_risk_jpy=planned_risk_jpy, max_buy_price_jpy=max_buy_price_jpy,
    )
