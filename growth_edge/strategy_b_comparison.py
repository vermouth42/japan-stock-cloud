"""戦略Bの再設計: B1〜B5の比較、個別追加効果の検証(Ver.8.3、指示書3章・6章)。

指示書「既に確認済みのホールドアウトを新規の未使用検証期間として扱わない」に対応する
ため、Ver.8.1〜8.2で使った静的な学習70%/ホールドアウト30%分割は今後の判定には使わず、
walk_forward.pyによる多数の小さなローリング窓をプールした統計を正式な検証方法とする
(各窓は固定パラメータで独立に実行し、窓ごとに資金・停止条件をリセットする。これにより
単一の静的な検証期間を繰り返し見る問題と、ドローダウン停止が一度発動すると回復しない
問題の両方を同時に緩和する)。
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
import walk_forward as wf

ROOT = Path(__file__).resolve().parent

# 戦略B1〜B5(指示書3章)。ma_periods等の既定はbreakout.detect_breakout_signalsのまま。
VARIANTS = {
    "B1_20日高値ブレイク": dict(breakout_lookback=20),
    "B2_60日高値ブレイク": dict(breakout_lookback=60),
    "B3_52週高値ブレイク(既定)": dict(breakout_lookback=252),
    "B4_VCP収縮": dict(breakout_lookback=252, require_vcp=True),
    # Ver.8.7追加(指示書5章「20・60・120日・52週高値、年初来高値、カップウィズハンドル、
    # MA20/100/200、ATR・ボラティリティ収縮、出来高急増、相対強度、押し目」の拡張比較)。
    "B6_120日高値ブレイク": dict(breakout_lookback=120),
    "B7_年初来高値ブレイク": dict(breakout_mode="year_to_date"),
    "B8_カップウィズハンドル(52週)": dict(breakout_lookback=252, require_cup_with_handle=True),
}


def generate_signals_for_variant(bars_by_code: dict[str, list[dict]], params: dict,
                                  entry_style: str = "breakout") -> list:
    signals = []
    for code, bars in bars_by_code.items():
        base = bo.detect_breakout_signals(bars, **params)
        if entry_style == "pullback_ma":
            signals.extend(bo.detect_pullback_entries(bars, base, pullback_target="ma"))
        elif entry_style == "pullback_vwap_proxy":
            signals.extend(bo.detect_pullback_entries(bars, base, pullback_target="vwap_proxy"))
        else:
            signals.extend(base)
    return signals


def run_variant_pooled(bars_by_code: dict[str, list[dict]], signals: list,
                        risk_cfg: rm.RiskConfig, exec_cfg: em.ExecutionConfig,
                        window_months: int = 3) -> dict:
    windows = wf.run_walk_forward(signals, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                                   window_months=window_months)
    return wf.pool_metrics(windows, initial_capital_jpy=risk_cfg.initial_capital_jpy)


def utilization_stats(bars_by_code: dict[str, list[dict]], signals: list,
                       risk_cfg: rm.RiskConfig, exec_cfg: em.ExecutionConfig) -> dict:
    """指示書「取引頻度、資金稼働率、平均建玉、資金効率を出力する」への対応。
    単一の連続run(ウィンドウリセット無し)で、市場参加率(時間)・平均建玉を測る。
    """
    result = bt.run_backtest(signals, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg)
    total_days = len(result.equity_curve)
    days_with_position = sum(1 for p in result.equity_curve if p["open_positions"] > 0)
    notionals = [t.entry_price * t.shares for t in result.trades]
    all_dates = sorted({d for bars in bars_by_code.values() for d in (b["date"] for b in bars)})
    trading_days_per_year = 245
    years = len(all_dates) / trading_days_per_year if all_dates else 0
    return {
        "trade_count": len(result.trades),
        "trades_per_year": len(result.trades) / years if years > 0 else None,
        "total_trading_days": total_days,
        "days_with_open_position": days_with_position,
        "capital_utilization_pct_of_days": (days_with_position / total_days * 100) if total_days else None,
        "avg_position_notional_jpy": (sum(notionals) / len(notionals)) if notionals else None,
        "avg_position_notional_pct_of_capital": (
            (sum(notionals) / len(notionals)) / risk_cfg.initial_capital_jpy * 100
        ) if notionals else None,
    }


def dual_benchmark(bars_by_code: dict[str, list[dict]], utilization: dict,
                    start_date: str, end_date: str) -> dict:
    """単純保有(100%エクスポージャー)と、戦略の実際の市場参加率で調整した
    ベンチマーク(指示書「市場参加率を調整したベンチマークと単純保有の両方を比較する」)。
    参加率調整ベンチマーク = 単純保有リターン × 時間加重平均エクスポージャー比率。
    厳密な理論的ベンチマークではなく、簡易な比例近似であることを明記する。
    """
    plain = bt.buy_and_hold_return_pct(bars_by_code, start_date=start_date, end_date=end_date)
    utilization_fraction = (
        (utilization["capital_utilization_pct_of_days"] or 0) / 100
        * (utilization["avg_position_notional_pct_of_capital"] or 0) / 100
    )
    participation_adjusted = plain * utilization_fraction if plain is not None else None
    return {
        "plain_buy_and_hold_pct": plain,
        "participation_adjusted_benchmark_pct": participation_adjusted,
        "exposure_fraction_used": utilization_fraction,
        "note": "参加率調整ベンチマークは単純比例近似(時間加重平均エクスポージャー比率を"
                "単純保有リターンに乗じたもの)であり、厳密な理論値ではない。",
    }


if __name__ == "__main__":
    import report as rpt

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    bars_by_code = rpt.load_bars(rpt.CACHE_DIR / "growth_daily.csv")
    nikkei_bars = rpt.load_bars(rpt.CACHE_DIR / "index_daily.csv").get("^N225", [])
    growth250_bars = rpt.load_bars(rpt.CACHE_DIR / "index_growth250.csv").get("2516", [])

    regime_nikkei = tech.market_regime_by_date(nikkei_bars) if nikkei_bars else {}
    regime_growth250 = tech.market_regime_by_date(growth250_bars) if growth250_bars else {}

    manifest = json.loads((ROOT / "universes" / "2026-12-01_universe-20261201-01.json")
                          .read_text(encoding="utf-8"))
    universe_codes = manifest["codes"]
    universe_bars = {c: bars_by_code[c] for c in universe_codes if c in bars_by_code}
    all_dates = sorted({d for bars in universe_bars.values() for d in (b["date"] for b in bars)})
    start_date, end_date = all_dates[0], all_dates[-1]

    risk_cfg_halt_on = rm.RiskConfig.from_config(cfg)
    import dataclasses
    risk_cfg_halt_off = dataclasses.replace(risk_cfg_halt_on, max_drawdown_stop_pct=float("inf"))
    exec_cfg = em.ExecutionConfig()

    out = {"variants": {}, "addons": {}, "utilization": {}, "benchmark": {},
           "windows_months": 3}

    for name, params in VARIANTS.items():
        signals = generate_signals_for_variant(universe_bars, params)
        halt_on = run_variant_pooled(universe_bars, signals, risk_cfg_halt_on, exec_cfg)
        halt_off = run_variant_pooled(universe_bars, signals, risk_cfg_halt_off, exec_cfg)
        out["variants"][name] = {"signals_found": len(signals),
                                  "halt_enabled_pooled": halt_on,
                                  "halt_disabled_diagnostic_pooled": halt_off}
        print(name, "signals:", len(signals), "halt-on trades:", halt_on["trade_count"],
              "halt-off trades:", halt_off["trade_count"])

    # B5: 押し目/VWAP近似エントリー(52週高値ベース)
    for name, style in [("B5a_押し目MA20", "pullback_ma"), ("B5b_押し目VWAP近似(非正式)", "pullback_vwap_proxy")]:
        signals = generate_signals_for_variant(universe_bars, VARIANTS["B3_52週高値ブレイク(既定)"],
                                                entry_style=style)
        halt_on = run_variant_pooled(universe_bars, signals, risk_cfg_halt_on, exec_cfg)
        out["variants"][name] = {"signals_found": len(signals), "halt_enabled_pooled": halt_on}
        print(name, "signals:", len(signals), "trades:", halt_on["trade_count"])

    # 個別追加効果の検証(B3を土台に1軸だけ変更)
    base_signals = generate_signals_for_variant(universe_bars, VARIANTS["B3_52週高値ブレイク(既定)"])
    addon_tests = {
        "ダウ理論フィルタ(上昇トレンドのみ)": lambda s: bt.filter_signals_by_dow_trend(s, universe_bars),
        "地合いフィルタ_日経平均200日線": lambda s: bt.filter_signals_by_regime(s, regime_nikkei),
        "地合いフィルタ_東証グロース250(2516ETFで近似)": lambda s: bt.filter_signals_by_regime(s, regime_growth250),
    }
    for name, filter_fn in addon_tests.items():
        filtered = filter_fn(base_signals)
        pooled = run_variant_pooled(universe_bars, filtered, risk_cfg_halt_on, exec_cfg)
        out["addons"][name] = {"signals_after_filter": len(filtered), "pooled": pooled}
        print(name, "signals:", len(filtered), "trades:", pooled["trade_count"])

    support_signals = generate_signals_for_variant(
        universe_bars, dict(VARIANTS["B3_52週高値ブレイク(既定)"], require_near_support=True))
    out["addons"]["支持線フィルタ(ATR3倍以内)"] = {
        "signals_after_filter": len(support_signals),
        "pooled": run_variant_pooled(universe_bars, support_signals, risk_cfg_halt_on, exec_cfg),
    }
    out["addons"]["浮動株回転率フィルタ"] = {"status": "データ未接続のため検証不可(DATA_AUDIT.md)"}

    # Ver.8.7追加: 相対強度フィルタ(指示書5章)。ベンチマークに対する相対強度が
    # min_relative_strength以上のブレイクのみに絞る。日経平均・東証グロース250
    # (2516ETF近似)の2種類で比較する。
    nikkei_by_date = {b["date"]: float(b["close"]) for b in nikkei_bars} if nikkei_bars else {}
    growth250_by_date = {b["date"]: float(b["close"]) for b in growth250_bars} if growth250_bars else {}
    rs_variants = {
        "相対強度フィルタ_日経平均比(RS>=1.0)": nikkei_by_date,
        "相対強度フィルタ_東証グロース250比(RS>=1.0)": growth250_by_date,
    }
    for name, bench in rs_variants.items():
        if not bench:
            out["addons"][name] = {"status": "ベンチマークデータ未接続のため検証不可"}
            continue
        rs_signals = generate_signals_for_variant(
            universe_bars, dict(VARIANTS["B3_52週高値ブレイク(既定)"],
                                 min_relative_strength=1.0, benchmark_bars_by_date=bench))
        out["addons"][name] = {
            "signals_after_filter": len(rs_signals),
            "pooled": run_variant_pooled(universe_bars, rs_signals, risk_cfg_halt_on, exec_cfg),
        }
        print(name, "signals:", len(rs_signals))

    out["utilization"]["B3_52週高値ブレイク(既定)"] = utilization_stats(
        universe_bars, base_signals, risk_cfg_halt_on, exec_cfg)
    out["benchmark"] = dual_benchmark(universe_bars, out["utilization"]["B3_52週高値ブレイク(既定)"],
                                       start_date, end_date)

    (ROOT / "strategy_b_comparison_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("saved strategy_b_comparison_results.json")
