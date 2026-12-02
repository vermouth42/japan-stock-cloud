"""VCP(戦略B4)の重点検証(Ver.8.4、指示書4章)。

Ver.8.3のB4(PF3.43)は8取引のみのため正式採用しなかった。本スクリプトは
(a) 値幅収縮の判定を「最初と最後だけ」から「全区間」に修正したVCP実装
(technicals.analyze_vcp)で測り直し、(b) VCPに出来高収縮・支持線・ダウ理論・
押し目反発を個別に組み合わせた場合の効果を、B1(20日)・B3(52週、基準)・
B2(60日、優先度は下げるが削除しない)と並べて比較する。

**過剰適合の防止**: VCPのパラメータ(lookback=60日、segments=4、許容誤差10%)は
一般的なVCP理論(Minervini等)の説明でよく使われる値をそのまま使い、Ver.8.3の
8取引の成績に合わせて調整することはしていない(指示書「既存8取引の成績に合わせた
パラメータ調整は禁止」に従う)。

**検証方法の区別**: 本スクリプトの結果はwalk_forward.pyによる学習/検証ロールの
プールであり、探索的診断である。正式な連続運用バックテスト(report.py)とは
区別する(BACKTEST_REPORT.md 0章)。
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

import backtest as bt
import breakout as bo
import execution_model as em
import risk_manager as rm
import walk_forward as wf

ROOT = Path(__file__).resolve().parent

VCP_PARAMS = dict(vcp_lookback=60, vcp_segments=4)  # VCP理論の一般的な既定値、データに合わせていない

VARIANTS = {
    "B1_20日高値ブレイク(基準)": dict(breakout_lookback=20),
    "B2_60日高値ブレイク(優先度低・参考)": dict(breakout_lookback=60),
    "B3_52週高値ブレイク(基準)": dict(breakout_lookback=252),
    "B4a_VCPのみ(52週)": dict(breakout_lookback=252, require_vcp=True, **VCP_PARAMS),
    "B4b_VCP+出来高収縮(52週)": dict(breakout_lookback=252, require_vcp=True,
                                    require_vcp_volume=True, **VCP_PARAMS),
    "B4c_VCP(20日高値)": dict(breakout_lookback=20, require_vcp=True, **VCP_PARAMS),
    "B4d_VCP+支持線(52週)": dict(breakout_lookback=252, require_vcp=True,
                               require_near_support=True, **VCP_PARAMS),
}


def generate_signals(bars_by_code, params, entry_style="breakout"):
    signals = []
    for code, bars in bars_by_code.items():
        base = bo.detect_breakout_signals(bars, **params)
        if entry_style == "pullback":
            signals.extend(bo.detect_pullback_entries(bars, base, pullback_target="ma"))
        else:
            signals.extend(base)
    return signals


def run_variant(bars_by_code, signals, risk_cfg, exec_cfg, *, train_months=12, test_months=3):
    rolls = wf.run_train_test_walk_forward(signals, bars_by_code, risk_cfg=risk_cfg, exec_cfg=exec_cfg,
                                            train_months=train_months, test_months=test_months)
    pooled = wf.pool_train_test_metrics(rolls, initial_capital_jpy=risk_cfg.initial_capital_jpy)
    return pooled, rolls


if __name__ == "__main__":
    import report as rpt
    import backtest as btmod  # noqa: F401  (filter_signals_by_dow_trend用)

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    bars_by_code = rpt.load_bars(rpt.CACHE_DIR / "growth_daily.csv")

    manifest = json.loads((ROOT / "universes" / "2026-12-01_universe-20261201-01.json")
                          .read_text(encoding="utf-8"))
    universe_codes = manifest["codes"]
    universe_bars = {c: bars_by_code[c] for c in universe_codes if c in bars_by_code}

    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()

    out = {"methodology": "探索的診断(学習/検証ロールをプール)。正式な連続運用バックテストとは区別する。",
           "variants": {}}

    for name, params in VARIANTS.items():
        signals = generate_signals(universe_bars, params)
        pooled, rolls = run_variant(universe_bars, signals, risk_cfg, exec_cfg)
        out["variants"][name] = {"signals_found": len(signals), "rolls": len(rolls), "pooled": pooled}
        print(name, "signals:", len(signals), "rolls:", len(rolls), "trades:", pooled["trade_count"])

    # VCP + ダウ理論フィルタ(52週高値ベース)
    vcp_base_signals = generate_signals(universe_bars, dict(breakout_lookback=252, require_vcp=True, **VCP_PARAMS))
    dow_filtered = btmod.filter_signals_by_dow_trend(vcp_base_signals, universe_bars)
    pooled, rolls = run_variant(universe_bars, dow_filtered, risk_cfg, exec_cfg)
    out["variants"]["B4e_VCP+ダウ理論(52週)"] = {"signals_found": len(dow_filtered), "rolls": len(rolls),
                                                "pooled": pooled}
    print("B4e_VCP+ダウ理論", "signals:", len(dow_filtered), "trades:", pooled["trade_count"])

    # VCP + 押し目反発
    vcp_pullback = []
    for code, bars in universe_bars.items():
        base = bo.detect_breakout_signals(bars, breakout_lookback=252, require_vcp=True, **VCP_PARAMS)
        vcp_pullback.extend(bo.detect_pullback_entries(bars, base, pullback_target="ma"))
    pooled, rolls = run_variant(universe_bars, vcp_pullback, risk_cfg, exec_cfg)
    out["variants"]["B4f_VCP+押し目反発(52週)"] = {"signals_found": len(vcp_pullback), "rolls": len(rolls),
                                                 "pooled": pooled}
    print("B4f_VCP+押し目反発", "signals:", len(vcp_pullback), "trades:", pooled["trade_count"])

    out["variants"]["B4g_VCP+浮動株回転率"] = {"status": "データ未接続のため検証不可(DATA_AUDIT.md)"}

    (ROOT / "vcp_validation_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("saved vcp_validation_results.json")
