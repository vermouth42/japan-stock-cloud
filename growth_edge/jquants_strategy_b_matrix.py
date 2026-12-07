"""戦略B: J-Quants実データでの本格比較(Ver.8.8、指示書3章)。

jquants_backtest_build.pyが構築する点時点のグロース市場×時価総額50-300億円
ユニバース(実データ、先読み・生存者バイアス排除済み)の上で、以下を比較する:

- B1(20日高値)・B2(60日高値)・B3(52週高値)・B4(VCP)・B4c(VCP+20日高値)・
  B6(120日高値)・B7(年初来高値)・B8(カップウィズハンドル)の8変種。
- B3を土台とした追加効果の比較: 相対強度・出来高(閾値強化)・移動平均線整列・
  ATR(ボラティリティ)フィルタ。

相対強度のベンチマークは、J-Quantsの実データに含まれる東証グロース250ETF
(コード"2516"、J-Quants表記では"25160")の終値系列を使う。東証グロース250
指数そのもののティッカーはJ-Quants/Yahoo Financeのいずれでも確認できなかった
ため(DATA_SOURCE_MATRIX.md Ver.8.3)、追跡ETFを代理指標として使うことの妥当性
(わずかな追従誤差を含む近似であること)を明記する。

普通株式以外の銘柄(優先株式等、security_codes.is_common_stock_suffixがFalseに
なるもの)は候補から除外する(指示書「普通株式以外の種類株式等を誤って統合
しないこと」)。

**既存の探索的結果(Ver.8.5〜8.7のB4c・相対強度の良好な数値)を理由に、本ラウンドで
これらを採用することはしない**(指示書の明示的な禁止)。
"""
from __future__ import annotations

import json
from pathlib import Path

import breakout as bo
import backtest as bt
import execution_model as em
import jquants_backtest_build as jb
import risk_manager as rm
import security_codes as sc
import technicals as tech
import yaml

ROOT = Path(__file__).resolve().parent
MARKET_CAP_MIN_JPY = jb.MARKET_CAP_MIN_JPY
MARKET_CAP_MAX_JPY = jb.MARKET_CAP_MAX_JPY

VARIANTS = {
    "B1_20日高値ブレイク": dict(breakout_lookback=20),
    "B2_60日高値ブレイク": dict(breakout_lookback=60),
    "B3_52週高値ブレイク(基準)": dict(breakout_lookback=252),
    "B4_VCP(52週)": dict(breakout_lookback=252, require_vcp=True),
    "B4c_VCP+20日高値": dict(breakout_lookback=20, require_vcp=True),
    "B6_120日高値ブレイク": dict(breakout_lookback=120),
    "B7_年初来高値ブレイク": dict(breakout_mode="year_to_date"),
    "B8_カップウィズハンドル(52週)": dict(breakout_lookback=252, require_cup_with_handle=True),
}


def filter_common_stock_only(bars_by_code: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """優先株式等(普通株式以外)を候補から除外する。"""
    return {code: bars for code, bars in bars_by_code.items() if sc.is_common_stock_suffix(code[4:5] or "0")}


def eligible_signals_for(signals: list, membership, candidate_bars: dict[str, list[dict]]) -> list:
    out = []
    for sig in signals:
        if not jb.is_growth_as_of(sig.date, membership, sig.code):
            continue
        cap = jb.market_cap_jpy_at_open(candidate_bars[sig.code], sig.date)
        if cap is None or not (MARKET_CAP_MIN_JPY <= cap <= MARKET_CAP_MAX_JPY):
            continue
        out.append(sig)
    return out


def run_variant(name: str, params: dict, candidate_bars: dict, membership, risk_cfg, exec_cfg,
                 *, quiet: bool = False, backtest_kwargs: dict | None = None) -> dict:
    """backtest_kwargsはVer.9.0追加監査指示書4章「単独修正による影響測定」用に、
    bt.run_backtest()にそのまま転送する追加引数(legacy_*フラグ・audit_log等)。
    既定None(既存呼び出し元の挙動は不変)。"""
    signals = []
    for code, bars in candidate_bars.items():
        signals.extend(bo.detect_breakout_signals(bars, **params))
    eligible = eligible_signals_for(signals, membership, candidate_bars)
    result = bt.run_backtest(eligible, candidate_bars, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                              **(backtest_kwargs or {}))
    metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                  initial_capital_jpy=risk_cfg.initial_capital_jpy)
    if not quiet:
        print(name, "raw_signals:", len(signals), "eligible:", len(eligible),
              "trades:", metrics["trade_count"], "PF:", metrics["profit_factor"], flush=True)
    min_equity = (min(p.get("mark_to_market_equity_jpy", p["equity_jpy"]) for p in result.equity_curve)
                  if result.equity_curve else risk_cfg.initial_capital_jpy)
    peak_equity = (max(p["peak_equity_jpy"] for p in result.equity_curve)
                   if result.equity_curve else risk_cfg.initial_capital_jpy)
    final_equity = (result.equity_curve[-1].get("mark_to_market_equity_jpy", result.equity_curve[-1]["equity_jpy"])
                    if result.equity_curve else risk_cfg.initial_capital_jpy)
    damage = max(0.0, risk_cfg.initial_capital_jpy - min_equity)
    # Ver.9.0追加監査指示書1章「DD停止解除条件の再設計」のDD_POLICY_COMPARISON_REPORT.md用。
    principal_damage = {
        "min_equity_jpy": min_equity, "peak_equity_jpy": peak_equity,
        "principal_damage_jpy": damage, "principal_damage_pct": damage / risk_cfg.initial_capital_jpy * 100,
        "ended_below_principal": final_equity < risk_cfg.initial_capital_jpy,
    }
    return {"raw_signals": len(signals), "eligible_signals": len(eligible), "metrics": metrics,
            "halts": result.halts, "unsettled_trade_count": len(result.unsettled_trades),
            "dd_halt_trigger_count": result.dd_halt_trigger_count,
            "dd_halt_resume_count": result.dd_halt_resume_count,
            "dd_halt_days": result.dd_halt_days, "principal_damage": principal_damage}


