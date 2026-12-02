"""ウォークフォワード分析(指示書7章)。

本システムの戦略パラメータ(出来高倍率・MA期間等)は指示書記載の暫定値であり、
期間ごとに最適化し直す対象ではない(過剰最適化の防止)。したがって本実装の
ウォークフォワードは「パラメータの再最適化」ではなく、固定パラメータのまま
時系列を複数のテスト窓に分割し、各窓で独立にbacktest.run_backtestを実行して
期待値・勝率が時期によって大きく崩れていないか(過剰適合していないか)を確認する
目的で行う。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_cls, timedelta

import backtest as bt
import execution_model as em
import risk_manager as rm


@dataclass
class WindowResult:
    window_start: str
    window_end: str
    metrics: dict
    trades: list = None  # type: ignore[assignment]


def generate_windows(all_dates: list[str], window_months: int = 3) -> list[tuple[str, str]]:
    if not all_dates:
        return []
    start = date_cls.fromisoformat(all_dates[0])
    end = date_cls.fromisoformat(all_dates[-1])
    windows = []
    cur = start
    while cur < end:
        window_end = min(cur + timedelta(days=30 * window_months), end)
        windows.append((cur.isoformat(), window_end.isoformat()))
        cur = window_end
    return windows


def run_walk_forward(
    signals: list,
    bars_by_code: dict[str, list[dict]],
    *,
    risk_cfg: rm.RiskConfig,
    exec_cfg: em.ExecutionConfig | None = None,
    window_months: int = 3,
) -> list[WindowResult]:
    all_dates = sorted({d for bars in bars_by_code.values() for d in (b["date"] for b in bars)})
    windows = generate_windows(all_dates, window_months=window_months)

    results = []
    for window_start, window_end in windows:
        window_signals = [s for s in signals if window_start <= s.date <= window_end]
        window_bars = {
            code: [b for b in bars if window_start <= b["date"] <= window_end]
            for code, bars in bars_by_code.items()
        }
        window_bars = {code: bars for code, bars in window_bars.items() if bars}
        if not window_bars:
            continue
        result = bt.run_backtest(window_signals, window_bars, risk_cfg=risk_cfg, exec_cfg=exec_cfg)
        metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                      initial_capital_jpy=risk_cfg.initial_capital_jpy)
        results.append(WindowResult(window_start, window_end, metrics, trades=result.trades))
    return results


def pool_metrics(window_results: list[WindowResult], *, initial_capital_jpy: float) -> dict:
    """各ウィンドウの資金をリセットして独立に実行した結果から、取引を1本につなげて
    プールした統計を計算する(指示書「既に確認済みのホールドアウトを新規の未使用
    検証期間として扱わない」への対応。1つの静的な検証期間を繰り返し見るのではなく、
    固定パラメータのまま多数の小さな時系列窓をプールして統計的な検出力を高める)。
    取引を時系列順につなぎ、単一の連続した資金曲線として再構成する(各ウィンドウの
    リセットは資金管理の停止条件をリフレッシュする目的のみで、プール統計は
    1本の連続した運用として評価する)。
    """
    all_trades = sorted((t for w in window_results for t in (w.trades or [])),
                         key=lambda t: t.exit_date or t.entry_date)
    equity = initial_capital_jpy
    chained_curve = []
    for t in all_trades:
        equity += (t.pnl_jpy or 0.0)
        chained_curve.append({"date": t.exit_date or t.entry_date, "equity_jpy": equity,
                               "mark_to_market_equity_jpy": equity})
    if not chained_curve:
        chained_curve = [{"date": None, "equity_jpy": initial_capital_jpy,
                           "mark_to_market_equity_jpy": initial_capital_jpy}]
    metrics = bt.compute_metrics(all_trades, chained_curve, initial_capital_jpy=initial_capital_jpy)
    per_window_dd = [w.metrics["max_drawdown_pct"] for w in window_results if w.metrics["trade_count"] > 0]
    metrics["per_window_max_drawdown_pct"] = {
        "avg": sum(per_window_dd) / len(per_window_dd) if per_window_dd else None,
        "worst": max(per_window_dd) if per_window_dd else None,
    }
    metrics["windows_pooled"] = len(window_results)
    return metrics


def summarize_consistency(window_results: list[WindowResult]) -> dict:
    with_trades = [w for w in window_results if w.metrics["trade_count"] > 0]
    if not with_trades:
        return {"windows_total": len(window_results), "windows_with_trades": 0,
                "windows_positive_expectancy": 0, "note": "有効な窓が無い(取引数不足)"}
    positive = [w for w in with_trades if (w.metrics["expectancy_jpy"] or 0) > 0]
    return {
        "windows_total": len(window_results),
        "windows_with_trades": len(with_trades),
        "windows_positive_expectancy": len(positive),
        "positive_expectancy_share_pct": len(positive) / len(with_trades) * 100,
    }
