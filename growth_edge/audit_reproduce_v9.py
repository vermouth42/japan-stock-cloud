"""Ver.9.0監査指示書 1章・2章: B3の厳密な再現 + 私用監査台帳の出力。

対象SHA: f4d927e22850b156cb7bd32f4a902c6d086883db(Ver.8.8完結、読み取り専用の
基準スナップショット)。本スクリプトは専用の検証ブランチ(audit-fix-v9)・隔離
作業ツリー(../growth-edge-v8-audit-fix/)でのみ実行する。

1章: jquants_client.CACHE_ONLY_MODEをTrueにし、非公開キャッシュ
(cache/jquants_bulk_fetch_progress.jsonl、cache/jquants/)のみを使って
jquants_backtest_build.pyとjquants_strategy_b_matrix.pyのB3を同一入力で
再実行する。キャッシュに無いデータが必要になった場合はjq.CacheOnlyMissで
即時終了する(ネット取得にフォールバックしない)。

2章: backtest.run_backtestのaudit_log機能(本ラウンドでbacktest.pyに追加した、
判定ロジックを変更しない観測専用の追記)を使い、実行ごとに一意なrun_idで
b3_signals.csv・b3_orders.csv・b3_trades.csv・b3_daily_equity.csv・
b3_open_positions.csvを*_audit_data/(Git管理対象外)に出力する。既存JSON
(jquants_backtest_results.json)・旧報告値(BACKTEST_V88_REPORT.md)との誤差を
manifest.jsonのreconciliation節に記録する(推測で一致させない、両系列を保存する)。
"""
from __future__ import annotations

import csv
import hashlib
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import backtest as bt
import breakout as bo
import execution_model as em
import jquants_backtest_build as jb
import jquants_client as jq
import jquants_strategy_b_matrix as jbm
import risk_manager as rm
import security_codes as sc
import walk_forward as wf
import yaml

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "v9_audit_data"  # .gitignoreで除外(本ラウンドで追記する)
RUN_ID = "b3_v9_reproduction"


def _git_sha() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.strip()


def _git_branch() -> str:
    return subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()


