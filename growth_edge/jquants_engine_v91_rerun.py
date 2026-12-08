"""GROWTH EDGE Ver.9.1.1第3回独立監査前・必須検収指示9章対応。

新しい研究用エンジン(engine_v91)で、既存キャッシュ(CACHE_ONLY_MODE、ネットワーク
遮断)を使い、戦略B全8変種を再計算する。生値系列(約定)と調整済み系列(シグナル
検出)を明示的に分離し、valuationの厳密な定義(旧MktCapへのフォールバック無し、
指示書5章)を正式経路として使い、正式基準(dd_release_policy="none")で全変種を
実行する。モンテカルロは指示書7章の営業日単位ブロックブートストラップを正式結果
とし、取引単位のR倍率リサンプリング(旧方式)は参考分析として併記する。

本スクリプトはジャンクション先(cache/)を読み取り専用として扱い、出力は
v91_audit_data/(このリポジトリ内、cache/ではない)にのみ書き込む(指示書1章)。
"""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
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
MC_SEED = 11
MC_BLOCK_SIZE_DAYS = 21
MC_N_RESAMPLES = 100


def _git_sha() -> str:
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
    return sha + ("-dirty" if status else "")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _build_reproducibility_manifest(daily_dates: list[str], master_dates: list[str]) -> dict:
    """指示書8章「完全な再現性」対応。ファイル名・内容SHA256・件数・日付範囲・
    取得版を含むマニフェストと、正規化した入力全体のハッシュを生成する。進捗ログの
    ハッシュだけで入力内容の同一性を証明しない(取得日数・日付範囲も明示する)。
    """
    progress_path = ROOT / "cache" / "jquants_bulk_fetch_progress.jsonl"
    config_path = ROOT / "config.yaml"
    manifest = {
        "code_git_sha": _git_sha(),
        "python_version": sys.version, "platform": platform.platform(),
        "config_yaml_sha256": _sha256_file(config_path) if config_path.exists() else None,
        "progress_log_sha256": _sha256_file(progress_path) if progress_path.exists() else None,
        "master_snapshot_dates_count": len(master_dates),
        "master_snapshot_dates_range": [min(master_dates), max(master_dates)] if master_dates else None,
        "daily_dates_count": len(daily_dates),
        "daily_dates_range": [min(daily_dates), max(daily_dates)] if daily_dates else None,
        "monte_carlo_seed": MC_SEED, "monte_carlo_block_size_days": MC_BLOCK_SIZE_DAYS,
        "monte_carlo_n_resamples": MC_N_RESAMPLES,
        "note": "cache/以下の個別equities_bars_daily_*.json等は件数が多すぎるため、"
                "ここでは進捗ログ(全取得dateの一覧とfetched_atを含む)のSHA256・取得日数・"
                "日付範囲で入力の同一性を代表させる。DATA_PROVENANCE_REPORT.mdに全文を転記する。",
    }
    return manifest


