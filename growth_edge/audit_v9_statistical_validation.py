"""Ver.9.0追加監査指示書7章・開発続行指示5章「統計再検証」対応。

全修正後(正式基準dd_release_policy="none")の戦略B全8変種について、以下を測定する:
  1. ブロックブートストラップ・モンテカルロ(既存monte_carlo.pyを使用、block_size=1と
     block_size=5の両方で連敗・地合い依存の自己相関を考慮した場合を比較)。
  2. PF・勝率のパーセンタイル・ブートストラップ信頼区間(95%、2000回リサンプリング)。
  3. 利益集中度(上位1/3/5取引が総利益に占める割合、銘柄別・月別の集中度)。
  4. 複数検定の注意: 8変種を同時に比較しているため、個々の変種の指標を単独の
     仮説検定結果として解釈しない(多重比較の問題、厳密な補正ではなく注意喚起)。

取引数が30件未満の変種は、指示書「標本不足時は信頼できる推定値として報告しない」
に従い、結果を参考値に留め、trade_count_warning=Trueを明示する。

キャッシュのみで実行する(ネット取得へのフォールバックなし、指示書1章対応)。
"""
from __future__ import annotations

import json
import random
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import backtest as bt
import breakout as bo
import jquants_backtest_build as jb
import jquants_client as jq
import jquants_strategy_b_matrix as jbm
import monte_carlo as mc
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


def _bootstrap_ci(values: list[float], stat_fn, *, n_resamples: int = 2000, seed: int = 7) -> dict:
    """単純なパーセンタイル・ブートストラップ(指示書「信頼区間」対応)。
    取引を1件ずつ独立に復元抽出する(ブロックブートストラップとは別の観点、
    ここでは指標自体の不確実性を見る。連敗等の自己相関はモンテカルロ側で別途見る)。
    """
    if not values:
        return {"point_estimate": None, "ci_low": None, "ci_high": None, "n_resamples": 0}
    rng = random.Random(seed)
    n = len(values)
    point = stat_fn(values)
    resampled = []
    for _ in range(n_resamples):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        s = stat_fn(sample)
        if s is not None:
            resampled.append(s)
    resampled.sort()
    if not resampled:
        return {"point_estimate": point, "ci_low": None, "ci_high": None, "n_resamples": 0}
    lo_idx = int(len(resampled) * 0.025)
    hi_idx = min(int(len(resampled) * 0.975), len(resampled) - 1)
    return {"point_estimate": point, "ci_low": resampled[lo_idx], "ci_high": resampled[hi_idx],
            "n_resamples": len(resampled)}


def _profit_factor(pnls: list[float]) -> float | None:
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = -sum(p for p in pnls if p <= 0)
    return (gross_profit / gross_loss) if gross_loss > 0 else None


def _win_rate(pnls: list[float]) -> float | None:
    if not pnls:
        return None
    return sum(1 for p in pnls if p > 0) / len(pnls) * 100


def _profit_concentration(trades: list) -> dict:
    """第2回独立監査準備指示5章対応。`total_profit_jpy`は**総利益(gross profit、
    勝ち取引のみの合計)**であり、純利益(総利益-総損失)ではない(`top_n_share`の
    分母はgross profit)。この定義を明示する(指示書「分母が総利益か純利益かを
    明記する」)。
    """
    pnls_with_code = [(t.pnl_jpy or 0.0, t.code, (t.exit_date or t.entry_date)[:7]) for t in trades]
    total_profit = sum(p for p, _, _ in pnls_with_code if p > 0)
    sorted_wins = sorted((p for p, _, _ in pnls_with_code if p > 0), reverse=True)

    def top_n_share(n: int) -> float | None:
        if total_profit <= 0 or not sorted_wins:
            return None
        return sum(sorted_wins[:n]) / total_profit * 100

    by_code: dict[str, float] = {}
    by_month: dict[str, float] = {}
    for p, code, month in pnls_with_code:
        by_code[code] = by_code.get(code, 0.0) + p
        by_month[month] = by_month.get(month, 0.0) + p

    codes_sorted = sorted(by_code.items(), key=lambda kv: kv[1], reverse=True)
    months_sorted = sorted(by_month.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "total_profit_jpy": total_profit,
        "total_profit_jpy_definition": "gross_profit(勝ち取引のみの合計、純利益ではない)",
        "top1_trade_share_pct": top_n_share(1),
        "top3_trade_share_pct": top_n_share(3),
        "top5_trade_share_pct": top_n_share(5),
        "distinct_codes": len(by_code),
        "distinct_months": len(by_month),
        "top_code_share_pct": (codes_sorted[0][1] / total_profit * 100
                                if codes_sorted and total_profit > 0 else None),
        "top_code": codes_sorted[0][0] if codes_sorted else None,
        "top_month_share_pct": (months_sorted[0][1] / total_profit * 100
                                 if months_sorted and total_profit > 0 else None),
        "top_month": months_sorted[0][0] if months_sorted else None,
    }