def main() -> dict:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    master_dates, daily_dates = jb.load_progress_dates()
    print(f"master snapshots: {len(master_dates)}, daily dates: {len(daily_dates)}", flush=True)

    # Ver.9.0追加監査指示書「valuationへのMktCap移行」対応。bars/dailyのMktCap
    # (2026-12-28提供終了予定)の代わりにvaluationエンドポイント由来の値を使う
    # (該当日が無い銘柄はbars/dailyのMktCapにフォールバック、DECISION_LOG.md参照)。
    market_cap_from_valuation = jb.build_market_cap_by_code_from_valuation(daily_dates)
    bars_by_code = jb.build_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    bars_by_code = filter_common_stock_only(bars_by_code)
    print(f"candidate codes (common stock only): {len(bars_by_code)}", flush=True)

    membership = jb.build_growth_membership_by_snapshot(master_dates)
    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    out = {"variants": {}, "addons": {}, "codes_with_bars": len(bars_by_code)}

    for name, params in VARIANTS.items():
        out["variants"][name] = run_variant(name, params, bars_by_code, membership, risk_cfg, exec_cfg)

    # --- B3を土台にした追加効果の比較 ---
    base_params = VARIANTS["B3_52週高値ブレイク(基準)"]

    # 相対強度(東証グロース250ETF "25160" 比)
    benchmark_bars = bars_by_code.get("25160")
    if benchmark_bars:
        benchmark_by_date = {b["date"]: b["close"] for b in benchmark_bars}
        out["addons"]["B3+相対強度フィルタ(東証グロース250ETF比、RS>=1.0)"] = run_variant(
            "B3+RS", dict(base_params, min_relative_strength=1.0, benchmark_bars_by_date=benchmark_by_date),
            bars_by_code, membership, risk_cfg, exec_cfg)
    else:
        out["addons"]["B3+相対強度フィルタ"] = {"status": "ベンチマーク(25160)がJ-Quantsデータに見つからず検証不可"}

    # 出来高フィルタ強化(既定2.0倍 -> 3.0倍)
    out["addons"]["B3+出来高フィルタ強化(相対出来高3.0倍以上)"] = run_variant(
        "B3+Vol3.0", dict(base_params, relative_volume_min=3.0),
        bars_by_code, membership, risk_cfg, exec_cfg)

    # 移動平均線整列フィルタの有無
    out["addons"]["B3 移動平均線整列フィルタ無し(MA20/100/200を外す)"] = run_variant(
        "B3 no-MA", dict(base_params, ma_periods=None),
        bars_by_code, membership, risk_cfg, exec_cfg)

    # ATR(ボラティリティ)フィルタ: エントリー時のATR/価格比が極端(低すぎる・
    # 高すぎる)銘柄を除外する簡易フィルタ(指示書「ATRフィルター」、閾値は本ラウンドで
    # 一般的に使われる範囲を事前に1つ選び、結果を見てから調整していない)。
    signals = []
    for code, bars in bars_by_code.items():
        signals.extend(bo.detect_breakout_signals(bars, **base_params))
    atr_filtered = []
    for sig in signals:
        if sig.atr_at_entry is None or sig.entry_price <= 0:
            continue
        atr_pct = sig.atr_at_entry / sig.entry_price * 100
        if 2.0 <= atr_pct <= 15.0:
            atr_filtered.append(sig)
    eligible_atr = eligible_signals_for(atr_filtered, membership, bars_by_code)
    result_atr = bt.run_backtest(eligible_atr, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg)
    metrics_atr = bt.compute_metrics(result_atr.trades, result_atr.equity_curve,
                                      initial_capital_jpy=risk_cfg.initial_capital_jpy)
    print("B3+ATR(2-15%) trades:", metrics_atr["trade_count"], "PF:", metrics_atr["profit_factor"], flush=True)
    out["addons"]["B3+ATRフィルタ(エントリー時ATR/価格2-15%)"] = {
        "raw_signals": len(signals), "atr_filtered": len(atr_filtered),
        "eligible_signals": len(eligible_atr), "metrics": metrics_atr,
    }

    (ROOT / "jquants_strategy_b_matrix_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


if __name__ == "__main__":
    main()
