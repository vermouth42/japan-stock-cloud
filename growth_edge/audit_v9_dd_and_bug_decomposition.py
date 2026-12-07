"""GROWTH EDGE Ver.9.0追加監査指示書 1章・2章対応。

1章「DD停止解除条件の再設計」: 全修正適用後のエンジンを基準に、
  dd_release_policy("none"/"cooldown"5・10・20営業日/"no_dd_stop")の5方式を
  B1〜B8の8変種で比較する。自動解除なし(none)が正式な比較基準であり、
  他の4方式(クールダウン3種・DD停止なし)は研究用途専用である
  (成績を良くする目的で解除日数を選んではならない、指示書の明示的制約)。

2章「修正要因の分離」: 旧実装(old)を基準に、以下5つの修正を個別・組み合わせ・
  全適用で比較し、B6/B7のPF回復が満席分離とDD解除のどちらに依存しているかを
  明確にする:
    - 満席とリスク停止の分離(legacy_capacity_risk_conflation)
    - DD停止解除条件(dd_release_policy、満席分離適用後のみ意味を持つ)
    - 寄付き先読み排除(legacy_lookahead_sizing)
    - 期末未決済建玉の分離(legacy_window_end_settles_pnl)
    - 同一寄付きの決済資金・買付上限価格の追加監査
      (legacy_same_open_settlement_funds_available・legacy_preopen_cost_and_price_cap)

旧実装再現用のlegacy_*フラグ・dd_release_policy="cooldown"/"no_dd_stop"は、
いずれも研究用途専用であり、本番運用経路(jquants_backtest_build.py・
jquants_strategy_b_matrix.pyのmain())では使われていない(既定値のみを使う)。

キャッシュのみで実行する(ネット取得へのフォールバックなし、指示書1章対応)。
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

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "v9_audit_data"

ALL_LEGACY_TRUE = dict(
    legacy_lookahead_sizing=True, legacy_window_end_settles_pnl=True,
    legacy_capacity_risk_conflation=True, legacy_same_open_settlement_funds_available=True,
    legacy_preopen_cost_and_price_cap=True,
)
ALL_LEGACY_FALSE = dict(
    legacy_lookahead_sizing=False, legacy_window_end_settles_pnl=False,
    legacy_capacity_risk_conflation=False, legacy_same_open_settlement_funds_available=False,
    legacy_preopen_cost_and_price_cap=False,
)


def _git_sha() -> str:
    """監査台帳の正確性のため、作業ツリーがコミット済み状態と一致しない場合は
    "-dirty"を付与する(指示書「同一run_idの台帳からJSON・報告書を生成する」の
    前提として、記録したgit_shaが実際に実行したコードを正しく表すことを保証する)。"""
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
    return sha + ("-dirty" if status else "")


def _merge(base: dict, **overrides) -> dict:
    out = dict(base)
    out.update(overrides)
    return out


# --- 2章: 修正要因の分離(旧実装を基準に個別・組み合わせ・全適用) ---
DECOMPOSITION_CONFIGS: dict[str, dict] = {
    "old": dict(ALL_LEGACY_TRUE, dd_release_policy="none"),  # dd_release_policyは満席分離後のみ意味を持つ(旧実装では無視される)
    "capacity_separation_only": _merge(ALL_LEGACY_TRUE, legacy_capacity_risk_conflation=False,
                                        dd_release_policy="none"),
    "capacity_separation_plus_dd_cooldown20": _merge(
        ALL_LEGACY_TRUE, legacy_capacity_risk_conflation=False, dd_release_policy="cooldown"),
    "lookahead_fix_only": _merge(ALL_LEGACY_TRUE, legacy_lookahead_sizing=False, dd_release_policy="none"),
    "window_end_fix_only": _merge(ALL_LEGACY_TRUE, legacy_window_end_settles_pnl=False, dd_release_policy="none"),
    "settlement_funds_fix_only": _merge(ALL_LEGACY_TRUE, legacy_same_open_settlement_funds_available=False,
                                         dd_release_policy="none"),
    "preopen_cost_price_cap_fix_only": _merge(ALL_LEGACY_TRUE, legacy_preopen_cost_and_price_cap=False,
                                               dd_release_policy="none"),
    "full_dd_none": dict(ALL_LEGACY_FALSE, dd_release_policy="none"),  # 正式な比較基準(全修正後)
    "full_dd_cooldown20_research": dict(ALL_LEGACY_FALSE, dd_release_policy="cooldown"),  # 研究用途専用
}

# --- 1章: DD停止解除条件の再設計(全修正適用後のエンジンを基準に5方式を比較) ---
DD_POLICY_CONFIGS: dict[str, dict] = {
    "none_no_auto_release": dict(ALL_LEGACY_FALSE, dd_release_policy="none"),  # 正式な比較基準
    "cooldown_5_sessions_research_only": dict(ALL_LEGACY_FALSE, dd_release_policy="cooldown",
                                               _cooldown_sessions=5),
    "cooldown_10_sessions_research_only": dict(ALL_LEGACY_FALSE, dd_release_policy="cooldown",
                                                _cooldown_sessions=10),
    "cooldown_20_sessions_research_only": dict(ALL_LEGACY_FALSE, dd_release_policy="cooldown",
                                                _cooldown_sessions=20),
    "no_dd_stop_research_only": dict(ALL_LEGACY_FALSE, dd_release_policy="no_dd_stop"),
}

HALT_RECOUNT_VARIANTS = ["B1_20日高値ブレイク", "B2_60日高値ブレイク",
                          "B6_120日高値ブレイク", "B7_年初来高値ブレイク"]


def _halt_breakdown(halts: list[dict], *, legacy_conflation: bool) -> dict:
    if not halts:
        return {"total_halt_days": 0, "capacity_only_days": 0, "true_risk_halt_days": 0,
                "drawdown_halt_days": 0, "dd_halt_trigger_count": 0, "dd_halt_resume_count": 0}
    total = len(halts)
    if legacy_conflation:
        capacity_only = sum(1 for h in halts
                             if not any("drawdown" in r or "loss" in r for r in h.get("reasons", [])))
        return {"total_halt_days": total, "capacity_only_days": capacity_only,
                "true_risk_halt_days": total - capacity_only, "drawdown_halt_days": None,
                "note": "旧実装は満席とリスク停止が同一フラグのため、reasons文字列から粗く分類。"}
    capacity_only = sum(1 for h in halts if h.get("capacity_full") and not h.get("daily_or_weekly_loss_halt")
                         and not h.get("dd_block_active") and not h.get("insufficient_funds"))
    drawdown_halt_days = sum(1 for h in halts if h.get("dd_block_active"))
    true_risk = sum(1 for h in halts if h.get("daily_or_weekly_loss_halt"))
    return {"total_halt_days": total, "capacity_only_days": capacity_only,
            "true_risk_halt_days": true_risk, "drawdown_halt_days": drawdown_halt_days}


def _principal_damage(equity_curve: list[dict], initial_capital_jpy: float) -> dict:
    if not equity_curve:
        return {"min_equity_jpy": initial_capital_jpy, "principal_damage_jpy": 0.0,
                "principal_damage_pct": 0.0, "ended_below_principal": False}
    min_equity = min(p.get("mark_to_market_equity_jpy", p["equity_jpy"]) for p in equity_curve)
    final_equity = equity_curve[-1].get("mark_to_market_equity_jpy", equity_curve[-1]["equity_jpy"])
    damage = max(0.0, initial_capital_jpy - min_equity)
    return {
        "min_equity_jpy": min_equity,
        "peak_equity_jpy": max(p["peak_equity_jpy"] for p in equity_curve),
        "principal_damage_jpy": damage,
        "principal_damage_pct": damage / initial_capital_jpy * 100,
        "ended_below_principal": final_equity < initial_capital_jpy,
    }


def _run_one(name, params, bars_by_code, membership, base_risk_cfg, exec_cfg, cfg_kwargs):
    cfg_kwargs = dict(cfg_kwargs)
    cooldown_sessions = cfg_kwargs.pop("_cooldown_sessions", None)
    risk_cfg = base_risk_cfg
    if cooldown_sessions is not None:
        import dataclasses
        risk_cfg = dataclasses.replace(base_risk_cfg, drawdown_stop_cooldown_sessions=cooldown_sessions)
    out = jbm.run_variant(name, params, bars_by_code, membership, risk_cfg, exec_cfg,
                           quiet=True, backtest_kwargs=cfg_kwargs)
    is_legacy_capacity = cfg_kwargs.get("legacy_capacity_risk_conflation", False)
    halt_info = _halt_breakdown(out["halts"], legacy_conflation=is_legacy_capacity)
    return out, halt_info


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jq.CACHE_ONLY_MODE = True

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    master_dates, daily_dates = jb.load_progress_dates()
    market_cap_from_valuation = jb.build_market_cap_by_code_from_valuation(daily_dates)
    bars_by_code = jbm.filter_common_stock_only(jb.build_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation))
    membership = jb.build_growth_membership_by_snapshot(master_dates)
    base_risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()
    initial_capital = base_risk_cfg.initial_capital_jpy

    # --- 2章: 修正要因の分離 ---
    decomposition: dict = {
        "run_id": "bug_impact_decomposition_v9", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(), "candidate_codes": len(bars_by_code), "variants": {},
    }
    for name, params in jbm.VARIANTS.items():
        decomposition["variants"][name] = {}
        for config_name, kwargs in DECOMPOSITION_CONFIGS.items():
            out, halt_info = _run_one(name, params, bars_by_code, membership, base_risk_cfg, exec_cfg, kwargs)
            decomposition["variants"][name][config_name] = {
                "raw_signals": out["raw_signals"], "eligible_signals": out["eligible_signals"],
                "metrics": out["metrics"], "unsettled_trade_count": out["unsettled_trade_count"],
                "halt_days_breakdown": halt_info,
            }
            print("[decomp]", config_name, name, "trades:", out["metrics"]["trade_count"],
                  "PF:", out["metrics"]["profit_factor"], flush=True)
    (OUT_DIR / "bug_impact_decomposition_v9.json").write_text(
        json.dumps(decomposition, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'bug_impact_decomposition_v9.json'}")

    # --- 1章: DD停止解除条件の再設計(5方式比較) ---
    dd_policy: dict = {
        "run_id": "dd_policy_comparison_v9", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(), "candidate_codes": len(bars_by_code), "variants": {},
    }
    for name, params in jbm.VARIANTS.items():
        dd_policy["variants"][name] = {}
        for config_name, kwargs in DD_POLICY_CONFIGS.items():
            out, halt_info = _run_one(name, params, bars_by_code, membership, base_risk_cfg, exec_cfg, kwargs)
            raw_result_fields = {
                "dd_halt_trigger_count": out["dd_halt_trigger_count"],
                "dd_halt_resume_count": out["dd_halt_resume_count"],
                "dd_halt_days": out["dd_halt_days"],
            }
            dd_policy["variants"][name][config_name] = {
                "metrics": out["metrics"], "unsettled_trade_count": out["unsettled_trade_count"],
                "halt_days_breakdown": halt_info, **raw_result_fields,
                "principal_damage": out["principal_damage"],
            }
            print("[ddpolicy]", config_name, name, "trades:", out["metrics"]["trade_count"],
                  "PF:", out["metrics"]["profit_factor"], "maxDD:", out["metrics"]["max_drawdown_pct"],
                  flush=True)
    (OUT_DIR / "dd_policy_comparison_v9.json").write_text(
        json.dumps(dd_policy, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'dd_policy_comparison_v9.json'}")


if __name__ == "__main__":
    main()
