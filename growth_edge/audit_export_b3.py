"""Ver.8.9: 独立監査用データのローカル出力(指示書1章・2章)。

**本スクリプトは既存の戦略ロジック(breakout.py・backtest.py・
jquants_backtest_build.py)を一切変更せず、そのまま呼び出して再現する。**
指示書「監査結果が出るまでは、戦略A・Bのパラメータ変更やバックテスト結果に
合わせた条件変更を行わない」に従い、本スクリプトは出力(監査用データの書き出し)
のみを追加するものであり、シグナル生成・リスク管理・約定ロジックには一切
手を加えていない。

出力先は`audit_data/`(`.gitignore`で除外済み、Git管理対象外)。個別取引明細・
シグナル履歴のような粒度の細かいデータは公開リポジトリに置かない
(指示書「個別の大量取引データを公開GitHubにpushしないこと」)。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import backtest as bt
import breakout as bo
import execution_model as em
import jquants_backtest_build as jb
import risk_manager as rm
import yaml

ROOT = Path(__file__).resolve().parent
AUDIT_DIR = ROOT / "audit_data"


def classify_exclusion(sig, membership, candidate_bars) -> str:
    """raw signalが最終的に除外された理由を分類する(指示書「除外理由を整理する」)。
    jquants_backtest_build.pyの既存のeligibility判定と**全く同じ条件**を使って
    分類するだけで、判定ロジック自体は変更していない。
    """
    if not jb.is_growth_as_of(sig.date, membership, sig.code):
        return "not_growth_segment_at_signal_date"
    cap = jb.market_cap_jpy_at_open(candidate_bars[sig.code], sig.date)
    if cap is None:
        return "market_cap_unavailable_or_stale"
    if cap < jb.MARKET_CAP_MIN_JPY:
        return "market_cap_below_50oku"
    if cap > jb.MARKET_CAP_MAX_JPY:
        return "market_cap_above_300oku"
    return "eligible"


def main() -> None:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))

    master_dates, daily_dates = jb.load_progress_dates()
    bars_by_code = jb.build_bars_by_code(daily_dates)
    import security_codes as sc
    bars_by_code = {code: bars for code, bars in bars_by_code.items()
                    if sc.is_common_stock_suffix(code[4])}
    membership = jb.build_growth_membership_by_snapshot(master_dates)

    signals = []
    for code, bars in bars_by_code.items():
        signals.extend(bo.detect_breakout_signals(bars, breakout_lookback=252))

    # --- シグナル履歴(全件、除外理由付き) ---
    signal_rows = []
    eligible_signals = []
    for sig in signals:
        reason = classify_exclusion(sig, membership, bars_by_code)
        if reason == "eligible":
            eligible_signals.append(sig)
        signal_rows.append({
            "date": sig.date, "code": sig.code, "entry_price": sig.entry_price,
            "stop_price": sig.stop_price, "relative_volume": sig.relative_volume,
            "consolidation_range_pct": sig.consolidation_range_pct,
            "atr_at_entry": sig.atr_at_entry, "eligibility": reason,
        })
    with (AUDIT_DIR / "b3_signal_history.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(signal_rows[0].keys()))
        writer.writeheader()
        writer.writerows(signal_rows)

    exclusion_counts: dict[str, int] = {}
    for row in signal_rows:
        exclusion_counts[row["eligibility"]] = exclusion_counts.get(row["eligibility"], 0) + 1
    print("signal eligibility breakdown:", exclusion_counts)

    # --- バックテスト実行(既存ロジックそのまま) ---
    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()
    result = bt.run_backtest(eligible_signals, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg)
    metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                  initial_capital_jpy=risk_cfg.initial_capital_jpy)
    print("metrics:", json.dumps(metrics, ensure_ascii=False, indent=2, default=str))

    # --- 51取引の明細(指示書2章: 日付・銘柄・損益・R倍率・保有日数・約定条件) ---
    trade_fields = ["code", "signal_date", "entry_date", "entry_price", "stop_price",
                     "target_price", "shares", "planned_risk_jpy", "exit_date", "exit_price",
                     "exit_reason", "holding_sessions", "pnl_jpy", "r_multiple", "fees_jpy",
                     "atr_at_entry"]
    with (AUDIT_DIR / "b3_trades_detail.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=trade_fields)
        writer.writeheader()
        for t in result.trades:
            writer.writerow({k: getattr(t, k) for k in trade_fields})

    # --- 資産推移 ---
    with (AUDIT_DIR / "b3_equity_curve.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["date", "equity_jpy", "mark_to_market_equity_jpy", "open_positions"])
        for p in result.equity_curve:
            writer.writerow([p["date"], p["equity_jpy"],
                              p.get("mark_to_market_equity_jpy", p["equity_jpy"]),
                              p["open_positions"]])

    # --- 取引停止(最大DD等)のログ ---
    with (AUDIT_DIR / "b3_halts.json").open("w", encoding="utf-8") as f:
        json.dump(result.halts, f, ensure_ascii=False, indent=2, default=str)

    # --- 再現に必要な設定・期間・件数のサマリ(監査マニフェストの参照元) ---
    summary = {
        "commit_baseline": "f4d927e",
        "master_snapshots_used": len(master_dates),
        "daily_dates_used": len(daily_dates),
        "daily_date_range": [daily_dates[0], daily_dates[-1]] if daily_dates else None,
        "candidate_codes_used": len(bars_by_code),
        "raw_signals": len(signals),
        "signal_eligibility_breakdown": exclusion_counts,
        "eligible_signals": len(eligible_signals),
        "trade_count": len(result.trades),
        "metrics": metrics,
        "risk_config": {
            "initial_capital_jpy": risk_cfg.initial_capital_jpy,
            "risk_per_trade_pct": risk_cfg.risk_per_trade_pct,
            "max_concurrent_positions": risk_cfg.max_concurrent_positions,
            "max_drawdown_stop_pct": risk_cfg.max_drawdown_stop_pct,
            "margin_multiple": risk_cfg.margin_multiple,
        },
        "market_cap_band_jpy": [jb.MARKET_CAP_MIN_JPY, jb.MARKET_CAP_MAX_JPY],
        "breakout_params": {"breakout_lookback": 252},
    }
    with (AUDIT_DIR / "b3_audit_summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=str)

    print(f"Wrote audit files to {AUDIT_DIR} (local only, not committed to Git).")


if __name__ == "__main__":
    main()
