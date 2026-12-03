"""パイプライン実行とレポート生成(指示書7章・10章)。

universe.py で選定したユニバースに対し、戦略B(breakout.py、実データで検証可能)の
シグナルを検出し、backtest.py でシミュレーションし、walk_forward.py と
monte_carlo.py で検証したうえで、以下を出力する。
  - backtest_results.json : 指標一式(機械可読)
  - trades.csv            : 個別取引
  - equity_curve.csv       : 資金曲線
  - BACKTEST_REPORT.md     : 日本語の報告書(暫定採用基準との照合を含む)

戦略A(決算サプライズ)・戦略C(テーマ初動)は、決算日程・公式材料の発表時刻を
自動取得できるデータ源が無いため(DATA_AUDIT.md)、本レポートでは「データ未接続」
として明示し、模擬データによる動作確認は別途tests/で行う。実データのバックテスト
結果としては報告しない(成績を捏造しない)。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import yaml

import backtest as bt
import breakout as bo
import execution_model as em
import monte_carlo as mc
import risk_manager as rm
import universe as uv
import walk_forward as wf

ROOT = Path(__file__).resolve().parent
CACHE_DIR = ROOT / "cache"


def load_bars(csv_path: Path) -> dict[str, list[dict]]:
    bars_by_code: dict[str, list[dict]] = {}
    with csv_path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            code = row["code"]
            bars_by_code.setdefault(code, []).append({
                "date": row["date"], "code": code,
                "open": float(row["open"]), "high": float(row["high"]),
                "low": float(row["low"]), "close": float(row["close"]),
                "volume": int(row["volume"]),
            })
    for code in bars_by_code:
        bars_by_code[code].sort(key=lambda b: b["date"])
    return bars_by_code


def build_universe(cfg: dict, bars_by_code: dict[str, list[dict]]) -> dict:
    growth_list = json.loads((ROOT / "jpx_growth_list.json").read_text(encoding="utf-8"))
    all_rows = [b for bars in bars_by_code.values() for b in bars]
    latest_date = max(b["date"] for b in all_rows)
    manifest = uv.build_candidate_universe(
        growth_list, all_rows,
        version="universe-20261201-01",
        selection_asof=latest_date,
        effective_from=latest_date,
        max_symbols=cfg["universe"]["max_symbols"],
        focus_symbols=cfg["universe"]["focus_symbols"],
        candidate_symbols=cfg["universe"]["candidate_symbols"],
    )
    uv.validate_universe(manifest)
    uv.save_snapshot(manifest)
    return manifest


def run_pipeline() -> dict:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    bars_by_code = load_bars(CACHE_DIR / "growth_daily.csv")

    manifest = build_universe(cfg, bars_by_code)
    universe_codes = manifest["codes"]
    universe_bars = {c: bars_by_code[c] for c in universe_codes if c in bars_by_code}

    strat_b_cfg = cfg["strategy_b_breakout"]
    signals = []
    for code, bars in universe_bars.items():
        signals.extend(bo.detect_breakout_signals(
            bars,
            relative_volume_min=strat_b_cfg["relative_volume_min"],
            ma_periods=tuple(strat_b_cfg["ma_periods"]),
        ))

    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    result = bt.run_backtest(signals, universe_bars, risk_cfg=risk_cfg, exec_cfg=exec_cfg)
    metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                  initial_capital_jpy=risk_cfg.initial_capital_jpy)

    wf_results = wf.run_walk_forward(signals, universe_bars, risk_cfg=risk_cfg, exec_cfg=exec_cfg)
    wf_summary = wf.summarize_consistency(wf_results)

    trade_pnls = [t.pnl_jpy for t in result.trades if t.pnl_jpy is not None]
    mc_result = mc.run_monte_carlo(
        trade_pnls,
        initial_capital_jpy=cfg["capital"]["initial_jpy"],
        target_capital_jpy=cfg["capital"]["target_jpy"],
    )

    adoption = cfg["backtest"]["adoption_criteria"]
    adoption_check = {
        "profit_factor_min": {
            "required": adoption["profit_factor_min"],
            "actual": metrics["profit_factor"],
            "pass": (metrics["profit_factor"] or 0) >= adoption["profit_factor_min"],
        },
        "realized_risk_reward_min": {
            "required": adoption["realized_risk_reward_min"],
            "actual": metrics["realized_risk_reward"],
            "pass": (metrics["realized_risk_reward"] or 0) >= adoption["realized_risk_reward_min"],
        },
        "max_drawdown_pct_max": {
            "required": adoption["max_drawdown_pct_max"],
            "actual": metrics["max_drawdown_pct"],
            "pass": metrics["max_drawdown_pct"] <= adoption["max_drawdown_pct_max"],
        },
        "trades_per_strategy_target": {
            "required": adoption["trades_per_strategy_target"],
            "actual": metrics["trade_count"],
            "pass": metrics["trade_count"] >= adoption["trades_per_strategy_target"],
        },
    }

    return {
        "universe": manifest,
        "signals_found": len(signals),
        "metrics": metrics,
        "walk_forward_summary": wf_summary,
        "walk_forward_windows": [
            {"window_start": w.window_start, "window_end": w.window_end, "metrics": w.metrics}
            for w in wf_results
        ],
        "monte_carlo": vars(mc_result),
        "adoption_check": adoption_check,
        "trades": result.trades,
        "equity_curve": result.equity_curve,
        "halts": result.halts,
    }


def write_outputs(pipeline_result: dict) -> None:
    trades = pipeline_result["trades"]
    with (ROOT / "trades.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["code", "signal_date", "entry_date", "entry_price", "stop_price",
                          "target_price", "shares", "exit_date", "exit_price", "exit_reason",
                          "holding_sessions", "pnl_jpy", "r_multiple", "fees_jpy"])
        for t in trades:
            writer.writerow([t.code, t.signal_date, t.entry_date, t.entry_price, t.stop_price,
                              t.target_price, t.shares, t.exit_date, t.exit_price, t.exit_reason,
                              t.holding_sessions, t.pnl_jpy, t.r_multiple, t.fees_jpy])

    with (ROOT / "equity_curve.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["date", "equity_jpy", "mark_to_market_equity_jpy", "open_positions"])
        for p in pipeline_result["equity_curve"]:
            writer.writerow([p["date"], p["equity_jpy"],
                              p.get("mark_to_market_equity_jpy", p["equity_jpy"]),
                              p["open_positions"]])

    json_safe = {k: v for k, v in pipeline_result.items() if k not in ("trades", "equity_curve")}
    (ROOT / "backtest_results.json").write_text(
        json.dumps(json_safe, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # BACKTEST_REPORT.mdは手動で保守する包括的な報告書(Ver.8.1〜)のため、
    # ここでは自動生成版を別名で出力し、BACKTEST_REPORT.md自体は上書きしない。
    (ROOT / "backtest_report_autogen.md").write_text(render_report_md(pipeline_result), encoding="utf-8")


def render_report_md(r: dict) -> str:
    m, ac, mcr, wfs = r["metrics"], r["adoption_check"], r["monte_carlo"], r["walk_forward_summary"]
    u = r["universe"]
    lines = [
        "# BACKTEST_REPORT.md — 戦略B(高値更新ブレイクアウト)バックテスト結果",
        "",
        "本レポートは実データ(Yahoo Finance無料API経由、独自取得)のみを用いた結果である。",
        "戦略A・戦略Cは決算日程・公式材料発表時刻の自動データ源が無いため、"
        "本レポートには含めない(IMPLEMENTATION_STATUS.md参照)。",
        "",
        "## ユニバース",
        f"- 選定版: {u['version']}（選定基準日 {u['selection_asof']}）",
        f"- 東証グロース(内国株式)から市場区分フィルタ(実データ)で抽出後、"
        f"時価総額フィルタ適用={u['is_market_cap_filter_applied']}",
        f"- 監視銘柄数: {len(u['codes'])} / 重点監視: {len(u['focus_watch_codes'])} / "
        f"実戦候補: {len(u['top_candidate_codes'])}",
        "",
        "## 検出シグナル数",
        f"- {r['signals_found']} 件",
        "",
        "## バックテスト指標",
        f"- 取引数: {m['trade_count']}",
        f"- 勝率: {_fmt_pct(m['win_rate_pct'])}",
        f"- プロフィットファクター: {_fmt(m['profit_factor'])}",
        f"- 期待値: {_fmt_jpy(m['expectancy_jpy'])}",
        f"- 実現リスクリワード(平均利益÷平均損失): {_fmt(m['realized_risk_reward'])}",
        f"- 平均R倍数(勝率込み): {_fmt(m['avg_r_multiple'])}",
        f"- 最大ドローダウン: {_fmt_pct(m['max_drawdown_pct'])}",
        f"- 総利益率: {_fmt_pct(m['total_return_pct'])}",
        f"- 最大連敗数: {m['max_losing_streak']}",
        f"- 平均保有期間: {_fmt(m['avg_holding_sessions'])} 営業日",
        f"- 手数料・スリッページ込み: 上記全てに反映済み(execution_model.py)",
        "",
        "## 暫定採用基準との照合",
    ]
    for key, v in ac.items():
        status = "合格" if v["pass"] else "未達"
        lines.append(f"- {key}: 基準={v['required']} 実績={_fmt(v['actual'])} → **{status}**")
    overall_pass = all(v["pass"] for v in ac.values())
    lines += [
        "",
        f"**総合判定: {'採用基準を満たす' if overall_pass else '未達 — 成績を良く見せるための条件変更は行っていない'}**",
        "",
        "## ウォークフォワード(固定パラメータでの時系列安定性確認)",
        f"- 窓数: {wfs.get('windows_total', 0)} / 取引有り窓: {wfs.get('windows_with_trades', 0)} / "
        f"期待値プラス窓: {wfs.get('windows_positive_expectancy', 0)}",
        "",
        "## モンテカルロシミュレーション",
        f"- シミュレーション回数: {mcr['n_simulations']}",
        f"- 100万円→1,000万円 到達確率: {_fmt_pct(mcr['prob_reach_target'] * 100)}",
        f"- 到達までの取引数(中央値、営業日数ではない): {_fmt(mcr['median_trades_to_target'])}",
        f"- 破綻(初期資金の50%以下)確率: {_fmt_pct(mcr['prob_ruin'] * 100)}",
        f"- 最大ドローダウン(95パーセンタイル): {_fmt_pct(mcr['worst_drawdown_pct_p95'])}",
    ]
    if mcr.get("trade_count_warning"):
        lines.append("- **注意: 取引数が少なく(30件未満)、モンテカルロ結果の信頼性は限定的**")
    return "\n".join(lines) + "\n"


def _fmt(v) -> str:
    return "N/A" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))


def _fmt_pct(v) -> str:
    return "N/A" if v is None else f"{v:.2f}%"


def _fmt_jpy(v) -> str:
    return "N/A" if v is None else f"{v:,.0f}円"


if __name__ == "__main__":
    pipeline_result = run_pipeline()
    write_outputs(pipeline_result)
    print("done. trade_count =", pipeline_result["metrics"]["trade_count"])
