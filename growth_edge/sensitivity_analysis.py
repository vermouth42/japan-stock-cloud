"""戦略Bの追加検証(Ver.8.1、指示書7章「3. 戦略Bの追加検証」)。

学習期間(先頭70%)でパラメータ感応度分析を行い、採用基準を満たすように
パラメータを選び直すことはしない(過剰最適化の防止)。学習期間の結果は
「探索的・診断用」であり、最終評価はホールドアウト期間(残り30%)に対して
指示書既定のベースライン設定のみで行う。これが「正式」判定の対象になる。
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

import backtest as bt
import breakout as bo
import execution_model as em
import risk_manager as rm
import technicals as tech

ROOT = Path(__file__).resolve().parent


def _bars_in_window(bars_by_code: dict[str, list[dict]], start: str, end: str) -> dict[str, list[dict]]:
    out = {}
    for code, bars in bars_by_code.items():
        window = [b for b in bars if start <= b["date"] <= end]
        if window:
            out[code] = window
    return out


BASELINE = dict(
    relative_volume_min=2.0, ma_periods=(20, 100, 200), breakout_lookback=252,
    stop_mode="atr", atr_stop_multiple=1.5, reward_multiple=3.0, max_holding_sessions=5,
)

# Ver.8.2改訂版: 学習期間の感応度分析(Ver.8.1)で判明した「ATRストップが浅く
# 早期に損切りされやすい」問題への対応として、ATRと固定8%の遠い方を採用する
# ストップ方式に事前に変更した(ホールドアウト結果を見てから選んだものではない。
# DECISION_LOG.md参照)。
REVISED_B_WIDER_STOP = dict(BASELINE, stop_mode="atr_floor_fixed", fixed_stop_pct=8.0)


def generate_signals(bars_by_code: dict[str, list[dict]], **params) -> list:
    signal_kwargs = {k: v for k, v in params.items()
                      if k in ("relative_volume_min", "ma_periods", "breakout_lookback",
                                "stop_mode", "atr_stop_multiple", "fixed_stop_pct")}
    signals = []
    entry_style = params.get("entry_style", "breakout")
    for code, bars in bars_by_code.items():
        base_signals = bo.detect_breakout_signals(bars, **signal_kwargs)
        if entry_style == "pullback":
            signals.extend(bo.detect_pullback_entries(
                bars, base_signals, stop_mode=params.get("stop_mode", "atr"),
                atr_stop_multiple=params.get("atr_stop_multiple", 1.5),
                fixed_stop_pct=params.get("fixed_stop_pct", 8.0),
            ))
        else:
            signals.extend(base_signals)
    return signals


def run_variant(bars_by_code: dict[str, list[dict]], risk_cfg: rm.RiskConfig,
                 exec_cfg: em.ExecutionConfig, regime_by_date: dict[str, str] | None,
                 **params) -> dict:
    signals = generate_signals(bars_by_code, **params)
    if params.get("regime_filter") and regime_by_date is not None:
        signals = bt.filter_signals_by_regime(signals, regime_by_date, allowed=("bull",))

    result = bt.run_backtest(
        signals, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
        max_holding_sessions=params.get("max_holding_sessions", 5),
        reward_multiple=params.get("reward_multiple", 3.0),
        trailing_atr_multiple=(params.get("atr_stop_multiple", 1.5)
                                if params.get("stop_mode") == "trailing" else None),
    )
    metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                  initial_capital_jpy=risk_cfg.initial_capital_jpy)
    return {"signals_found": len(signals), "metrics": metrics}


def run_sensitivity_sweep(train_bars: dict[str, list[dict]], risk_cfg, exec_cfg, regime_by_date) -> dict:
    """学習期間のみで、ベースラインから1軸ずつ変更した感応度分析(探索的・診断用)。"""
    sweeps = {
        "breakout_lookback": [20, 60, 120, 252],
        "relative_volume_min": [1.5, 2.0, 3.0, 5.0],
        "ma_periods": [(20, 100, 200), None],
        "stop_mode": ["atr", "fixed_pct", "trailing"],
        "entry_style": ["breakout", "pullback"],
        "reward_multiple": [2.0, 2.5, 3.0],
        "max_holding_sessions": [1, 2, 3, 4, 5],
        "regime_filter": [False, True],
    }
    results = {}
    for axis, values in sweeps.items():
        axis_results = []
        for value in values:
            params = dict(BASELINE)
            params[axis] = value
            r = run_variant(train_bars, risk_cfg, exec_cfg, regime_by_date, **params)
            axis_results.append({"value": str(value), **r["metrics"], "signals_found": r["signals_found"]})
        results[axis] = axis_results
    return results


def run_official_holdout(test_bars: dict[str, list[dict]], risk_cfg, exec_cfg) -> dict:
    """ベースライン設定のみでホールドアウト期間を評価する(正式判定の対象)。"""
    return run_variant(test_bars, risk_cfg, exec_cfg, None, **BASELINE)


if __name__ == "__main__":
    import report as rpt

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    bars_by_code = rpt.load_bars(rpt.CACHE_DIR / "growth_daily.csv")
    index_bars = rpt.load_bars(rpt.CACHE_DIR / "index_daily.csv").get("^N225", [])
    regime_by_date = tech.market_regime_by_date(index_bars) if index_bars else {}

    manifest = json.loads((ROOT / "universes" / "2026-12-01_universe-20261201-01.json").read_text(encoding="utf-8"))
    universe_codes = manifest["codes"]
    universe_bars = {c: bars_by_code[c] for c in universe_codes if c in bars_by_code}

    all_dates = sorted({d for bars in universe_bars.values() for d in (b["date"] for b in bars)})
    train_start, split_date, test_end = bt.split_train_test_by_date(all_dates, train_fraction=0.7)
    print(f"train: {train_start}..{split_date} / holdout: {split_date}..{test_end}")

    train_bars = _bars_in_window(universe_bars, train_start, split_date)
    test_bars = _bars_in_window(universe_bars, split_date, test_end)

    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    sweep = run_sensitivity_sweep(train_bars, risk_cfg, exec_cfg, regime_by_date)
    holdout_train = run_variant(train_bars, risk_cfg, exec_cfg, regime_by_date, **BASELINE)
    holdout_test = run_official_holdout(test_bars, risk_cfg, exec_cfg)

    # Ver.8.2改訂版(事前に決めた1本のみの変更。ホールドアウトを見てからの選び直しはしない)。
    import dataclasses
    exposure_risk_cfg = dataclasses.replace(risk_cfg, max_concurrent_positions=4, risk_per_trade_pct=1.0,
                                             max_total_planned_risk_pct=4.0)

    revised_train = run_variant(train_bars, risk_cfg, exec_cfg, regime_by_date, **REVISED_B_WIDER_STOP)
    revised_test = run_variant(test_bars, risk_cfg, exec_cfg, None, **REVISED_B_WIDER_STOP)
    exposure_train = run_variant(train_bars, exposure_risk_cfg, exec_cfg, regime_by_date, **BASELINE)
    exposure_test = run_variant(test_bars, exposure_risk_cfg, exec_cfg, None, **BASELINE)

    bh_train = bt.buy_and_hold_return_pct(train_bars, start_date=train_start, end_date=split_date)
    bh_test = bt.buy_and_hold_return_pct(test_bars, start_date=split_date, end_date=test_end)
    bh_index_train = bt.buy_and_hold_return_pct({"N225": index_bars}, start_date=train_start, end_date=split_date)
    bh_index_test = bt.buy_and_hold_return_pct({"N225": index_bars}, start_date=split_date, end_date=test_end)

    out = {
        "train_period": [train_start, split_date],
        "holdout_period": [split_date, test_end],
        "sweep_train_period_exploratory": sweep,
        "baseline_train_period": holdout_train["metrics"],
        "baseline_holdout_period_OFFICIAL": holdout_test["metrics"],
        "revised_wider_stop_train_period": revised_train["metrics"],
        "revised_wider_stop_holdout_period_CANDIDATE": revised_test["metrics"],
        "revised_exposure_train_period": exposure_train["metrics"],
        "revised_exposure_holdout_period_CANDIDATE": exposure_test["metrics"],
        "buy_and_hold_universe_pct": {"train": bh_train, "holdout": bh_test},
        "buy_and_hold_nikkei225_pct": {"train": bh_index_train, "holdout": bh_index_test},
    }
    (ROOT / "sensitivity_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("saved sensitivity_results.json")
    print("OFFICIAL holdout trade_count:", holdout_test["metrics"]["trade_count"])
