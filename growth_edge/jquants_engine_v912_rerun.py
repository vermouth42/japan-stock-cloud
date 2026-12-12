"""GROWTH EDGE Ver.9.1.2(第3回独立監査後の最小修正指示書5章・6章対応)。

既存キャッシュ(CACHE_ONLY_MODE、ネットワーク遮断)のみを使い、engine_v91(Ver.9.1.2、
P0-01〜07修正済み)で戦略B全8変種を現物・信用それぞれで再計算する(8変種×2資金
区分=16run)。jquants_engine_v91_rerun.py(Ver.9.1.1版)からの変更点:

- 最小修正指示書5章「入力実体・実効設定・結果のhashを保存する」対応:
  進捗ログのhashだけでなく、実際に読んだ/equities/bars/dailyキャッシュファイル
  ごとのパス・SHA256・件数・日付を全件manifestへ記録する(_build_input_entity_
  manifest)。実効RiskConfig・ExecutionConfig・戦略params・MC設定・依存package
  版も個別にhashする(_build_effective_config_manifest)。
- 正式run(--formal指定)はgit dirtyをhard failする。指定無しは探索run扱いとし、
  diff hash・dirty状態を結果へ明示して正式runと混同しない。
- 計算結果そのもののcanonical JSON hash(result_content_sha256、実行日時・OSパス
  等を含まない)と、実行envelope全体のhash(run_envelope_sha256)を区別する。
- trades/unsettled/isolated/equity_curve/halts/audit_log(予約・不成・企業行動を
  含む全イベント)を変種・資金区分ごとに個別ファイルへ保存する
  (v91_audit_data_v912/ledgers/、.gitignore済みの私用ディレクトリ、外部送信しない)。
- 戦略B4cは、保存した同一台帳からgross_profit/gross_loss/net/上位除外/最終NAVを
  全て導出する(旧241,046円は出典未確認・検証不能のまま、本ラウンドで「解消」とは
  主張しない)。
"""
from __future__ import annotations

import dataclasses
import hashlib
import importlib.metadata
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
OUT_DIR = ROOT / "v91_audit_data_v912"
LEDGER_DIR = OUT_DIR / "ledgers"
MC_SEED = 11
MC_BLOCK_SIZE_DAYS = 21
MC_N_RESAMPLES = 100
DEPENDENCY_PACKAGES = ("PyYAML", "python-dateutil", "holidays")


def _git_sha_and_dirty() -> tuple[str, bool, str]:
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
    diff_sha = hashlib.sha256(status.encode("utf-8")).hexdigest() if status else ""
    return sha, bool(status), diff_sha


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str | None:
    if not path.exists():
        return None
    return _sha256_bytes(path.read_bytes())


def _canonical_json_sha256(obj) -> str:
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return _sha256_bytes(text.encode("utf-8"))


def _strip_nondeterministic_envelope_fields(d: dict) -> dict:
    """result_content_sha256の計算専用。実行日時・gitのdirty判定等、同一入力・
    同一コードでも実行タイミングによって変わりうるフィールドを除いた浅いコピー。
    """
    exclude = {"generated_at_utc", "python_version", "platform", "git_is_dirty",
               "git_diff_sha256", "run_mode"}
    return {k: v for k, v in d.items() if k not in exclude}


def _build_input_entity_manifest(daily_dates: list[str]) -> dict:
    """最小修正指示書5章「実際に読んだ入力ファイルごとにパス、SHA256、件数、
    endpoint、日付範囲、取得版を本人用manifestへ保存する」対応。
    `/equities/bars/daily`について実際にCACHE_ONLY_MODEで読んだキャッシュ
    ファイルを、進捗ログの日付一覧から`jq._cache_path`で特定し、個別にhashする
    (進捗ログのhash+件数だけで入力同一性を代用しない)。
    """
    entries = []
    for d in daily_dates:
        path = jq._cache_path("/equities/bars/daily", {"date": d})
        rel = str(path.relative_to(ROOT)) if path.exists() else str(path)
        if not path.exists():
            entries.append({"date": d, "path": rel, "sha256": None, "row_count": None,
                             "fetched_at": None, "status": "missing_file"})
            continue
        raw = path.read_bytes()
        try:
            payload = json.loads(raw)
            row_count = len(payload.get("data", []))
            fetched_at = payload.get("fetched_at")
        except json.JSONDecodeError:
            row_count, fetched_at = None, None
        entries.append({"date": d, "path": rel, "sha256": _sha256_bytes(raw),
                         "row_count": row_count, "fetched_at": fetched_at, "status": "ok"})
    combined_sha256 = _canonical_json_sha256([(e["date"], e["sha256"]) for e in entries])
    return {
        "endpoint": "/equities/bars/daily", "file_count": len(entries),
        "combined_content_sha256": combined_sha256,
        "note": "combined_content_sha256は各ファイルの(date, SHA256)全件の正規化JSONを"
                "SHA256したもの。いずれか1ファイルの価格値を1つでも変更すれば、この値は"
                "必ず変化する(進捗ログhash+件数だけでは検出できない、最小修正指示書5章)。",
        "files": entries,
    }