def _sha256_of_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_of_list(items: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(items)).encode("utf-8")).hexdigest()


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()

    # --- 1章: ネット取得への無断フォールバックを禁止する ---
    jq.CACHE_ONLY_MODE = True

    cfg_path = ROOT / "config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    master_dates, daily_dates = jb.load_progress_dates()
    bars_by_code_raw = jb.build_bars_by_code(daily_dates)
    bars_by_code = {code: bars for code, bars in bars_by_code_raw.items()
                    if sc.is_common_stock_suffix(code[4])}
    membership = jb.build_growth_membership_by_snapshot(master_dates)

    candidate_codes = sorted(bars_by_code.keys())
    input_hash = _sha256_of_list(
        [f"{c}:{len(bars_by_code[c])}" for c in candidate_codes]
        + [f"master:{d}" for d in master_dates] + [f"daily:{d}" for d in daily_dates]
    )

    # --- jquants_backtest_build.main()相当(B3、共通コード経由) ---
    signals = []
    for code, bars in bars_by_code.items():
        signals.extend(bo.detect_breakout_signals(bars, breakout_lookback=252))
    # 指示書1章「並び順を記録する」: ここでは並び替えを一切行わず、
    # jquants_backtest_build.main()と全く同じ順序(bars_by_codeの辞書反復順、
    # =build_bars_by_code()がcache/jquants/を読んだ順)のまま使う。これにより
    # run_backtest内で同日複数候補が同時保有枠を争う場合の優先順位もオリジナルと
    # 完全一致する(1章「同一入力で実行」を厳密に守るため、ここで独自の並び替えを
    # 導入しない。並び順自体が無根拠である点は4章の指摘としてmanifestに明記する)。

    eligible_signals = [s for s in signals if jb.is_growth_as_of(s.date, membership, s.code)
                         and (lambda cap: cap is not None and jb.MARKET_CAP_MIN_JPY <= cap <= jb.MARKET_CAP_MAX_JPY)
                         (jb.market_cap_jpy_at_open(bars_by_code[s.code], s.date))]

    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    audit_log: list[dict] = []
    result = bt.run_backtest(eligible_signals, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                              audit_log=audit_log, run_id=RUN_ID)
    metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                  initial_capital_jpy=risk_cfg.initial_capital_jpy)
    unsettled_summary = {
        "count": len(result.unsettled_trades),
        "total_unrealized_pnl_jpy": sum(t.pnl_jpy or 0.0 for t in result.unsettled_trades),
        "codes": [t.code for t in result.unsettled_trades],
    }

    # --- jquants_strategy_b_matrix.run_variant()経由でも同一入力で再実行し、
    #     2つのエントリポイントが一致することを確認する(指示書1章)。
    #     audit_logは共有しない(別run_id、台帳は本番側のみ出力)。
    bars_by_code_matrix = jbm.filter_common_stock_only(jb.build_bars_by_code(daily_dates))
    matrix_result = jbm.run_variant("B3_52週高値ブレイク(基準)",
                                     jbm.VARIANTS["B3_52週高値ブレイク(基準)"],
                                     bars_by_code_matrix, membership, risk_cfg, exec_cfg)

    entrypoint_match = (
        matrix_result["metrics"]["trade_count"] == metrics["trade_count"]
        and matrix_result["metrics"]["profit_factor"] == metrics["profit_factor"]
        and matrix_result["eligible_signals"] == len(eligible_signals)
        and matrix_result["raw_signals"] == len(signals)
    )

    # --- ウォークフォワード(プール、3か月窓、既存のまま) ---
    wf_windows = wf.run_walk_forward(eligible_signals, bars_by_code, risk_cfg=risk_cfg,
                                      exec_cfg=exec_cfg, window_months=3)
    wf_pooled = wf.pool_metrics(wf_windows, initial_capital_jpy=risk_cfg.initial_capital_jpy)

    # --- 既存の committed JSON / 旧報告値との照合(指示書2章、推測で合わせない) ---
    existing_json_path = ROOT / "jquants_backtest_results.json"
    existing = json.loads(existing_json_path.read_text(encoding="utf-8")) if existing_json_path.exists() else None

    old_reported_values = {
        "source": "BACKTEST_V88_REPORT.md 3章・6章(commit f4d927e時点のテキスト)",
        "continuous_run": {"trade_count": 51, "profit_factor": 1.7662, "realized_risk_reward": 2.3282,
                            "max_drawdown_pct": 9.98, "total_return_pct": 31.33},
        "walk_forward_pooled": {"trade_count": 51, "profit_factor": 1.457, "realized_risk_reward": 2.081,
                                 "max_drawdown_pct": 10.14, "total_return_pct": 17.6},
    }

    def _diff(a: float | None, b: float | None) -> float | None:
        if a is None or b is None:
            return None
        return a - b

    reconciliation = {
        "explanation": (
            "旧報告値(BACKTEST_V88_REPORT.md、commit f4d927eで最後に編集)と現在の"
            "再現値・committed JSON(jquants_backtest_results.json、commit 5fc8af5で"
            "最後に再生成)は一致しない。git logで確認した通り、jquants_backtest_build.py"
            "とjquants_backtest_results.jsonはcommit 5fc8af5(銘柄コード正規化規則の訂正"
            "=D48。5桁目の器種区分による判定に変更)で最後に更新・再生成されたが、"
            "BACKTEST_V88_REPORT.mdはその後のcommit f4d927eで戦略Aの内容を追記する際に"
            "B3のPF等の数値を再検証せず、D48修正前の数値をそのまま残した(ドキュメント"
            "ドリフト)。D48修正でcandidate_codes(普通株式判定)が変わったため、"
            "再実行結果のPF等が旧報告値からわずかに変化した。これは戦略ロジックの"
            "事後変更ではなく、既に適用済みのバグ修正(D48)が後から再反映された結果で"
            "ある。なお同じVer.8.8内の別文書STRATEGY_B_REPORT.mdは総利益率+31.05%"
            "(現在値と一致)を記載しており、BACKTEST_V88_REPORT.mdのみが古い数値を"
            "残していた(文書間の不整合)。"
        ),
        "current_reproduction_vs_existing_json": {
            "profit_factor_diff": _diff(metrics["profit_factor"],
                                         existing["metrics"]["profit_factor"] if existing else None),
            "trade_count_diff": _diff(metrics["trade_count"],
                                       existing["metrics"]["trade_count"] if existing else None),
            "note": "0ならcommitted JSONと完全一致(ドリフト無し)。",
        },
        "current_reproduction_vs_old_reported_continuous_run": {
            "profit_factor_diff": metrics["profit_factor"] - old_reported_values["continuous_run"]["profit_factor"],
            "realized_risk_reward_diff": metrics["realized_risk_reward"] - old_reported_values["continuous_run"]["realized_risk_reward"],
            "max_drawdown_pct_diff": metrics["max_drawdown_pct"] - old_reported_values["continuous_run"]["max_drawdown_pct"],
            "total_return_pct_diff": metrics["total_return_pct"] - old_reported_values["continuous_run"]["total_return_pct"],
        },
        "current_reproduction_vs_old_reported_walk_forward": {
            "profit_factor_diff": wf_pooled["profit_factor"] - old_reported_values["walk_forward_pooled"]["profit_factor"],
            "realized_risk_reward_diff": wf_pooled["realized_risk_reward"] - old_reported_values["walk_forward_pooled"]["realized_risk_reward"],
            "max_drawdown_pct_diff": wf_pooled["max_drawdown_pct"] - old_reported_values["walk_forward_pooled"]["max_drawdown_pct"],
            "total_return_pct_diff": wf_pooled["total_return_pct"] - old_reported_values["walk_forward_pooled"]["total_return_pct"],
        },
        "old_reported_values": old_reported_values,
        "current_values": {"continuous_run": metrics, "walk_forward_pooled": wf_pooled},
    }

    # --- Ver.9.0 P0修正の前後比較(指示書「B3の修正前後の成績比較」対応) ---
    # 「修正前」= 本ラウンドでbacktest.pyに加えたP0修正(寄付き発注時の先読み排除、
    # 期末未決済建玉の実現統計からの除外)を適用する前、つまり現在committedな
    # jquants_backtest_results.json(audit-fix-v9ブランチの基準元であるcommit 87e496c
    # 時点の挙動、f4d927e以来ロジック不変)。「修正後」= 本run(このスクリプト)。
    p0_fix_before_after = None
    if existing is not None:
        before = existing["metrics"]
        p0_fix_before_after = {
            "before_trade_count": before["trade_count"], "after_trade_count": metrics["trade_count"],
            "before_profit_factor": before["profit_factor"], "after_profit_factor": metrics["profit_factor"],
            "before_realized_risk_reward": before["realized_risk_reward"],
            "after_realized_risk_reward": metrics["realized_risk_reward"],
            "before_max_drawdown_pct": before["max_drawdown_pct"], "after_max_drawdown_pct": metrics["max_drawdown_pct"],
            "before_total_return_pct": before["total_return_pct"], "after_total_return_pct": metrics["total_return_pct"],
            "after_unsettled_trades_excluded_from_above": unsettled_summary,
            "note": ("before値は修正前のbacktest.py(window末尾の未決済建玉を無条件でtradesに"
                     "含めていた、数量決定に当日実際の始値を使っていた)による既存committed JSON。"
                     "after値は本ラウンドのP0修正(前日終値基準の数量決定、期末未決済建玉を"
                     "unsettled_tradesに分離)を適用した再実行。"),
        }

    # --- manifest.json(指示書1章) ---
    manifest = {
        "run_id": RUN_ID,
        "started_at_utc": started_at,
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": time.monotonic() - t0,
        "environment": {
            "python_version": sys.version, "platform": platform.platform(),
        },
        "git": {"sha": _git_sha(), "branch": _git_branch(),
                "audit_target_sha_full": "f4d927e22850b156cb7bd32f4a902c6d086883db"},
        "config_hash_sha256": _sha256_of_file(cfg_path),
        "input_hash_sha256": input_hash,
        "data_period": {
            "master_snapshots_used": len(master_dates),
            "daily_dates_used": len(daily_dates),
            "daily_date_range": [daily_dates[0], daily_dates[-1]] if daily_dates else None,
            "master_date_range": [master_dates[0], master_dates[-1]] if master_dates else None,
        },
        "counts": {
            "candidate_codes": len(bars_by_code),
            "raw_signals": len(signals),
            "eligible_signals": len(eligible_signals),
            "trade_count": result.trades.__len__(),
            "unsettled_trade_count": len(result.unsettled_trades),
        },
        "p0_fix_before_after": p0_fix_before_after,
        "ordering": "signalsはjquants_backtest_build.main()と全く同じ順序(独自の並び替えは"
                     "行っていない): bars_by_codeの辞書反復順(=build_bars_by_code()が"
                     "cache/jquants/の日足レスポンスをdaily_datesの昇順で読み、各日付内では"
                     "APIレスポンスの行順でコードをdictに追加した順)。run_backtest内で同日に"
                     "複数の適格シグナルが同時保有枠(最大2)を争う場合、この順序がそのまま"
                     "優先順位になっているが、**スコア等による明示的な優先順位付けは一切"
                     "存在しない**(4章「発注前に確定した優先順位」が未実装であることの証跡)。",
        "random_seed": "本バックテストは乱数を使用しない(決定的)。モンテカルロ(monte_carlo.py)の"
                        "みシードを使うが、本run(B3再現)では呼んでいない。",
        "version": "Ver.9.0監査指示書1章・2章",
        "cache_only_mode": True,
        "entrypoint_parity_check": {
            "jquants_backtest_build_main_equivalent": {
                "raw_signals": len(signals), "eligible_signals": len(eligible_signals),
                "trade_count": metrics["trade_count"], "profit_factor": metrics["profit_factor"],
            },
            "jquants_strategy_b_matrix_run_variant": matrix_result,
            "match": entrypoint_match,
        },
        "reconciliation": reconciliation,
    }
    (OUT_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # --- 2章: 私用監査台帳 ---
    # b3_signals.csv: 全候補、銘柄/日、適格判定根拠、棄却理由。
    # 「適格判定時刻」は日足のみのため営業日単位が限界(時刻情報は無い、過大な
    # 精度を主張しない)。
    signal_rows = []
    for sig in signals:
        if not jb.is_growth_as_of(sig.date, membership, sig.code):
            reason = "not_growth_segment_at_signal_date"
        else:
            cap = jb.market_cap_jpy_at_open(bars_by_code[sig.code], sig.date)
            if cap is None:
                reason = "market_cap_unavailable_or_stale"
            elif cap < jb.MARKET_CAP_MIN_JPY:
                reason = "market_cap_below_50oku"
            elif cap > jb.MARKET_CAP_MAX_JPY:
                reason = "market_cap_above_300oku"
            else:
                reason = "eligible"
        signal_rows.append({
            "run_id": RUN_ID, "date": sig.date, "code": sig.code,
            "eligibility_decision_time": f"{sig.date}_close",
            "entry_price": sig.entry_price, "stop_price": sig.stop_price,
            "relative_volume": sig.relative_volume,
            "consolidation_range_pct": sig.consolidation_range_pct,
            "atr_at_entry": sig.atr_at_entry, "rejection_reason": reason,
        })
    with (OUT_DIR / "b3_signals.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(signal_rows[0].keys()))
        w.writeheader()
        w.writerows(signal_rows)

    # b3_orders.csv / b3_daily_equity.csv / b3_open_positions.csv: audit_logから分離。
    orders_fields = ["run_id", "date", "code", "event", "decision_time", "order_time", "fill_time",
                      "order_type", "rank_in_day", "shares", "buying_power_jpy", "entry_price",
                      "exit_price", "planned_risk_jpy", "pnl_jpy", "unfilled_reason"]
    equity_fields = ["run_id", "date", "realized_equity_jpy", "unrealized_pnl_jpy",
                      "mark_to_market_equity_jpy", "open_positions", "peak_equity_jpy",
                      "drawdown_pct", "halted", "halt_reasons"]
    position_fields = ["run_id", "date", "code", "entry_date", "entry_price", "shares",
                        "stop_price", "target_price", "valuation_price", "unrealized_pnl_jpy",
                        "holding_sessions"]

    order_events = {"signal_rejected", "entry_filled", "exit_filled_gap", "exit_filled_intraday",
                     "exit_unfilled_limit_lock", "exit_window_end_mark_to_market",
                     "exit_window_end_unfillable_estimate"}

    with (OUT_DIR / "b3_orders.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=orders_fields, extrasaction="ignore")
        w.writeheader()
        for rec in audit_log:
            if rec["event"] in order_events:
                w.writerow(rec)

    with (OUT_DIR / "b3_daily_equity.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=equity_fields, extrasaction="ignore")
        w.writeheader()
        for rec in audit_log:
            if rec["event"] == "daily_equity":
                w.writerow(rec)

    with (OUT_DIR / "b3_open_positions.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=position_fields, extrasaction="ignore")
        w.writeheader()
        for rec in audit_log:
            if rec["event"] == "open_position_snapshot":
                w.writerow(rec)

    # b3_trades.csv: entry/exit、株数、予定R、純円、純R、約定不能、費用内訳。
    trade_fields = ["code", "signal_date", "entry_date", "entry_price", "stop_price",
                     "target_price", "shares", "planned_risk_jpy", "exit_date", "exit_price",
                     "exit_reason", "holding_sessions", "pnl_jpy", "r_multiple", "fees_jpy",
                     "atr_at_entry"]
    with (OUT_DIR / "b3_trades.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=trade_fields)
        w.writeheader()
        for t in result.trades:
            w.writerow({k: getattr(t, k) for k in trade_fields})

    # b3_unsettled_trades.csv: 指示書P0対応で新設。期末時点でまだ戦略の決済条件に
    # 達していない建玉(時価評価のみ、PF・勝率・実現RRの対象外)を別ファイルで可視化する。
    with (OUT_DIR / "b3_unsettled_trades.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=trade_fields)
        w.writeheader()
        for t in result.unsettled_trades:
            w.writerow({k: getattr(t, k) for k in trade_fields})

    print("reproduced metrics:", json.dumps(metrics, ensure_ascii=False, default=str))
    print("unsettled_trades:", json.dumps(unsettled_summary, ensure_ascii=False, default=str))
    print("walk_forward_pooled:", json.dumps(wf_pooled, ensure_ascii=False, default=str))
    print("entrypoint_match:", entrypoint_match)
    print("p0_fix_before_after:", json.dumps(p0_fix_before_after, ensure_ascii=False, default=str))
    print(f"Wrote manifest.json + 5 ledgers to {OUT_DIR} (local only, not committed).")


if __name__ == "__main__":
    main()
