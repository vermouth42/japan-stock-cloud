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
    # Ver.9.0監査指示書P1「最大DD停止の解除条件を明確化する」対応。
    # 「equityが戻せば解除する」という条件は、新規発注を止めている間はそもそも新しい
    # 損益が発生しないため(既存建玉がすべて決済済みなら特に)equityが変化せず、
    # 事実上永久に解除されない(指示書が懸念した「解消不能な停止」そのもの)。
    # そのためここでは営業日数による時間ベースのクールダウンを暫定の解除条件として
    # 採用する(DECISION_LOG.md参照、独立監査の正式仕様待ち)。発動からこの営業日数だけ
    # 新規発注を停止し、その後は(別のDD再発が無ければ)通常の判定に戻る。
    drawdown_stop_cooldown_sessions: int = 20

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
            drawdown_stop_cooldown_sessions=c.get("drawdown_stop_cooldown_sessions", 20),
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
    # Ver.9.0監査指示書P1「資金管理上の本当の停止」と「単に同時保有上限に達している
    # (想定通りの通常運用)」を区別する。新規発注を即時に止める判定(halted)には
    # どちらも使うが、「停止中」を翌日以降にまたがって引き継ぐ判定には risk_halted
    # (資金管理上のリスク停止)のみを使う。満席は当日の建玉数を見れば毎日わかる
    # ことであり、翌日に持ち越す必要がない(持ち越すと、今日の寄付きのギャップ決済で
    # 枠が空いたのに前日が満席だったという理由だけで新規発注がブロックされてしまう)。
    risk_halted: bool = False
    capacity_halted: bool = False
    drawdown_halt_active: bool = False
    # Ver.9.0監査指示書P1対応。risk_halted(DDを含む)とは別に、DD以外の資金管理上の
    # 停止理由(日次/週次損失、合計予定リスク超過)だけを取り出したもの。これらは
    # 日次・週次でrealized_pnl_today/this_weekが自然にリセットされるため、停止の持続は
    # 本質的に時限的(翌日・翌週には自然に解消する)。一方drawdown_halt_activeは
    # ピークからの戻し幅という「状態」に基づくため、新規発注を止めている間は
    # equity自体が動かず、放置すると永久停止になる(backtest.py側で別途クールダウンの
    # 時間経過によって解除する。このため最終的なhalted_for_todayの持ち越しには
    # risk_halted全体ではなくother_risk_halted+クールダウンの組み合わせを使う)。
    other_risk_halted: bool = False


def check_trading_halt(state: PortfolioState, risk: RiskConfig) -> TradingHaltCheck:
    reasons = []
    risk_halted = False
    other_risk_halted = False
    drawdown_halt_active = False
    if state.peak_equity_jpy > 0:
        daily_loss_pct = -state.realized_pnl_today_jpy / state.peak_equity_jpy * 100
        if daily_loss_pct >= risk.daily_loss_stop_pct:
            reasons.append(f"daily loss {daily_loss_pct:.2f}% >= stop {risk.daily_loss_stop_pct}%")
            risk_halted = other_risk_halted = True
        weekly_loss_pct = -state.realized_pnl_this_week_jpy / state.peak_equity_jpy * 100
        if weekly_loss_pct >= risk.weekly_loss_stop_pct:
            reasons.append(f"weekly loss {weekly_loss_pct:.2f}% >= stop {risk.weekly_loss_stop_pct}%")
            risk_halted = other_risk_halted = True
        drawdown_pct = (state.peak_equity_jpy - state.equity_jpy) / state.peak_equity_jpy * 100
        # ここでの判定はあくまで「今日時点のスナップショットでDDがしきい値を超えているか」
        # のみ(過去の状態を見ない、純粋な関数)。実際に何営業日停止するか(クールダウン)の
        # 状態管理は、複数日にまたがる逐次処理が必要なためbacktest.py側が持つ
        # (このDD判定は新規のクールダウンを開始すべきタイミングの検出に使われる)。
        drawdown_halt_active = drawdown_pct >= risk.max_drawdown_stop_pct
        if drawdown_halt_active:
            reasons.append(f"drawdown {drawdown_pct:.2f}% >= stop {risk.max_drawdown_stop_pct}%")
            risk_halted = True
    capacity_halted = state.open_positions >= risk.max_concurrent_positions
    if capacity_halted:
        reasons.append(f"open positions {state.open_positions} >= max {risk.max_concurrent_positions}")
    if state.equity_jpy > 0:
        planned_risk_pct = state.open_planned_risk_jpy / state.equity_jpy * 100
        if planned_risk_pct >= risk.max_total_planned_risk_pct:
            reasons.append(
                f"total planned risk {planned_risk_pct:.2f}% >= max {risk.max_total_planned_risk_pct}%"
            )
            risk_halted = other_risk_halted = True
    return TradingHaltCheck(halted=len(reasons) > 0, reasons=reasons, risk_halted=risk_halted,
                             capacity_halted=capacity_halted, drawdown_halt_active=drawdown_halt_active,
                             other_risk_halted=other_risk_halted)


def reject_averaging_down(risk: RiskConfig, is_adding_to_losing_position: bool) -> bool:
    """ナンピン禁止。損失側への買い増しを検出した場合はTrue(拒否)を返す。"""
    return risk.forbid_averaging_down and is_adding_to_losing_position


def reject_stop_widening(risk: RiskConfig, original_stop: float, new_stop: float,
                          is_long: bool = True) -> bool:
    """損切り幅の事後拡大禁止。ロングでストップを下方に広げる変更を拒否する。"""
    if not risk.forbid_post_entry_stop_widening:
        return False
    return new_stop < original_stop if is_long else new_stop > original_stop