def _build_effective_config_manifest(risk_cfg: rm.RiskConfig, exec_cfg: em.ExecutionConfig,
                                      variant_params: dict, *, max_holding_sessions: int,
                                      dd_release_policy: str, reward_multiple) -> dict:
    """最小修正指示書5章「config.yamlだけでなく、実効RiskConfig、ExecutionConfig、
    戦略params、holding、DD policy、期間、全seed、依存package lockをhashする」対応。
    """
    payload = {
        "risk_cfg": dataclasses.asdict(risk_cfg), "exec_cfg": dataclasses.asdict(exec_cfg),
        "variant_params": variant_params, "max_holding_sessions": max_holding_sessions,
        "dd_release_policy": dd_release_policy, "reward_multiple": reward_multiple,
        "monte_carlo_seed": MC_SEED, "monte_carlo_block_size_days": MC_BLOCK_SIZE_DAYS,
        "monte_carlo_n_resamples": MC_N_RESAMPLES,
    }
    dependency_versions = {}
    for pkg in DEPENDENCY_PACKAGES:
        try:
            dependency_versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            dependency_versions[pkg] = None
    payload["dependency_versions"] = dependency_versions
    return {"effective_config_sha256": _canonical_json_sha256(payload), "effective_config": payload}


def _boundary_market_cap_impact(daily_dates: list[str], market_cap_from_valuation: dict) -> dict:
    """最小修正指示書3章(Ver.9.1.1から継続)。正式系列(valuation厳密)と旧定義
    (bars/dailyのMktCapへフォールバック)で、市場cap境界(50億円・300億円)の
    候補数がどれだけ変わるかを定量化する。
    """
    strict_bars = dp.build_raw_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    strict_bars = jbm.filter_common_stock_only(strict_bars)

    unknown_count = 0
    total_count = 0
    for code, bars in strict_bars.items():
        for b in bars:
            total_count += 1
            if b.get("market_cap_million_jpy") is None:
                unknown_count += 1

    legacy_bars = dp.build_signal_bars_by_code_legacy_mktcap_fallback(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    legacy_bars = jbm.filter_common_stock_only(legacy_bars)
    legacy_fallback_used_count = 0
    legacy_fallback_near_boundary_count = 0
    for code, bars in legacy_bars.items():
        strict_lookup = {b["date"]: b for b in strict_bars.get(code, [])}
        for b in bars:
            strict_b = strict_lookup.get(b["date"])
            if strict_b is None or strict_b.get("market_cap_million_jpy") is not None:
                continue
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
    }


def _trade_to_ledger_dict(t: pa.Trade) -> dict:
    d = dataclasses.asdict(t)
    return d