def _excluding_top_trades(trades: list, n_exclude: int) -> dict:
    """第2回独立監査準備指示5章「上位利益取引を除外した場合の結果を報告する」対応。
    利益上位n_exclude件の取引そのものを標本から除外した場合のPF・勝率・取引数を返す
    (上位取引への依存度を、集中度%とは別の角度=除外後の実際の成績で確認する)。
    """
    pnls = [t.pnl_jpy or 0.0 for t in trades]
    sorted_idx = sorted(range(len(pnls)), key=lambda i: pnls[i], reverse=True)
    excluded_idx = set(sorted_idx[:n_exclude])
    remaining = [p for i, p in enumerate(pnls) if i not in excluded_idx]
    return {
        "n_excluded": min(n_exclude, len(pnls)),
        "remaining_trade_count": len(remaining),
        "profit_factor": _profit_factor(remaining),
        "win_rate_pct": _win_rate(remaining),
        "total_pnl_jpy": sum(remaining) if remaining else 0.0,
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jq.CACHE_ONLY_MODE = True

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    master_dates, daily_dates = jb.load_progress_dates()
    market_cap_from_valuation = jb.build_market_cap_by_code_from_valuation(daily_dates)
    bars_by_code = jbm.filter_common_stock_only(jb.build_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation))
    membership = jb.build_growth_membership_by_snapshot(master_dates)
    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    out: dict = {
        "run_id": "statistical_validation_v9", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_sha(), "config": "full_dd_none(正式基準)", "variants": {},
    }

    for name, params in jbm.VARIANTS.items():
        signals = []
        for code, bars in bars_by_code.items():
            signals.extend(bo.detect_breakout_signals(bars, **params))
        eligible = jbm.eligible_signals_for(signals, membership, bars_by_code)
        result = bt.run_backtest(eligible, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                                  dd_release_policy="none")
        trades = result.trades
        pnls = [t.pnl_jpy or 0.0 for t in trades]
        r_multiples = [t.r_multiple for t in trades if t.r_multiple is not None]
        n = len(trades)

        pf_ci = _bootstrap_ci(pnls, _profit_factor)
        win_rate_ci = _bootstrap_ci(pnls, _win_rate)

        mc_block1 = mc.run_monte_carlo_compounding(
            r_multiples, initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            risk_per_trade_pct=risk_cfg.risk_per_trade_pct, block_size=1) if r_multiples else None
        mc_block5 = mc.run_monte_carlo_compounding(
            r_multiples, initial_capital_jpy=risk_cfg.initial_capital_jpy,
            target_capital_jpy=risk_cfg.initial_capital_jpy * 10,
            risk_per_trade_pct=risk_cfg.risk_per_trade_pct, block_size=5) if r_multiples else None

        out["variants"][name] = {
            "trade_count": n, "trade_count_warning": n < 30,
            "profit_factor_bootstrap_ci_95": pf_ci,
            "win_rate_pct_bootstrap_ci_95": win_rate_ci,
            "profit_concentration": _profit_concentration(trades),
            "excluding_top1_trade": _excluding_top_trades(trades, 1),
            "excluding_top3_trades": _excluding_top_trades(trades, 3),
            "monte_carlo_block1": vars(mc_block1) if mc_block1 else None,
            "monte_carlo_block5_autocorrelation_aware": vars(mc_block5) if mc_block5 else None,
        }
        print(name, "n=", n, "PF point/CI:", pf_ci["point_estimate"], pf_ci["ci_low"], pf_ci["ci_high"],
              flush=True)

    (OUT_DIR / "statistical_validation_v9.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'statistical_validation_v9.json'}")


if __name__ == "__main__":
    main()
