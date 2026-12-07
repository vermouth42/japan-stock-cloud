"""Ver.9.0追加監査指示書4章「単独修正による影響測定」。

B1/B2/B3/B4/B4c/B6/B7/B8の8変種を同一入力・同一設定で、以下3つの状態で検証する:
  旧実装(old): 本ラウンドのP0/P1修正を一切適用しない(legacy_*を全てTrue)。
  中間(intermediate): 「満席とリスク停止の分離」だけを適用する
    (legacy_capacity_risk_conflation=False、他はTrue)。
  全修正後(full): 本ラウンドの全修正を適用する(legacy_*を全てFalse、既定)。

中間結果には未修正の執行バイアス(寄付き発注の先読み、期末未決済建玉の確定損益
混入)が残るため、戦略採用判断には使用しない(指示書の明示的な制約)。

B1/B2/B6/B7の旧報告「10.5〜13か月停止」について、停止理由を再集計し、満席バグの
修正による影響と真のDD停止による影響を分離する。

キャッシュのみで実行する(ネット取得へのフォールバックなし、指示書1章対応)。
"""
from __future__ import annotations

import json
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

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "v9_audit_data"


def _git_sha() -> str:
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
    return sha + ("-dirty" if status else "")


CONFIGS = {
    "old": dict(legacy_lookahead_sizing=True, legacy_window_end_settles_pnl=True,
                legacy_capacity_risk_conflation=True, legacy_same_open_settlement_funds_available=True,
                legacy_preopen_cost_and_price_cap=True, dd_release_policy="none"),
    "intermediate_capacity_dd_fix_only": dict(legacy_lookahead_sizing=True,
                                                legacy_window_end_settles_pnl=True,
                                                legacy_capacity_risk_conflation=False,
                                                legacy_same_open_settlement_funds_available=True,
                                                legacy_preopen_cost_and_price_cap=True,
                                                dd_release_policy="none"),
    "full": dict(legacy_lookahead_sizing=False, legacy_window_end_settles_pnl=False,
                 legacy_capacity_risk_conflation=False, legacy_same_open_settlement_funds_available=False,
                 legacy_preopen_cost_and_price_cap=False, dd_release_policy="none"),
}

HALT_RECOUNT_VARIANTS = ["B1_20日高値ブレイク", "B2_60日高値ブレイク",
                          "B6_120日高値ブレイク", "B7_年初来高値ブレイク"]


def _halt_reason_breakdown(halts: list[dict], *, legacy: bool) -> dict:
    """halts(result.halts)から、真のDD停止と満席のみの日数を分離して数える。
    legacy=True(旧実装)の場合、halts.append時に"reasons"文字列しか無いため、
    文字列に"drawdown"/"open positions"が含まれるかで判定する(旧実装は
    daily_or_weekly_loss_halt等の個別フラグを持たない)。legacy=Falseの場合は
    capacity_full/daily_or_weekly_loss_halt/drawdown_cooldown_sessions_remainingの
    個別フラグをそのまま使う。"""
    if not halts:
        return {"total_halt_days": 0, "capacity_only_days": 0, "true_risk_halt_days": 0,
                "drawdown_cooldown_days": 0}
    total = len(halts)
    if legacy:
        capacity_only = sum(1 for h in halts
                             if not any("drawdown" in r or "loss" in r for r in h.get("reasons", [])))
        true_risk = total - capacity_only
        return {"total_halt_days": total, "capacity_only_days": capacity_only,
                "true_risk_halt_days": true_risk, "drawdown_cooldown_days": None,
                "note": "旧実装は満席とリスク停止が同一フラグのため、reasons文字列から粗く分類。"}
    capacity_only = sum(1 for h in halts if h.get("capacity_full") and not h.get("daily_or_weekly_loss_halt")
                         and not h.get("dd_block_active") and not h.get("insufficient_funds"))
    drawdown_cooldown_days = sum(1 for h in halts if h.get("dd_block_active"))
    true_risk = sum(1 for h in halts if h.get("daily_or_weekly_loss_halt"))
    return {"total_halt_days": total, "capacity_only_days": capacity_only,
            "true_risk_halt_days": true_risk, "drawdown_cooldown_days": drawdown_cooldown_days}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jq.CACHE_ONLY_MODE = True

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    master_dates, daily_dates = jb.load_progress_dates()
    bars_by_code = jbm.filter_common_stock_only(jb.build_bars_by_code(daily_dates))
    membership = jb.build_growth_membership_by_snapshot(master_dates)
    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    comparison: dict = {
        "run_id": "strategy_before_after_v9",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(),
        "config_hash_note": "config.yaml(risk_cfg.from_config)、exec_cfg既定値",
        "candidate_codes": len(bars_by_code),
        "variants": {},
    }

    for name, params in jbm.VARIANTS.items():
        comparison["variants"][name] = {}
        for config_name, legacy_kwargs in CONFIGS.items():
            out = jbm.run_variant(name, params, bars_by_code, membership, risk_cfg, exec_cfg,
                                   quiet=True, backtest_kwargs=legacy_kwargs)
            is_legacy_capacity = legacy_kwargs["legacy_capacity_risk_conflation"]
            halt_breakdown = _halt_reason_breakdown(out["halts"], legacy=is_legacy_capacity)
            comparison["variants"][name][config_name] = {
                "raw_signals": out["raw_signals"], "eligible_signals": out["eligible_signals"],
                "metrics": out["metrics"], "unsettled_trade_count": out["unsettled_trade_count"],
                "halt_days_breakdown": halt_breakdown,
            }
            print(config_name, name, "trades:", out["metrics"]["trade_count"],
                  "PF:", out["metrics"]["profit_factor"], flush=True)

    (OUT_DIR / "strategy_before_after_v9.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'strategy_before_after_v9.json'}")


if __name__ == "__main__":
    main()
