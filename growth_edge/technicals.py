"""テクニカル指標の計算。入力は日足OHLCVの時系列(古い→新しい順のlist[dict])。

指示書4章の「ダウ理論、エリオット波動について再現可能な定量条件を検討する」について:
ダウ理論は高値・安値の更新列(swing high/low)による再現可能なトレンド構造判定として
実装した(dow_trend)。エリオット波動は、客観的で再現可能な定量条件に定式化できる
一般的な合意が無く、誤った精度の印象を与えるため今回は実装を見送った
(DECISION_LOG.md参照)。
"""
from __future__ import annotations

from dataclasses import dataclass


def closes(bars: list[dict]) -> list[float]:
    return [float(b["close"]) for b in bars]


def sma(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = []
    window_sum = 0.0
    for i, v in enumerate(values):
        window_sum += v
        if i >= period:
            window_sum -= values[i - period]
        out.append(window_sum / period if i >= period - 1 else None)
    return out


def true_range(bars: list[dict]) -> list[float]:
    out = []
    prev_close = None
    for b in bars:
        h, l, c = float(b["high"]), float(b["low"]), float(b["close"])
        tr = h - l
        if prev_close is not None:
            tr = max(tr, abs(h - prev_close), abs(l - prev_close))
        out.append(tr)
        prev_close = c
    return out


def atr(bars: list[dict], period: int = 14) -> list[float | None]:
    tr = true_range(bars)
    out: list[float | None] = [None] * len(tr)
    if len(tr) < period:
        return out
    running = sum(tr[:period]) / period
    out[period - 1] = running
    for i in range(period, len(tr)):
        running = (running * (period - 1) + tr[i]) / period
        out[i] = running
    return out


def rsi(values: list[float], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    avg_gain, avg_loss = gains / period, losses / period
    out[period] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        gain, loss = max(change, 0.0), max(-change, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def relative_volume(bars: list[dict], lookback: int = 25) -> list[float | None]:
    """当日出来高 ÷ 直近lookback営業日平均出来高(当日を含まない)。"""
    volumes = [float(b["volume"]) for b in bars]
    out: list[float | None] = []
    for i in range(len(volumes)):
        if i < lookback:
            out.append(None)
            continue
        window = volumes[i - lookback:i]
        avg = sum(window) / lookback
        out.append(volumes[i] / avg if avg > 0 else None)
    return out


def rolling_high(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(values)):
        if i < period - 1:
            out.append(None)
            continue
        out.append(max(values[i - period + 1:i + 1]))
    return out


def all_time_high(values: list[float]) -> list[float]:
    out = []
    running_max = float("-inf")
    for v in values:
        running_max = max(running_max, v)
        out.append(running_max)
    return out


def is_new_high_breakout(bars: list[dict], lookback: int = 252, tolerance_pct: float = 0.1) -> list[bool]:
    """直近lookback営業日高値(当日を除く)にtolerance_pct%以内で当日終値が達したか。
    lookback=252は52週高値、20/60/120等に変えれば指示書7章の「20・60・120・252日高値更新」
    比較に使える。
    """
    highs = [float(b["high"]) for b in bars]
    out = []
    for i in range(len(bars)):
        if i < lookback:
            out.append(False)
            continue
        prior_high = max(highs[i - lookback:i])
        close = float(bars[i]["close"])
        out.append(close >= prior_high * (1 - tolerance_pct / 100))
    return out


def is_52w_high_breakout(bars: list[dict], tolerance_pct: float = 0.1) -> list[bool]:
    return is_new_high_breakout(bars, lookback=252, tolerance_pct=tolerance_pct)


@dataclass
class SwingPoint:
    index: int
    price: float
    kind: str  # "high" or "low"


def swing_points(bars: list[dict], window: int = 3) -> list[SwingPoint]:
    """前後window日より高い(低い)局所高値・安値をスイングポイントとして抽出する。"""
    highs = [float(b["high"]) for b in bars]
    lows = [float(b["low"]) for b in bars]
    points: list[SwingPoint] = []
    n = len(bars)
    for i in range(window, n - window):
        if highs[i] == max(highs[i - window:i + window + 1]):
            points.append(SwingPoint(i, highs[i], "high"))
        if lows[i] == min(lows[i - window:i + window + 1]):
            points.append(SwingPoint(i, lows[i], "low"))
    points.sort(key=lambda p: p.index)
    return points


def dow_trend(bars: list[dict], window: int = 3, lookback_points: int = 4) -> str:
    """ダウ理論的なトレンド判定: 直近のスイング高値・安値が共に上昇→上昇トレンド、
    共に下降→下降トレンド、それ以外→トレンド無し。再現可能な定量条件として定式化。
    """
    points = swing_points(bars, window=window)
    highs = [p for p in points if p.kind == "high"][-lookback_points:]
    lows = [p for p in points if p.kind == "low"][-lookback_points:]
    if len(highs) < 2 or len(lows) < 2:
        return "unknown"
    higher_highs = all(highs[i].price > highs[i - 1].price for i in range(1, len(highs)))
    higher_lows = all(lows[i].price > lows[i - 1].price for i in range(1, len(lows)))
    lower_highs = all(highs[i].price < highs[i - 1].price for i in range(1, len(highs)))
    lower_lows = all(lows[i].price < lows[i - 1].price for i in range(1, len(lows)))
    if higher_highs and higher_lows:
        return "uptrend"
    if lower_highs and lower_lows:
        return "downtrend"
    return "range"


def volatility_contraction_score(bars: list[dict], lookback: int = 60, segments: int = 3) -> float | None:
    """VCP(Volatility Contraction Pattern)の簡易定量化。最初と最後の区間だけを
    比較する指標(後方互換のため維持)。**Ver.8.4の実装監査で、途中の区間が収縮して
    いるかを確認していない欠陥が見つかった**(例: 区間2が区間1より値幅が広がって
    いても、区間3が区間1より狭ければ「収縮」と判定してしまう)。途中区間も含めて
    判定したい場合はanalyze_vcp()のis_monotonically_contractingを使うこと
    (VCP_VALIDATION_REPORT.md参照)。
    """
    analysis = analyze_vcp(bars, lookback=lookback, segments=segments)
    if analysis is None:
        return None
    return analysis.contraction_ratio


@dataclass
class VcpAnalysis:
    segment_range_pct: list[float]      # 区間ごとの平均値幅%(古い→新しい順)
    segment_volume: list[float]         # 区間ごとの平均出来高
    contraction_ratio: float            # 最終区間÷最初の区間の値幅比(小さいほど収縮)
    is_monotonically_contracting: bool  # 全区間が前の区間以下(許容誤差付き)か
    is_volume_contracting: bool         # 出来高も同様に収縮しているか
    distance_from_n_day_high_pct: float | None  # 直近高値からの現在値の距離%(0=高値そのもの)
    breakout_volume_ratio: float | None  # 直近日の出来高÷直近25日平均出来高


def analyze_vcp(
    bars: list[dict], *, lookback: int = 60, segments: int = 4,
    monotonic_tolerance_pct: float = 10.0, high_lookback: int = 252,
) -> VcpAnalysis | None:
    """VCPの段階的な値幅収縮・出来高収縮・直近高値からの距離・ブレイク時出来高急増を
    定量化する(Ver.8.4、指示書「段階的な値幅収縮、出来高収縮、直近高値、支持線、
    ブレイク時の出来高急増を定量化する」への対応)。

    is_monotonically_contractingは、各区間の値幅%が「直前の区間×(1+許容誤差)」を
    超えないことを**全ての隣接区間について**確認する(最初と最後だけの比較ではない。
    Ver.8.3時点の実装不備の修正、VCP_VALIDATION_REPORT.md参照)。許容誤差は日々の
    ノイズを吸収するための小さな緩み(既定10%)で、厳密な単調減少よりやや緩い。
    """
    if len(bars) < lookback:
        return None
    window = bars[-lookback:]
    segment_len = lookback // segments
    if segment_len < 3:
        return None

    segment_ranges: list[float] = []
    segment_volumes: list[float] = []
    for s in range(segments):
        segment = window[s * segment_len:(s + 1) * segment_len]
        range_pcts = [(float(b["high"]) - float(b["low"])) / float(b["close"]) * 100
                      for b in segment if float(b["close"]) > 0]
        if not range_pcts:
            return None
        segment_ranges.append(sum(range_pcts) / len(range_pcts))
        segment_volumes.append(sum(float(b["volume"]) for b in segment) / len(segment))

    if segment_ranges[0] <= 0:
        return None

    is_monotonic = all(
        segment_ranges[i + 1] <= segment_ranges[i] * (1 + monotonic_tolerance_pct / 100)
        for i in range(len(segment_ranges) - 1)
    )
    is_volume_monotonic = all(
        segment_volumes[i + 1] <= segment_volumes[i] * (1 + monotonic_tolerance_pct / 100)
        for i in range(len(segment_volumes) - 1)
    )

    distance_from_high = None
    if len(bars) >= high_lookback:
        prior_high = max(float(b["high"]) for b in bars[-high_lookback:-1])
        last_close = float(bars[-1]["close"])
        if prior_high > 0:
            distance_from_high = (prior_high - last_close) / prior_high * 100

    breakout_volume_ratio = None
    rel_vol = relative_volume(bars, lookback=25)
    if rel_vol and rel_vol[-1] is not None:
        breakout_volume_ratio = rel_vol[-1]

    return VcpAnalysis(
        segment_range_pct=segment_ranges,
        segment_volume=segment_volumes,
        contraction_ratio=segment_ranges[-1] / segment_ranges[0],
        is_monotonically_contracting=is_monotonic,
        is_volume_contracting=is_volume_monotonic,
        distance_from_n_day_high_pct=distance_from_high,
        breakout_volume_ratio=breakout_volume_ratio,
    )


def consolidation_range(bars: list[dict], lookback: int) -> dict | None:
    """直近lookback営業日の値幅(高値-安値)÷終値 を「保ち合いの狭さ」として返す。"""
    if len(bars) < lookback:
        return None
    window = bars[-lookback:]
    high = max(float(b["high"]) for b in window)
    low = min(float(b["low"]) for b in window)
    last_close = float(window[-1]["close"])
    if last_close == 0:
        return None
    return {
        "high": high, "low": low,
        "range_pct": (high - low) / last_close * 100,
        "sessions": lookback,
    }


def market_regime_by_date(index_bars: list[dict], ma_period: int = 200) -> dict[str, str]:
    """指数(日経平均等)の終値がma_period日移動平均より上なら'bull'、下なら'bear'。
    指示書7章「市場環境別成績」「地合いフィルタあり・なしの比較」に使う。
    """
    close_series = closes(index_bars)
    ma = sma(close_series, ma_period)
    out = {}
    for i, bar in enumerate(index_bars):
        if ma[i] is None:
            out[bar["date"]] = "unknown"
        else:
            out[bar["date"]] = "bull" if close_series[i] > ma[i] else "bear"
    return out


def daily_vwap_proxy(bar: dict) -> float:
    """実分足が無いため(高値+安値+終値)/3を日次VWAPの代理値とする。厳密なVWAPでは
    ないため、これを用いた検証は正式検証とせず探索的検証として扱う(STRATEGY_SPEC.md)。
    """
    return (float(bar["high"]) + float(bar["low"]) + float(bar["close"])) / 3


def has_upper_wick_rejection(bar: dict, wick_ratio_threshold: float = 0.4) -> bool:
    """上ヒゲが値幅の一定割合以上=終値が高値からの戻りで大きく後退=だまし警戒。"""
    o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
    full_range = h - l
    if full_range <= 0:
        return False
    body_top = max(o, c)
    upper_wick = h - body_top
    return (upper_wick / full_range) >= wick_ratio_threshold


def is_year_to_date_high_breakout(bars: list[dict], tolerance_pct: float = 0.1) -> list[bool]:
    """年初来高値ブレイク(Ver.8.7、指示書5章)。is_new_high_breakout(ローリング
    lookback日数)とは異なり、**当該カレンダー年の1月1日以降**の最高値を基準とする
    (暦年の途中でリセットされる、52週高値等の固定ウィンドウとは別の概念)。
    年の最初の営業日は「その日自身が年初来高値」として扱う(Trueにはしない、
    比較対象が無いため)。
    """
    out: list[bool] = []
    year_high = float("-inf")
    current_year = None
    for b in bars:
        year = b["date"][:4]
        if year != current_year:
            current_year = year
            year_high = float("-inf")
        high = float(b["high"])
        close = float(b["close"])
        is_breakout = year_high > float("-inf") and close >= year_high * (1 - tolerance_pct / 100)
        out.append(is_breakout)
        year_high = max(year_high, high)
    return out


def relative_strength_vs_benchmark(
    bars: list[dict], benchmark_bars_by_date: dict[str, float], *, lookback: int = 63,
) -> list[float | None]:
    """ベンチマーク指数(日経平均・東証グロース250等)に対する相対強度(Ver.8.7、
    指示書5章)。lookback営業日の累積リターン(個別銘柄 ÷ ベンチマーク)を単純な
    RS指標として返す(1.0超=ベンチマークに対して相対的に強い)。

    IBD(Investor's Business Daily)のRS Rating(全銘柄中の百分位ランク)のような
    「市場全体を母集団にした相対順位」は、本関数単体では計算しない(呼び出し側で
    複数銘柄のRS値をランク付けする必要がある)。本関数はその元になる個別銘柄の
    相対パフォーマンス比率のみを提供する。

    benchmark_bars_by_date: {"YYYY-MM-DD": 終値} 形式の辞書(日付が無い日は
    直前の既知の値を使わず、その日のRSはNoneとする。欠損を無期限補完しない)。
    """
    close_series = closes(bars)
    out: list[float | None] = []
    for i, b in enumerate(bars):
        if i < lookback:
            out.append(None)
            continue
        past_date = bars[i - lookback]["date"]
        cur_date = b["date"]
        bench_past = benchmark_bars_by_date.get(past_date)
        bench_cur = benchmark_bars_by_date.get(cur_date)
        if bench_past is None or bench_cur is None or bench_past == 0 or close_series[i - lookback] == 0:
            out.append(None)
            continue
        stock_return = close_series[i] / close_series[i - lookback]
        bench_return = bench_cur / bench_past
        out.append(stock_return / bench_return if bench_return != 0 else None)
    return out


@dataclass
class CupWithHandleAnalysis:
    cup_depth_pct: float
    cup_duration_sessions: int
    handle_depth_pct: float
    handle_duration_sessions: int
    handle_forms_in_upper_half: bool
    is_valid: bool


def detect_cup_with_handle(
    bars: list[dict], *,
    cup_lookback: int = 130,
    min_cup_duration: int = 35,
    max_cup_duration: int = 325,
    min_cup_depth_pct: float = 12.0,
    max_cup_depth_pct: float = 35.0,
    max_handle_duration: int = 10,
    min_handle_depth_pct: float = 3.0,
    max_handle_depth_pct: float = 15.0,
) -> CupWithHandleAnalysis | None:
    """カップウィズハンドルの簡易定量判定(Ver.8.7、指示書5章)。

    一般に説明される目安(William O'Neil/CANSLIM系の解説でよく言及される、
    カップの深さ12-33%・期間7-65週、ハンドルの深さ5-15%・期間1-2週程度)を
    参考に、以下のように定量化した近似であり、画像的なパターン認識ではない
    (指示書「誤った精度の印象を与えない」、DECISION_LOG.mdのエリオット波動
    見送りと同じ考え方で、閾値を全て明示し、画像認識のような曖昧な判定は行わない)。

    1. 直近cup_lookback営業日の中から「左側の高値」(ウィンドウの最初の方の最高値)
       を探す。
    2. 左側高値から現在までの間の最安値を「カップの底」とし、深さ(%)と期間
       (営業日数)がmin/max_cup_duration・min/max_cup_depth_pctの範囲内か確認する。
    3. カップの底から直近までを「ハンドル」とみなし、直近の戻り高値からの下落(%)
       と期間がmax_handle_duration・min/max_handle_depth_pctの範囲内か、かつ
       ハンドルの値動きがカップの上半分(左側高値と底の中間より上)で起きているかを
       確認する。

    該当するデータが無い(bars不足)場合はNoneを返す。is_valid=Falseは「カップ
    らしき形はあるが、全条件を満たさない」ことを示す(呼び出し側はis_validのみで
    判定すればよい)。
    """
    if len(bars) < cup_lookback:
        return None
    window = bars[-cup_lookback:]
    highs = [float(b["high"]) for b in window]
    lows = [float(b["low"]) for b in window]

    left_high_idx = highs.index(max(highs[: max(1, cup_lookback // 3)]))
    left_high = highs[left_high_idx]

    post_left = lows[left_high_idx:]
    if len(post_left) < 2:
        return None
    bottom_offset = post_left.index(min(post_left))
    bottom_idx = left_high_idx + bottom_offset
    cup_bottom = lows[bottom_idx]

    cup_depth_pct = (left_high - cup_bottom) / left_high * 100 if left_high > 0 else 0.0

    # カップの「右側」は底から直近高値(回復のピーク)までで、そこから先が
    # ハンドルになる。底からそのまま末尾までをハンドルにすると、カップの右側の
    # 回復区間(底から左側高値近くまで戻る過程)までハンドルに含んでしまう
    # (ハンドルの定義上の誤り)ため、回復ピークを別途特定する。
    right_side = window[bottom_idx:]
    right_high_offset = max(range(len(right_side)), key=lambda j: float(right_side[j]["high"]))
    cup_end_idx = bottom_idx + right_high_offset
    cup_duration = cup_end_idx - left_high_idx

    handle_window = window[cup_end_idx:]
    if len(handle_window) < 2:
        return None
    handle_high = max(float(b["high"]) for b in handle_window)
    handle_low = min(float(b["low"]) for b in handle_window)
    handle_duration = len(handle_window) - 1
    handle_depth_pct = (handle_high - handle_low) / handle_high * 100 if handle_high > 0 else 0.0

    cup_midpoint = (left_high + cup_bottom) / 2
    handle_forms_in_upper_half = handle_low >= cup_midpoint

    is_valid = (
        min_cup_duration <= cup_duration <= max_cup_duration
        and min_cup_depth_pct <= cup_depth_pct <= max_cup_depth_pct
        and handle_duration <= max_handle_duration
        and min_handle_depth_pct <= handle_depth_pct <= max_handle_depth_pct
        and handle_forms_in_upper_half
    )

    return CupWithHandleAnalysis(
        cup_depth_pct=cup_depth_pct, cup_duration_sessions=cup_duration,
        handle_depth_pct=handle_depth_pct, handle_duration_sessions=handle_duration,
        handle_forms_in_upper_half=handle_forms_in_upper_half, is_valid=is_valid,
    )