def _run_one_variant(name: str, params: dict, *, signal_bars_by_code, raw_bars_by_code,
                      membership, risk_cfg: rm.RiskConfig, exec_cfg: em.ExecutionConfig,
                      cash_or_margin: str, window_start_date: str, window_end_date: str,
                      all_dates: list[str]) -> dict:
    raw_signals = generate_raw_signals(signal_bars_by_code, raw_bars_by_code, params)
    eligible = jbm.eligible_signals_for(raw_signals, membership, raw_bars_by_code)
    audit_log: list[dict] = []
    result = run_backtest_v91(eligible, raw_bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                               dd_release_policy="none", audit_log=audit_log)
    metrics = pa.compute_metrics_v91(result.trades, result.equity_curve,
                                      initial_capital_jpy=risk_cfg.initial_capital_jpy)
    print(f"  [{cash_or_margin}] {name} raw_signals:{len(raw_signals)} eligible:{len(eligible)} "
          f"trades:{metrics['trade_count']} PF:{metrics['profit_factor']} "
          f"isolated:{len(result.isolated_trades)} contains_isolated:{result.contains_isolated_positions}",
          flush=True)

    min_equity = (min(p.get("mark_to_market_equity_jpy", p["equity_jpy"]) for p in result.equity_curve)
                  if result.equity_curve else risk_cfg.initial_capital_jpy)
    peak_equity = (max(p["peak_equity_jpy"] for p in result.equity_curve)
                   if result.equity_curve else risk_cfg.initial_capital_jpy)
    damage = max(0.0, risk_cfg.initial_capital_jpy - min_equity)

    # 最小修正指示書5章「個別台帳を保存する」対応。trades/unsettled/isolated/
    # equity_curve/halts/audit_log(予約・不成・企業行動を含む全イベント)を
    # 変種・資金区分ごとに保存する(private、v91_audit_data_v912/、外部送信しない)。
    ledger = {
        "variant": name, "cash_or_margin": cash_or_margin,
        "trades": [_trade_to_ledger_dict(t) for t in result.trades],
        "unsettled_trades": [_trade_to_ledger_dict(t) for t in result.unsettled_trades],
        "isolated_trades": [_trade_to_ledger_dict(t) for t in result.isolated_trades],
        "equity_curve": result.equity_curve, "halts": result.halts,
        "dd_release_policy": result.dd_release_policy,
        "dd_halt_trigger_count": result.dd_halt_trigger_count,
        "dd_halt_resume_count": result.dd_halt_resume_count, "dd_halt_days": result.dd_halt_days,
        "contains_isolated_positions": result.contains_isolated_positions,
        "audit_log": audit_log,
    }
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    ledger_path = LEDGER_DIR / f"{name}_{cash_or_margin}.json"
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    ledger_sha256 = _sha256_file(ledger_path)

    summary = {
        "raw_signals": len(raw_signals), "eligible_signals": len(eligible), "metrics": metrics,
        "unsettled_trade_count": len(result.unsettled_trades),
        "isolated_trade_count": len(result.isolated_trades),
        "contains_isolated_positions": result.contains_isolated_positions,
        "isolated_trades_detail": [
            {"code": t.code, "entry_date": t.entry_date, "exit_date": t.exit_date,
             "isolated_reason": t.isolated_reason, "pnl_jpy": t.pnl_jpy}
            for t in result.isolated_trades
        ],
        "dd_halt_trigger_count": result.dd_halt_trigger_count,
        "dd_halt_resume_count": result.dd_halt_resume_count, "dd_halt_days": result.dd_halt_days,
        "principal_damage": {
            "min_equity_jpy": min_equity, "peak_equity_jpy": peak_equity,
            "principal_damage_jpy": damage,
            "principal_damage_pct": damage / risk_cfg.initial_capital_jpy * 100,
        },
        "ledger_file": str(ledger_path.relative_to(ROOT)), "ledger_file_sha256": ledger_sha256,
        "ledger_event_count": len(audit_log),
    }

    trades = result.trades
    pnls = [t.pnl_jpy or 0.0 for t in trades]
    r_multiples = [t.r_multiple for t in trades if t.r_multiple is not None]
    stat = {
        "trade_count": len(trades), "trade_count_warning": len(trades) < 30,
        "profit_factor_bootstrap_ci_95": rp.bootstrap_ci(pnls, rp._profit_factor),
        "win_rate_pct_bootstrap_ci_95": rp.bootstrap_ci(pnls, rp._win_rate),
        "profit_concentration": rp.profit_concentration(trades),
        "excluding_top1_trade": rp.excluding_top_trades(trades, 1),
        "excluding_top3_trades": rp.excluding_top_trades(trades, 3),
        # P0-07対応: 正式MCは16セルnull+理由。旧方式は参考分析として残す。
        "monte_carlo_daily_block_bootstrap_formal_16_conditions": rp.run_daily_block_bootstrap_grid(
            all_dates, eligible, raw_bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
            max_holding_sessions=5, reward_multiple=None,
            initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            block_size_days=MC_BLOCK_SIZE_DAYS, n_resamples=MC_N_RESAMPLES, seed=MC_SEED),
        "monte_carlo_grid_trade_level_reference_block1": rp.run_monte_carlo_grid(
            r_multiples, trades, initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            window_start_date=window_start_date, window_end_date=window_end_date, block_size=1),
    }
    if name.startswith("B4c"):
        # 第3回独立監査第7節「B4cは同一台帳からgross profit/gross loss/net/上位
        # 除外/最終NAVを生成する。旧241,046円は出典未確認・検証不能のまま」対応。
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        stat["b4c_ledger_derived_summary"] = {
            "gross_profit_jpy": sum(wins), "gross_loss_jpy": -sum(losses),
            "net_pnl_jpy": sum(pnls), "trade_count": len(pnls),
            "final_mark_to_market_equity_jpy": metrics["final_mark_to_market_equity_jpy"],
            "note": "本ラウンドの新台帳からの導出値。旧第2回監査が引用した"
                    "「241,046円」(n=25,PF1.172)は、対応する生の個別取引ログが"
                    "本リポジトリ・キャッシュ履歴のいずれにも現存せず、出典未確認・"
                    "遡及検証不能(現時点)である。新台帳の内部整合は旧矛盾の解消を"
                    "意味しない(第3回独立監査第7節、第5章の指摘どおり)。",
        }
    return {"summary": summary, "stat": stat}