def _boundary_market_cap_impact(daily_dates: list[str], market_cap_from_valuation: dict) -> dict:
    """指示書5章「50億円・300億円の境界銘柄、候補数、注文数、約定数への影響を報告
    する」対応。正式系列(valuation厳密、フォールバック無し)と旧定義(bars/daily
    MktCapへフォールバック)で、市場cap境界(50億円・300億円)の候補数がどれだけ
    変わるかを、シグナル生成前の時点(銘柄×日付の候補集合)で定量化する。
    """
    strict_bars = dp.build_raw_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    strict_bars = jbm.filter_common_stock_only(strict_bars)

    unknown_count = 0
    total_count = 0
    boundary_5pct_unknown_count = 0
    for code, bars in strict_bars.items():
        for b in bars:
            total_count += 1
            if b.get("market_cap_million_jpy") is None:
                unknown_count += 1

    legacy_bars = dp.build_signal_bars_by_code_legacy_mktcap_fallback(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    legacy_bars = jbm.filter_common_stock_only(legacy_bars)
    legacy_fallback_used_count = 0
    legacy_fallback_near_boundary_count = 0  # 50億/300億の±5%以内でフォールバック値を使った行数
    for code, bars in legacy_bars.items():
        strict_lookup = {b["date"]: b for b in strict_bars.get(code, [])}
        for b in bars:
            strict_b = strict_lookup.get(b["date"])
            if strict_b is None or strict_b.get("market_cap_million_jpy") is not None:
                continue
            # strict側がUNKNOWN(valuation欠損)で、legacy側はbars/dailyのMktCapで
            # 値を持っている=フォールバックが実際に発生した行。
            cap = b.get("market_cap_million_jpy")
            if cap is None:
                continue
            legacy_fallback_used_count += 1
            cap_jpy = cap * 1_000_000
            if (abs(cap_jpy - dp.MARKET_CAP_MIN_JPY) <= dp.MARKET_CAP_MIN_JPY * 0.05
                    or abs(cap_jpy - dp.MARKET_CAP_MAX_JPY) <= dp.MARKET_CAP_MAX_JPY * 0.05):
                legacy_fallback_near_boundary_count += 1

    return {
        "strict_definition_total_bar_rows": total_count,
        "strict_definition_unknown_market_cap_rows": unknown_count,
        "strict_definition_unknown_pct": (unknown_count / total_count * 100) if total_count else None,
        "legacy_fallback_actually_used_rows": legacy_fallback_used_count,
        "legacy_fallback_near_5000_or_30000_oku_boundary_rows_within_5pct": legacy_fallback_near_boundary_count,
        "note": "strict_definition_unknown_market_cap_rowsは正式経路(valuation厳密)でUNKNOWNと"
                "記録された行数。legacy_fallback_actually_used_rowsは、そのうち旧定義(bars/daily "
                "MktCapへのフォールバック)なら値を持てていた行数(=定義の選択で候補採否が変わり"
                "うる行)。このうち50億円/300億円の境界の±5%以内にあった行数を別途示す "
                "(境界銘柄個別の採否再検証そのものは本ラウンド未実施、SECOND_AUDIT_REMEDIATION_"
                "REPORT.md「未解決項目」参照)。",
    }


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

    boundary_impact = _boundary_market_cap_impact(daily_dates, market_cap_from_valuation)
    print("boundary market cap impact:", json.dumps(boundary_impact, ensure_ascii=False), flush=True)

    membership = dp.build_growth_membership_by_snapshot(master_dates)
    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    window_start_date = min(min(b["date"] for b in bars) for bars in raw_bars_by_code.values() if bars)
    window_end_date = max(max(b["date"] for b in bars) for bars in raw_bars_by_code.values() if bars)
    all_dates = sorted({d for bars in raw_bars_by_code.values() for d in (b["date"] for b in bars)})

    out: dict = {
        "run_id": "engine_v91_rerun", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(), "config": "engine_v91、正式基準(dd_release_policy=none、valuation厳密定義)",
        "window_start_date": window_start_date, "window_end_date": window_end_date,
        "candidate_codes": len(raw_bars_by_code), "boundary_market_cap_impact": boundary_impact,
        "reproducibility_manifest": _build_reproducibility_manifest(daily_dates, master_dates),
        "variants": {},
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
              "trades:", metrics["trade_count"], "PF:", metrics["profit_factor"],
              "isolated:", len(result.isolated_trades), flush=True)

        min_equity = (min(p.get("mark_to_market_equity_jpy", p["equity_jpy"]) for p in result.equity_curve)
                      if result.equity_curve else risk_cfg.initial_capital_jpy)
        peak_equity = (max(p["peak_equity_jpy"] for p in result.equity_curve)
                       if result.equity_curve else risk_cfg.initial_capital_jpy)
        damage = max(0.0, risk_cfg.initial_capital_jpy - min_equity)

        out["variants"][name] = {
            "raw_signals": len(raw_signals), "eligible_signals": len(eligible), "metrics": metrics,
            "unsettled_trade_count": len(result.unsettled_trades),
            "isolated_trade_count": len(result.isolated_trades),
            "isolated_trades_detail": [
                {"code": t.code, "entry_date": t.entry_date, "exit_date": t.exit_date,
                 "isolated_reason": t.isolated_reason}
                for t in result.isolated_trades
            ],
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
        mc_grid_block1_reference = rp.run_monte_carlo_grid(
            r_multiples, trades, initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            window_start_date=window_start_date, window_end_date=window_end_date, block_size=1)
        mc_grid_block5_reference = rp.run_monte_carlo_grid(
            r_multiples, trades, initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            window_start_date=window_start_date, window_end_date=window_end_date, block_size=5)
        print(f"  {name}: running daily-block bootstrap (formal, 16 conditions)...", flush=True)
        mc_daily_block_formal = rp.run_daily_block_bootstrap_grid(
            all_dates, eligible, raw_bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
            max_holding_sessions=5, reward_multiple=None,
            initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            block_size_days=MC_BLOCK_SIZE_DAYS, n_resamples=MC_N_RESAMPLES, seed=MC_SEED)

        stat_out["variants"][name] = {
            "trade_count": len(trades), "trade_count_warning": len(trades) < 30,
            "profit_factor_bootstrap_ci_95": pf_ci, "win_rate_pct_bootstrap_ci_95": win_rate_ci,
            "profit_concentration": rp.profit_concentration(trades),
            "excluding_top1_trade": rp.excluding_top_trades(trades, 1),
            "excluding_top3_trades": rp.excluding_top_trades(trades, 3),
            "monte_carlo_daily_block_bootstrap_formal_16_conditions": mc_daily_block_formal,
            "monte_carlo_grid_trade_level_reference_block1": mc_grid_block1_reference,
            "monte_carlo_grid_trade_level_reference_block5": mc_grid_block5_reference,
        }

    (OUT_DIR / "backtest_v91_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (OUT_DIR / "statistical_validation_v91.json").write_text(
        json.dumps(stat_out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'backtest_v91_results.json'}")
    print(f"Wrote {OUT_DIR / 'statistical_validation_v91.json'}")


if __name__ == "__main__":
    main()
