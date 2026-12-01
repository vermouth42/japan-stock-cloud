"""戦略B: 高値更新ブレイクアウト(指示書4章)。

実データ(日足OHLCV)のみで再現可能な定量条件として実装した、3戦略の中で唯一
「模擬データではなく実データで」バックテストできる戦略(DATA_AUDIT.md参照)。

簡略化した点(STRATEGY_SPEC.mdに詳細を記録):
  - カップウィズハンドルは形状認識ではなく、直近60営業日(約3か月)の値幅の狭さ
    (consolidation_range)で近似した。
  - ダウ理論はtechnicals.dow_trendのスイング高安判定で近似した。
  - エリオット波動は再現可能な定量条件に落とし込めないため実装していない。
"""
from __future__ import annotations

from dataclasses import dataclass

import technicals as tech


@dataclass
class BreakoutSignal:
    date: str
    code: str
    entry_price: float
    stop_price: float
    reasons: list[str]
    relative_volume: float
    consolidation_range_pct: float | None


def detect_breakout_signals(
    bars: list[dict],
    *,
    relative_volume_min: float = 2.0,
    ma_periods: tuple[int, int, int] = (20, 100, 200),
    consolidation_lookback: int = 60,
    consolidation_max_range_pct: float = 35.0,
    breakout_lookback: int = 252,
    wick_ratio_threshold: float = 0.4,
    atr_stop_multiple: float = 1.5,
) -> list[BreakoutSignal]:
    """1銘柄分のbars(古い→新しい)から、ブレイクアウト・シグナルの日を全て検出する。"""
    if len(bars) < max(breakout_lookback, max(ma_periods)) + 1:
        return []

    close_series = tech.closes(bars)
    ma_short = tech.sma(close_series, ma_periods[0])
    ma_mid = tech.sma(close_series, ma_periods[1])
    ma_long = tech.sma(close_series, ma_periods[2])
    rel_vol = tech.relative_volume(bars, lookback=25)
    atr_series = tech.atr(bars, period=14)
    breakout_flags = tech.is_52w_high_breakout(bars, tolerance_pct=0.1)

    signals: list[BreakoutSignal] = []
    for i in range(len(bars)):
        if not breakout_flags[i]:
            continue
        if ma_short[i] is None or ma_mid[i] is None or ma_long[i] is None:
            continue  # MA200が揃うまでは判定不能(データ不足を欠損として扱う)
        if not (ma_short[i] > ma_mid[i] > ma_long[i]):
            continue  # トレンド未整列
        if rel_vol[i] is None or rel_vol[i] < relative_volume_min:
            continue  # 出来高不足を除外
        if tech.has_upper_wick_rejection(bars[i], wick_ratio_threshold):
            continue  # 上ヒゲ(だまし警戒)を除外

        consolidation = tech.consolidation_range(bars[max(0, i - consolidation_lookback):i],
                                                   min(consolidation_lookback, i))
        if consolidation is not None and consolidation["range_pct"] > consolidation_max_range_pct:
            continue  # 保ち合いになっていない(値幅が広すぎる)

        atr_value = atr_series[i]
        if atr_value is None or atr_value <= 0:
            continue

        entry_price = float(bars[i]["close"])
        stop_price = entry_price - atr_value * atr_stop_multiple
        if stop_price >= entry_price:
            continue

        signals.append(BreakoutSignal(
            date=bars[i]["date"],
            code=bars[i]["code"],
            entry_price=entry_price,
            stop_price=stop_price,
            reasons=["52week_high_breakout", "ma_trend_aligned", "relative_volume_ok",
                     "no_upper_wick_rejection"],
            relative_volume=rel_vol[i],
            consolidation_range_pct=consolidation["range_pct"] if consolidation else None,
        ))
    return signals
