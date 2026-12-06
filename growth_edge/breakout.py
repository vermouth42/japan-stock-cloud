"""戦略B: 高値更新ブレイクアウト(指示書4章、Ver.8.1でパラメータ感応度分析用に拡張)。

実データ(日足OHLCV)のみで再現可能な定量条件として実装した、3戦略の中で唯一
「模擬データではなく実データで」バックテストできる戦略(DATA_AUDIT.md参照)。

簡略化した点(STRATEGY_SPEC.mdに詳細を記録):
  - カップウィズハンドルは形状認識ではなく、直近60営業日(約3か月)の値幅の狭さ
    (consolidation_range)で近似した。
  - ダウ理論はtechnicals.dow_trendのスイング高安判定で近似した。
  - エリオット波動は再現可能な定量条件に落とし込めないため実装していない。

Ver.8.1で追加: 高値更新の判定期間(breakout_lookback)、ストップ方式(stop_mode:
ATR / 固定%)、ブレイク直後エントリーと押し目エントリー(detect_pullback_entries)を
パラメータ化した。トレーリングストップはbacktest.py側のstop_mode="trailing"で対応する。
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
    atr_at_entry: float | None = None


def _compute_stop(entry_price: float, atr_value: float | None, *, stop_mode: str,
                   atr_stop_multiple: float, fixed_stop_pct: float) -> float | None:
    if stop_mode == "fixed_pct":
        return entry_price * (1 - fixed_stop_pct / 100)
    if stop_mode == "atr_floor_fixed":
        # Ver.8.2改訂版: ATRストップが浅すぎる(すぐ損切りになりやすい)ケースを避けるため、
        # ATR基準と固定%基準のうち「より遠い(損切りに強い)」方を採用する。
        # 感応度分析(学習期間)で固定8%がATR1.5倍より一貫して良い結果だったことに基づく
        # 事前に決めた改訂(ホールドアウトを見てからの後付けではない。DECISION_LOG.md参照)。
        fixed_stop = entry_price * (1 - fixed_stop_pct / 100)
        if atr_value is None or atr_value <= 0:
            return fixed_stop
        atr_stop = entry_price - atr_value * atr_stop_multiple
        return min(atr_stop, fixed_stop)
    # atr / trailing(trailingの初期ストップもATR基準で置く。更新はbacktest.py側)
    if atr_value is None or atr_value <= 0:
        return None
    return entry_price - atr_value * atr_stop_multiple


def detect_breakout_signals(
    bars: list[dict],
    *,
    relative_volume_min: float = 2.0,
    ma_periods: tuple[int, int, int] | None = (20, 100, 200),
    consolidation_lookback: int = 60,
    consolidation_max_range_pct: float = 35.0,
    breakout_lookback: int = 252,
    wick_ratio_threshold: float = 0.4,
    stop_mode: str = "atr",  # "atr" | "fixed_pct" | "trailing"(初期ストップはatrと同じ)
    atr_stop_multiple: float = 1.5,
    fixed_stop_pct: float = 8.0,
    require_vcp: bool = False,
    vcp_lookback: int = 60,
    vcp_segments: int = 4,
    require_vcp_volume: bool = False,
    require_near_support: bool = False,
    support_atr_multiple: float = 3.0,
    breakout_mode: str = "rolling",  # "rolling"(breakout_lookback日高値) | "year_to_date"(年初来高値)
    require_cup_with_handle: bool = False,
    benchmark_bars_by_date: dict[str, float] | None = None,
    min_relative_strength: float | None = None,
    relative_strength_lookback: int = 63,
) -> list[BreakoutSignal]:
    """1銘柄分のbars(古い→新しい)から、ブレイクアウト・シグナルの日を全て検出する。
    ma_periods=Noneでトレンド整列フィルタを無効化できる(感応度分析用)。

    require_vcp=Trueで戦略B4(VCP近似)として、全区間が段階的に値幅収縮している
    ブレイクのみに絞り込む(technicals.analyze_vcp.is_monotonically_contracting、
    Ver.8.4で最初と最後だけでなく全区間を確認するよう修正、VCP_VALIDATION_REPORT.md)。
    require_vcp_volume=Trueを併用すると、値幅だけでなく出来高も段階的に収縮している
    ことを追加で要求する(VCP+出来高収縮の個別検証用)。

    Ver.8.7で追加(指示書5章の比較対象を拡張):
    - breakout_mode="year_to_date": 固定ウィンドウ(breakout_lookback日)ではなく、
      暦年でリセットされる年初来高値(technicals.is_year_to_date_high_breakout)を
      ブレイク判定に使う。
    - require_cup_with_handle=True: technicals.detect_cup_with_handle()が
      is_valid=Trueと判定した場合のみ通す(カップウィズハンドルの定量近似、
      breakout.pyの冒頭docstringに記載した旧来のconsolidation_range近似に代わる
      より直接的な近似。画像的なパターン認識ではなく明示した閾値による判定である
      ことは変わらない)。
    - min_relative_strength: 指定すると、benchmark_bars_by_date(日付→ベンチマーク
      終値)に対する相対強度(technicals.relative_strength_vs_benchmark)が
      この値以上の場合のみ通す。benchmark_bars_by_date未指定時はこのフィルタは
      無効(捏造データで代替しない)。
    """
    min_required = breakout_lookback if ma_periods is None else max(breakout_lookback, max(ma_periods))
    if len(bars) < min_required + 1:
        return []

    close_series = tech.closes(bars)
    ma_short = ma_mid = ma_long = None
    if ma_periods is not None:
        ma_short = tech.sma(close_series, ma_periods[0])
        ma_mid = tech.sma(close_series, ma_periods[1])
        ma_long = tech.sma(close_series, ma_periods[2])
    rel_vol = tech.relative_volume(bars, lookback=25)
    atr_series = tech.atr(bars, period=14)
    if breakout_mode == "year_to_date":
        breakout_flags = tech.is_year_to_date_high_breakout(bars, tolerance_pct=0.1)
    else:
        breakout_flags = tech.is_new_high_breakout(bars, lookback=breakout_lookback, tolerance_pct=0.1)
    rs_series = (
        tech.relative_strength_vs_benchmark(bars, benchmark_bars_by_date, lookback=relative_strength_lookback)
        if min_relative_strength is not None and benchmark_bars_by_date else None
    )

    signals: list[BreakoutSignal] = []
    for i in range(len(bars)):
        if not breakout_flags[i]:
            continue
        if ma_periods is not None:
            if ma_short[i] is None or ma_mid[i] is None or ma_long[i] is None:
                continue  # MAが揃うまでは判定不能(データ不足を欠損として扱う)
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

        vcp_analysis = None
        if require_vcp or require_vcp_volume:
            vcp_analysis = tech.analyze_vcp(bars[:i + 1], lookback=vcp_lookback, segments=vcp_segments)
            if vcp_analysis is None or not vcp_analysis.is_monotonically_contracting:
                continue  # 全区間が段階的に値幅収縮していない(VCPパターンではない)
            if require_vcp_volume and not vcp_analysis.is_volume_contracting:
                continue  # 出来高が段階的に収縮していない

        if require_cup_with_handle:
            cup_analysis = tech.detect_cup_with_handle(bars[:i + 1])
            if cup_analysis is None or not cup_analysis.is_valid:
                continue  # カップウィズハンドルの定量条件を満たさない

        if rs_series is not None:
            if rs_series[i] is None or rs_series[i] < min_relative_strength:
                continue  # その日のベンチマーク比較ができない、または基準未満

        entry_price = float(bars[i]["close"])
        atr_value = atr_series[i]

        if require_near_support:
            # 支持線(直近のスイング安値)からATR*support_atr_multiple以内にあることを
            # 要求する。遠すぎる(すでに大きく伸びた)ブレイクを除外する(指示書7章
            # 「支持線」の追加効果検証)。
            recent_points = tech.swing_points(bars[max(0, i - 120):i + 1], window=3)
            swing_lows = [p.price for p in recent_points if p.kind == "low"]
            if not swing_lows or atr_value is None or atr_value <= 0:
                continue
            nearest_support = max(low for low in swing_lows if low <= entry_price) \
                if any(low <= entry_price for low in swing_lows) else min(swing_lows)
            if (entry_price - nearest_support) > atr_value * support_atr_multiple:
                continue
        stop_price = _compute_stop(entry_price, atr_value, stop_mode=stop_mode,
                                    atr_stop_multiple=atr_stop_multiple, fixed_stop_pct=fixed_stop_pct)
        if stop_price is None or stop_price >= entry_price:
            continue

        signals.append(BreakoutSignal(
            date=bars[i]["date"],
            code=bars[i]["code"],
            entry_price=entry_price,
            stop_price=stop_price,
            reasons=["new_high_breakout", "ma_trend_aligned" if ma_periods else "no_trend_filter",
                     "relative_volume_ok", "no_upper_wick_rejection"]
            + (["vcp_contraction_ok"] if require_vcp else []),
            relative_volume=rel_vol[i],
            consolidation_range_pct=consolidation["range_pct"] if consolidation else None,
            atr_at_entry=atr_value,
        ))
    return signals


def detect_pullback_entries(
    bars: list[dict],
    breakout_signals: list[BreakoutSignal],
    *,
    pullback_window_sessions: int = 5,
    pullback_target: str = "ma",  # "ma" | "vwap_proxy"(戦略B5、正式検証済みではない)
    pullback_to_ma_period: int = 20,
    pullback_tolerance_pct: float = 2.0,
    stop_mode: str = "atr",
    atr_stop_multiple: float = 1.5,
    fixed_stop_pct: float = 8.0,
) -> list[BreakoutSignal]:
    """ブレイクアウト直後ではなく、ブレイク後pullback_window_sessions日以内に
    支持線(移動平均またはVWAP日次近似)へ押し目を作り、その日が強い反発
    (終値>始値)であった場合にエントリーする変種(指示書7章「ブレイク直後と
    押し目エントリーの比較」、戦略B5)。

    pullback_target="vwap_proxy"は実分足VWAPではなく(高値+安値+終値)/3の日次近似
    (technicals.daily_vwap_proxy)を使う。指示書が明示する通り、実分足が無いため
    これは正式検証済みのVWAP戦略とはしない(探索的検証のみ、STRATEGY_SPEC.md)。
    """
    by_date_index = {b["date"]: i for i, b in enumerate(bars)}
    close_series = tech.closes(bars)
    ma = tech.sma(close_series, pullback_to_ma_period) if pullback_target == "ma" else None
    atr_series = tech.atr(bars, period=14)

    out: list[BreakoutSignal] = []
    for sig in breakout_signals:
        start = by_date_index.get(sig.date)
        if start is None:
            continue
        for j in range(start + 1, min(start + 1 + pullback_window_sessions, len(bars))):
            bar = bars[j]
            close_price = float(bar["close"])
            if pullback_target == "vwap_proxy":
                support_level = tech.daily_vwap_proxy(bar)
            else:
                support_level = ma[j] if ma is not None else None
            if support_level is None or support_level <= 0:
                continue
            near_support = abs(close_price - support_level) / support_level * 100 <= pullback_tolerance_pct
            strong_bar = float(bar["close"]) > float(bar["open"])
            if near_support and strong_bar:
                atr_value = atr_series[j]
                stop_price = _compute_stop(close_price, atr_value, stop_mode=stop_mode,
                                            atr_stop_multiple=atr_stop_multiple,
                                            fixed_stop_pct=fixed_stop_pct)
                if stop_price is None or stop_price >= close_price:
                    continue
                reason = "pullback_to_vwap_proxy_after_breakout" if pullback_target == "vwap_proxy" \
                    else "pullback_to_ma_after_breakout"
                out.append(BreakoutSignal(
                    date=bar["date"], code=bar["code"], entry_price=close_price,
                    stop_price=stop_price,
                    reasons=[reason],
                    relative_volume=0.0, consolidation_range_pct=None, atr_at_entry=atr_value,
                ))
                break  # 最初の押し目反発だけを採用(1ブレイクにつき最大1エントリー)
    return out
