"""GROWTH EDGE Ver.9.1エンジン再設計・第2回独立監査対応指示6章対応。

新しい研究用エンジン(engine_v91)で、既存キャッシュ(CACHE_ONLY_MODE、ネットワーク
遮断)を使い、戦略B全8変種を再計算する。生値系列(約定)と調整済み系列(シグナル
検出)を明示的に分離し、第2回独立監査が確認した4件の不具合が修正済みであることを
前提に、正式基準(dd_release_policy="none")で全変種を実行する。

本スクリプトはジャンクション先(cache/)を読み取り専用として扱い、出力は
v91_audit_data/(このリポジトリ内、cache/ではない)にのみ書き込む(指示書1章)。
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import jquants_backtest_build as jb
import jquants_client as jq
import jquants_strategy_b_matrix as jbm
import risk_manager as rm
import execution_model as em
import yaml

from engine_v91 import data_provider as dp
from engine_v91 import portfolio_accounting as pa
from engine_v91 import reporting as rp
from engine_v91.engine import run_backtest_v91
from engine_v91.signal_engine import generate_raw_signals

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "v91_audit_data"


def _git_sha() -> str:
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
    return sha + ("-dirty" if status else "")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jq.CACHE_ONLY_MODE = True  # 指示書1章「ネットワークを遮断した再現環境」対応

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    master_dates, daily_dates = dp.load_progress_dates()
    print(f"master snapshots: {len(master_dates)}, daily dates: {len(daily_dates)}", flush=True)

    market_cap_from_valuation = dp.build_market_cap_by_code_from_valuation(daily_dates)
    signal_bars_by_code = dp.build_signal_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    raw_bars_by_code = dp.build_raw_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    signal_bars_by_code = jbm.filter_common_stock_only(signal_bars_by_code)
    raw_bars_by_code = jbm.filter_common_stock_only(raw_bars_by_code)
    print(f"candidate codes (common stock only): {len(raw_bars_by_code)}", flush=True)

    membership = dp.build_growth_membership_by_snapshot(master_dates)
    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    window_start_date = min(min(b["date"] for b in bars) for bars in raw_bars_by_code.values() if bars)
    window_end_date = max(max(b["date"] for b in bars) for bars in raw_bars_by_code.values() if bars)

    out: dict = {
        "run_id": "engine_v91_rerun", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(), "config": "engine_v91、正式基準(dd_release_policy=none)",
        "window_start_date": window_start_date, "window_end_date": window_end_date,
        "candidate_codes": len(raw_bars_by_code), "variants": {},
    }
    stat_out: dict = {
        "run_id": "statistical_validation_v91", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(), "config": "engine_v91、正式基準(dd_release_policy=none)", "variants": {},
    }

    for name, params in jbm.VARIANTS.items():
        raw_signals = generate_raw_signals(signal_bars_by_code, raw_bars_by_code, params)
        eligible = jbm.eligible_signals_for(raw_signals, membership, raw_bars_by_code)
        result = run_backtest_v91(eligible, raw_bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                                   dd_release_policy="none")
        metrics = pa.compute_metrics_v91(result.trades, result.equity_curve,
                                          initial_capital_jpy=risk_cfg.initial_capital_jpy)
        trades = result.trades
        print(name, "raw_signals:", len(raw_signals), "eligible:", len(eligible),
              "trades:", metrics["trade_count"], "PF:", metrics["profit_factor"], flush=True)

        min_equity = (min(p.get("mark_to_market_equity_jpy", p["equity_jpy"]) for p in result.equity_curve)
                      if result.equity_curve else risk_cfg.initial_capital_jpy)
        peak_equity = (max(p["peak_equity_jpy"] for p in result.equity_curve)
                       if result.equity_curve else risk_cfg.initial_capital_jpy)
        damage = max(0.0, risk_cfg.initial_capital_jpy - min_equity)

        out["variants"][name] = {
            "raw_signals": len(raw_signals), "eligible_signals": len(eligible), "metrics": metrics,
            "unsettled_trade_count": len(result.unsettled_trades),
            "dd_halt_trigger_count": result.dd_halt_trigger_count,
            "dd_halt_resume_count": result.dd_halt_resume_count, "dd_halt_days": result.dd_halt_days,
            "principal_damage": {
                "min_equity_jpy": min_equity, "peak_equity_jpy": peak_equity,
                "principal_damage_jpy": damage,
                "principal_damage_pct": damage / risk_cfg.initial_capital_jpy * 100,
            },
        }

        pnls = [t.pnl_jpy or 0.0 for t in trades]
        r_multiples = [t.r_multiple for t in trades if t.r_multiple is not None]
        pf_ci = rp.bootstrap_ci(pnls, rp._profit_factor)
        win_rate_ci = rp.bootstrap_ci(pnls, rp._win_rate)
        mc_grid_block1 = rp.run_monte_carlo_grid(
            r_multiples, trades, initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            window_start_date=window_start_date, window_end_date=window_end_date, block_size=1)
        mc_grid_block5 = rp.run_monte_carlo_grid(
            r_multiples, trades, initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            window_start_date=window_start_date, window_end_date=window_end_date, block_size=5)

        stat_out["variants"][name] = {
            "trade_count": len(trades), "trade_count_warning": len(trades) < 30,
            "profit_factor_bootstrap_ci_95": pf_ci, "win_rate_pct_bootstrap_ci_95": win_rate_ci,
            "profit_concentration": rp.profit_concentration(trades),
            "excluding_top1_trade": rp.excluding_top_trades(trades, 1),
            "excluding_top3_trades": rp.excluding_top_trades(trades, 3),
            "monte_carlo_grid_block1": mc_grid_block1,
            "monte_carlo_grid_block5_autocorrelation_aware": mc_grid_block5,
        }

    (OUT_DIR / "backtest_v91_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (OUT_DIR / "statistical_validation_v91.json").write_text(
        json.dumps(stat_out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'backtest_v91_results.json'}")
    print(f"Wrote {OUT_DIR / 'statistical_validation_v91.json'}")


if __name__ == "__main__":
    main()
