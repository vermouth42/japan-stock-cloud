"""資金管理(指示書6章)。ポジションサイジングと各種停止条件の判定。

ここは純粋な計算ロジックであり、外部データの欠損には依存しない。全ての数値規則は
config.yamlの暫定値をそのまま使う(最適化していない)。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class RiskConfig:
    initial_capital_jpy: float
    risk_per_trade_pct: float
    min_risk_reward: float
    target_risk_reward: float
    lot_size: int
    daily_loss_stop_pct: float
    weekly_loss_stop_pct: float
    max_concurrent_positions: int
    max_total_planned_risk_pct: float
    max_drawdown_stop_pct: float
    forbid_averaging_down: bool = True
    forbid_post_entry_stop_widening: bool = True
    allow_margin: bool = True
    margin_multiple: float = 3.3  # 制度信用の一般的な最大信用倍率(暫定、DECISION_LOG.md参照)

    @classmethod
    def from_config(cls, cfg: dict) -> "RiskConfig":
        c = cfg["capital"]
        return cls(
            initial_capital_jpy=c["initial_jpy"],
            risk_per_trade_pct=c["risk_per_trade_pct"],
            min_risk_reward=c["min_risk_reward"],
            target_risk_reward=c["target_risk_reward"],
            lot_size=c["lot_size"],
            daily_loss_stop_pct=c["daily_loss_stop_pct"],
            weekly_loss_stop_pct=c["weekly_loss_stop_pct"],
            max_concurrent_positions=c["max_concurrent_positions"],
            max_total_planned_risk_pct=c["max_total_planned_risk_pct"],
            max_drawdown_stop_pct=c["max_drawdown_stop_pct"],
            forbid_averaging_down=c.get("forbid_averaging_down", True),
            forbid_post_entry_stop_widening=c.get("forbid_post_entry_stop_widening", True),
            allow_margin=c.get("allow_margin", True),
            margin_multiple=c.get("margin_multiple", 3.3),
        )


@dataclass
class PositionPlan:
    entry_price: float
    stop_price: float
    shares: int
    planned_risk_jpy: float
    planned_risk_pct_of_equity: float
    risk_reward_target_price: float
    risk_reward_ratio: float
    rejected_reason: str | None = None


def size_position(
    equity_jpy: float,
    entry_price: float,
    stop_price: float,
    risk: RiskConfig,
    reward_multiple: float | None = None,
) -> PositionPlan:
    """1取引あたりのリスク上限(総資産のrisk_per_trade_pct%)から株数を決める。
    100株単位に切り下げる。切り下げで株数が0になる場合は見送り(rejected)。
    """
    reward_multiple = reward_multiple or risk.target_risk_reward
    stop_distance = entry_price - stop_price
    if stop_distance <= 0:
        return PositionPlan(entry_price, stop_price, 0, 0.0, 0.0, entry_price, 0.0,
                             rejected_reason="stop_price must be below entry_price")

    max_risk_jpy = equity_jpy * risk.risk_per_trade_pct / 100
    raw_shares = max_risk_jpy / stop_distance
    shares = int(raw_shares // risk.lot_size) * risk.lot_size

    if shares <= 0:
        return PositionPlan(entry_price, stop_price, 0, 0.0, 0.0, entry_price, 0.0,
                             rejected_reason="position size rounds to 0 lots at this risk budget")

    planned_risk_jpy = shares * stop_distance
    target_price = entry_price + stop_distance * reward_multiple
    return PositionPlan(
        entry_price=entry_price,
        stop_price=stop_price,
        shares=shares,
        planned_risk_jpy=planned_risk_jpy,
        planned_risk_pct_of_equity=planned_risk_jpy / equity_jpy * 100,
        risk_reward_target_price=target_price,
        risk_reward_ratio=reward_multiple,
    )


def meets_min_risk_reward(risk: RiskConfig, achievable_reward_multiple: float) -> bool:
    return achievable_reward_multiple >= risk.min_risk_reward


@dataclass
class PortfolioState:
    equity_jpy: float
    peak_equity_jpy: float
    realized_pnl_today_jpy: float = 0.0
    realized_pnl_this_week_jpy: float = 0.0
    open_positions: int = 0
    open_planned_risk_jpy: float = 0.0


@dataclass
class TradingHaltCheck:
    halted: bool
    reasons: list[str] = field(default_factory=list)


def check_trading_halt(state: PortfolioState, risk: RiskConfig) -> TradingHaltCheck:
    reasons = []
    if state.peak_equity_jpy > 0:
        daily_loss_pct = -state.realized_pnl_today_jpy / state.peak_equity_jpy * 100
        if daily_loss_pct >= risk.daily_loss_stop_pct:
            reasons.append(f"daily loss {daily_loss_pct:.2f}% >= stop {risk.daily_loss_stop_pct}%")
        weekly_loss_pct = -state.realized_pnl_this_week_jpy / state.peak_equity_jpy * 100
        if weekly_loss_pct >= risk.weekly_loss_stop_pct:
            reasons.append(f"weekly loss {weekly_loss_pct:.2f}% >= stop {risk.weekly_loss_stop_pct}%")
        drawdown_pct = (state.peak_equity_jpy - state.equity_jpy) / state.peak_equity_jpy * 100
        if drawdown_pct >= risk.max_drawdown_stop_pct:
            reasons.append(f"drawdown {drawdown_pct:.2f}% >= stop {risk.max_drawdown_stop_pct}%")
    if state.open_positions >= risk.max_concurrent_positions:
        reasons.append(f"open positions {state.open_positions} >= max {risk.max_concurrent_positions}")
    if state.equity_jpy > 0:
        planned_risk_pct = state.open_planned_risk_jpy / state.equity_jpy * 100
        if planned_risk_pct >= risk.max_total_planned_risk_pct:
            reasons.append(
                f"total planned risk {planned_risk_pct:.2f}% >= max {risk.max_total_planned_risk_pct}%"
            )
    return TradingHaltCheck(halted=len(reasons) > 0, reasons=reasons)


def reject_averaging_down(risk: RiskConfig, is_adding_to_losing_position: bool) -> bool:
    """ナンピン禁止。損失側への買い増しを検出した場合はTrue(拒否)を返す。"""
    return risk.forbid_averaging_down and is_adding_to_losing_position


def reject_stop_widening(risk: RiskConfig, original_stop: float, new_stop: float,
                          is_long: bool = True) -> bool:
    """損切り幅の事後拡大禁止。ロングでストップを下方に広げる変更を拒否する。"""
    if not risk.forbid_post_entry_stop_widening:
        return False
    return new_stop < original_stop if is_long else new_stop > original_stop
