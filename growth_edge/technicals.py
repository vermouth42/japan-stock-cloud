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
    """VCP(Volatility Contraction Pattern)の簡易定量化(Ver.8.3、戦略B4用)。
    直近lookback営業日をsegments個に分割し、各区間の値幅(高値-安値)%の平均を求める。
    区間が進むにつれて値幅が単調に縮小していれば「収縮している」とみなし、
    最初の区間に対する最後の区間の比率(小さいほど収縮が強い)を返す。1.0以上は
    収縮していない。カップウィズハンドルの正式な形状認識ではなく、値幅収縮という
    VCPの核となる性質のみを近似した簡略実装(STRATEGY_SPEC.md参照)。
    """
    if len(bars) < lookback:
        return None
    window = bars[-lookback:]
    segment_len = lookback // segments
    if segment_len < 3:
        return None
    ranges = []
    for s in range(segments):
        segment = window[s * segment_len:(s + 1) * segment_len]
        closes_seg = [float(b["close"]) for b in segment if float(b["close"]) > 0]
        if not closes_seg:
            return None
        avg_range_pct = sum(
            (float(b["high"]) - float(b["low"])) / float(b["close"]) * 100 for b in segment
        ) / len(segment)
        ranges.append(avg_range_pct)
    if ranges[0] <= 0:
        return None
    return ranges[-1] / ranges[0]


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
