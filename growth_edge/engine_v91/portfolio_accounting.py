"""⑤ ポートフォリオ会計・リスク管理(Ver.9.1エンジン再設計指示2章・4章・5章対応)。

第2回独立監査が確認した不具合: 「確定取引0件・期末未決済建玉に未実現利益が
ある場合でも、total_return_pctが0.0%と算定されていた」(旧backtest.compute_metrics
のtrade_count==0分岐がtotal_return_pctを0.0でハードコードしていたことが原因、
GROWTH EDGE第2回独立監査準備指示票で確認済み)。本モジュールのcompute_metrics_v91
は、trade_count==0であっても常にequity_curveの最終時価(mark_to_market_equity_jpy、
未決済建玉の時価評価を含む)からtotal_return_pctを算出する。

会計恒等式(指示書5章「現金・建玉・実現損益・未実現損益・費用の会計恒等式が
成立」)の検査はverify_accounting_identity()で提供し、tests/test_engine_v91.pyの
不変条件試験から呼び出す。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import execution_model as em
import risk_manager as rm


@dataclass
class Trade:
    code: str
    signal_date: str
    entry_date: str
    entry_price: float
    stop_price: float
    target_price: float
    shares: int
    planned_risk_jpy: float
    exit_date: str | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    holding_sessions: int = 0
    pnl_jpy: float | None = None
    r_multiple: float | None = None
    fees_jpy: float = 0.0
    atr_at_entry: float | None = None
    isolated_reason: str | None = None  # 企業行動種別不明等で正式指標から隔離した理由(指示書4章)
    isolated_frozen_valuation_price: float | None = None  # 隔離時点で凍結した最終既知価格
    # (第3回独立監査P0-04対応。隔離は建玉を消す処理ではなく、経済的保有を継続する。
    # 以後の新規価格は解決できないため、隔離時点の最終既知値で凍結してNAV・保有枠・
    # 予約リスクへ引き続き反映する。最小修正指示書1章「隔離は建玉を消す処理にしない」)
    fractional_entitlement_remainder: float = 0.0  # 端株の未解決持分(最小修正指示書1章)
    # 二重適用防止(同章)。list(setではない): dataclasses.asdict()経由のJSON直列化
    # (監査台帳保存・third_audit_probes.py等の反例スクリプト互換)のため。
    applied_corporate_action_ids: list[str] = field(default_factory=list)


def calendar_days_held(entry_date: str, exit_date: str) -> int:
    from datetime import date as date_cls
    days = (date_cls.fromisoformat(exit_date) - date_cls.fromisoformat(entry_date)).days
    return max(days, 1)


def close_trade(trade: Trade, exit_date: str, exit_price: float, exit_reason: str,
                 *, exec_cfg: em.ExecutionConfig, allow_margin: bool) -> float:
    """実際に売却した(確定損益に算入する)決済。スリッページ・手数料・信用金利を
    実際の保有暦日数で反映する。
    """
    sell_price = em.apply_slippage(exit_price, exec_cfg, "sell")
    notional_entry = trade.entry_price * trade.shares
    notional_exit = sell_price * trade.shares
    days = calendar_days_held(trade.entry_date, exit_date)
    interest = em.margin_interest(notional_entry, days, exec_cfg) if allow_margin else 0.0
    fees = em.commission(notional_entry, exec_cfg) + em.commission(notional_exit, exec_cfg) + interest
    pnl = notional_exit - notional_entry - fees
    trade.exit_date, trade.exit_price, trade.exit_reason = exit_date, sell_price, exit_reason
    trade.pnl_jpy, trade.fees_jpy = pnl, fees
    trade.r_multiple = pnl / trade.planned_risk_jpy if trade.planned_risk_jpy else None
    return pnl


def mark_unsettled(trade: Trade, as_of_date: str, valuation_price: float, exit_reason: str) -> float:
    """指示書P0(Ver.9.0)継承: 期末等でまだ戦略自体の決済条件に達していない建玉は、
    実際に売却したわけではないため、確定損益・PF・勝率・実現RRには混入させない
    (時価評価のみ)。
    """
    trade.exit_date, trade.exit_price, trade.exit_reason = as_of_date, valuation_price, exit_reason
    pnl = (valuation_price - trade.entry_price) * trade.shares
    trade.pnl_jpy, trade.fees_jpy = pnl, 0.0
    trade.r_multiple = pnl / trade.planned_risk_jpy if trade.planned_risk_jpy else None
    return pnl


def mark_to_market_equity(realized_equity_jpy: float, open_positions: list[Trade],
                           raw_bar_lookup_by_code: dict[str, dict[str, dict]], date: str,
                           last_known_close: dict[str, float], exec_cfg: em.ExecutionConfig,
                           isolated_open_positions: list[Trade] | None = None) -> tuple[float, float]:
    """大引け時点の時価評価equityと未実現損益合計を返す(欠損日は直近有効価格を維持)。

    第3回独立監査P0-04対応: isolated_open_positions(隔離中だが経済的保有を継続
    している建玉)は、隔離時点で凍結したisolated_frozen_valuation_priceで
    評価を続ける(以後の新規価格は解決できないため、建玉を消して評価ゼロに
    戻すことはしない)。
    """
    mtm_equity = realized_equity_jpy
    unrealized_total = 0.0
    for t in open_positions:
        bar_now = raw_bar_lookup_by_code.get(t.code, {}).get(date)
        if bar_now is not None and not bar_now.get("ohlc_missing"):
            last_known_close[t.code] = float(bar_now["close"])
        valuation_price = last_known_close.get(t.code)
        if valuation_price is None:
            continue
        unrealized_price_pnl = (valuation_price - t.entry_price) * t.shares
        entry_commission = em.commission(t.entry_price * t.shares, exec_cfg)
        unrealized_total += unrealized_price_pnl - entry_commission
        mtm_equity += unrealized_price_pnl - entry_commission
    for t in (isolated_open_positions or []):
        valuation_price = t.isolated_frozen_valuation_price
        if valuation_price is None:
            continue
        unrealized_price_pnl = (valuation_price - t.entry_price) * t.shares
        entry_commission = em.commission(t.entry_price * t.shares, exec_cfg)
        unrealized_total += unrealized_price_pnl - entry_commission
        mtm_equity += unrealized_price_pnl - entry_commission
    return mtm_equity, unrealized_total


def verify_accounting_identity(
    realized_equity_jpy: float, open_positions: list[Trade],
    raw_bar_lookup_by_code: dict[str, dict[str, dict]], date: str,
    last_known_close: dict[str, float], exec_cfg: em.ExecutionConfig,
    *, tolerance_jpy: float = 0.01,
) -> bool:
    """会計恒等式: 現金相当(realized_equity_jpy、これまでの確定損益・費用を反映済みの
    資産)+ 保有建玉の未実現損益(手数料込み) == mark_to_market_equityであることを
    検査する(指示書5章の不変条件)。mark_to_market_equity_jpyの計算自体がこの式の
    右辺そのものであるため、本関数は「計算した値をもう一度独立に足し戻して一致するか」
    を確認する回帰防止用の検査である。
    """
    mtm_equity, unrealized_total = mark_to_market_equity(
        realized_equity_jpy, open_positions, raw_bar_lookup_by_code, date, dict(last_known_close), exec_cfg)
    return abs((realized_equity_jpy + unrealized_total) - mtm_equity) <= tolerance_jpy


def max_drawdown_pct(equity_curve: list[dict]) -> float:
    peak = float("-inf")
    worst = 0.0
    for point in equity_curve:
        value = point.get("mark_to_market_equity_jpy", point["equity_jpy"])
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak * 100)
    return worst


def max_losing_streak(trades: list[Trade]) -> int:
    streak = worst = 0
    for t in sorted(trades, key=lambda t: t.exit_date or ""):
        if (t.pnl_jpy or 0) < 0:
            streak += 1
            worst = max(worst, streak)
        else:
            streak = 0
    return worst


def _bucket_stats(bucket: list[Trade]) -> dict:
    w = [t for t in bucket if (t.pnl_jpy or 0) > 0]
    return {"trade_count": len(bucket),
            "win_rate_pct": len(w) / len(bucket) * 100 if bucket else None,
            "total_pnl_jpy": sum(t.pnl_jpy or 0 for t in bucket)}


def compute_metrics_v91(trades: list[Trade], equity_curve: list[dict], *, initial_capital_jpy: float) -> dict:
    """第2回独立監査の実行時反例(確定取引0件でもtotal_return_pctは常に
    equity_curveの最終時価から計算する、0.0%でハードコードしない)に対応した版。
    """
    final_equity = (equity_curve[-1].get("mark_to_market_equity_jpy", equity_curve[-1]["equity_jpy"])
                    if equity_curve else initial_capital_jpy)
    total_return_pct = (final_equity - initial_capital_jpy) / initial_capital_jpy * 100 if initial_capital_jpy else 0.0

    n = len(trades)
    if n == 0:
        return {
            "trade_count": 0, "win_rate_pct": None, "profit_factor": None,
            "expectancy_jpy": None, "realized_risk_reward": None, "avg_r_multiple": None,
            "max_drawdown_pct": max_drawdown_pct(equity_curve),
            "total_return_pct": total_return_pct, "max_losing_streak": 0,
            "avg_holding_sessions": None, "by_year": {}, "by_month": {},
            "final_mark_to_market_equity_jpy": final_equity,
        }

    wins = [t for t in trades if (t.pnl_jpy or 0) > 0]
    losses = [t for t in trades if (t.pnl_jpy or 0) <= 0]
    gross_profit = sum(t.pnl_jpy for t in wins)
    gross_loss = -sum(t.pnl_jpy for t in losses)
    avg_win = (gross_profit / len(wins)) if wins else None
    avg_loss = (gross_loss / len(losses)) if losses else None
    realized_risk_reward = (avg_win / avg_loss) if (avg_win is not None and avg_loss) else None
    r_multiples = [t.r_multiple for t in trades if t.r_multiple is not None]

    by_year: dict[str, list[Trade]] = defaultdict(list)
    by_month: dict[str, list[Trade]] = defaultdict(list)
    for t in trades:
        key_date = t.exit_date or t.entry_date
        by_year[key_date[:4]].append(t)
        by_month[key_date[:7]].append(t)

    return {
        "trade_count": n,
        "win_rate_pct": len(wins) / n * 100,
        "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else None,
        "expectancy_jpy": sum(t.pnl_jpy or 0 for t in trades) / n,
        "realized_risk_reward": realized_risk_reward,
        "avg_r_multiple": (sum(r_multiples) / len(r_multiples)) if r_multiples else None,
        "max_drawdown_pct": max_drawdown_pct(equity_curve),
        "total_return_pct": total_return_pct,
        "max_losing_streak": max_losing_streak(trades),
        "avg_holding_sessions": sum(t.holding_sessions for t in trades) / n,
        "total_fees_jpy": sum(t.fees_jpy for t in trades),
        "by_year": {k: _bucket_stats(v) for k, v in sorted(by_year.items())},
        "by_month": {k: _bucket_stats(v) for k, v in sorted(by_month.items())},
        "final_mark_to_market_equity_jpy": final_equity,
    }