def main() -> None:
    formal = "--formal" in sys.argv
    git_sha, git_dirty, git_diff_sha256 = _git_sha_and_dirty()
    if formal and git_dirty:
        sys.exit(
            "FATAL: --formal run requires a clean working tree (git status --porcelain is empty). "
            "最小修正指示書5章「正式runはclean SHA以外をhard fail」。"
            "現在dirty。git statusを確認し、コミットしてから再実行すること。"
        )
    run_mode = "formal_clean_sha" if formal else "exploratory_dirty_allowed"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jq.CACHE_ONLY_MODE = True

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    master_dates, daily_dates = dp.load_progress_dates()
    print(f"run_mode={run_mode} git_sha={git_sha} dirty={git_dirty}", flush=True)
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

    print("building input entity manifest (hashing all /equities/bars/daily cache files)...", flush=True)
    input_manifest = _build_input_entity_manifest(daily_dates)
    print(f"  input manifest: {input_manifest['file_count']} files, "
          f"combined_content_sha256={input_manifest['combined_content_sha256'][:16]}...", flush=True)

    membership = dp.build_growth_membership_by_snapshot(master_dates)
    risk_cfg_base = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    window_start_date = min(min(b["date"] for b in bars) for bars in raw_bars_by_code.values() if bars)
    window_end_date = max(max(b["date"] for b in bars) for bars in raw_bars_by_code.values() if bars)
    all_dates = sorted({d for bars in raw_bars_by_code.values() for d in (b["date"] for b in bars)})

    out: dict = {
        "run_id": "engine_v912_rerun", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": git_sha, "git_is_dirty": git_dirty, "git_diff_sha256": git_diff_sha256,
        "run_mode": run_mode, "python_version": sys.version, "platform": platform.platform(),
        "config": "engine_v91(Ver.9.1.2、P0-01〜07修正済み)、正式基準(dd_release_policy=none、"
                  "valuation厳密定義)、現物・信用別に8変種を同一入口で再計算",
        "window_start_date": window_start_date, "window_end_date": window_end_date,
        "candidate_codes": len(raw_bars_by_code), "boundary_market_cap_impact": boundary_impact,
        "input_entity_manifest": input_manifest,
        "cash_variants": {}, "margin_variants": {},
    }
    stat_out: dict = {
        "run_id": "statistical_validation_v912", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": git_sha, "run_mode": run_mode,
        "cash_variants": {}, "margin_variants": {},
    }

    for cash_or_margin, allow_margin in (("cash", False), ("margin", True)):
        risk_cfg = dataclasses.replace(risk_cfg_base, allow_margin=allow_margin)
        variants_key = f"{cash_or_margin}_variants"
        for name, params in jbm.VARIANTS.items():
            effective_cfg_manifest = _build_effective_config_manifest(
                risk_cfg, exec_cfg, params, max_holding_sessions=5,
                dd_release_policy="none", reward_multiple=None)
            one = _run_one_variant(
                name, params, signal_bars_by_code=signal_bars_by_code, raw_bars_by_code=raw_bars_by_code,
                membership=membership, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                cash_or_margin=cash_or_margin, window_start_date=window_start_date,
                window_end_date=window_end_date, all_dates=all_dates)
            one["summary"]["effective_config_sha256"] = effective_cfg_manifest["effective_config_sha256"]
            out[variants_key][name] = one["summary"]
            stat_out[variants_key][name] = one["stat"]

    first_variant_name = next(iter(jbm.VARIANTS))
    (OUT_DIR / "effective_config_manifest_sample.json").write_text(
        json.dumps(_build_effective_config_manifest(
            dataclasses.replace(risk_cfg_base, allow_margin=True), exec_cfg,
            jbm.VARIANTS[first_variant_name],
            max_holding_sessions=5, dd_release_policy="none", reward_multiple=None),
            ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    result_content_sha256 = _canonical_json_sha256(_strip_nondeterministic_envelope_fields(out))
    out["result_content_sha256"] = result_content_sha256
    run_envelope_sha256 = _canonical_json_sha256(out)
    out["run_envelope_sha256"] = run_envelope_sha256

    (OUT_DIR / "backtest_v912_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (OUT_DIR / "statistical_validation_v912.json").write_text(
        json.dumps(stat_out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'backtest_v912_results.json'}")
    print(f"Wrote {OUT_DIR / 'statistical_validation_v912.json'}")
    print(f"result_content_sha256={result_content_sha256}")
    print(f"run_envelope_sha256={run_envelope_sha256}")


if __name__ == "__main__":
    main()
