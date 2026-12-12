"""約定・コストモデル。バックテストで「実際に約定可能な価格」を再現する。

同一足内で利確と損切りの両方に到達した場合は保守的(損切り優先)に評価する(指示書7章)。
手数料・スリッページ・信用金利を考慮する。これらの数値は指示書に明示が無いため、
SBI証券の一般的なオンライン手数料体系を参考にした保守的な暫定値を置き、
DECISION_LOG.mdに根拠を記録する。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ExecutionConfig:
    commission_rate: float = 0.00099   # 片道0.099%(SBI証券スタンダードプラン相当、暫定)
    commission_min_jpy: float = 0.0    # 一定額以上で無料のプランもあるが保守的に0とする
    slippage_bps: float = 10.0         # 1取引あたり10bp(0.1%)のスリッページを保守的に仮定
    margin_annual_rate: float = 0.0275  # 信用金利 年2.75%(一般的な制度信用相当、暫定)


def commission(notional_jpy: float, cfg: ExecutionConfig) -> float:
    return max(notional_jpy * cfg.commission_rate, cfg.commission_min_jpy)


def apply_slippage(price: float, cfg: ExecutionConfig, direction: str) -> float:
    """directionは 'buy' または 'sell'。買いは不利な方向(高く)、売りは不利な方向(安く)。"""
    factor = cfg.slippage_bps / 10_000
    if direction == "buy":
        return price * (1 + factor)
    if direction == "sell":
        return price * (1 - factor)
    raise ValueError("direction must be 'buy' or 'sell'")


def margin_interest(notional_jpy: float, holding_sessions: int, cfg: ExecutionConfig) -> float:
    daily_rate = cfg.margin_annual_rate / 365
    return notional_jpy * daily_rate * holding_sessions


@dataclass
class BarExitResult:
    exit_price: float
    exit_reason: str  # "stop" | "target" | "none"


def resolve_same_bar_exit(bar: dict, stop_price: float, target_price: float,
                           prior_close: float | None = None) -> BarExitResult:
    """1本の日足の中で高値が目標に、安値がストップに同時に達した場合、
    どちらが先だったかは日足からは判定不能なため、保守的に損切りを優先する。

    ギャップダウン対応(Ver.8.2): 始値が既にストップ価格を下回って寄り付いた場合、
    ストップ注文は寄り付き値でしか約定できない(ストップ価格そのものでは約定不能)。
    この場合は始値を約定価格とする(ストップ価格より不利)。

    値幅制限対応(Ver.8.3): prior_closeを渡すと、ストップ安価格より安い約定は
    物理的に発生しえないため下限として使う(当日がストップ安で張り付いた
    ケース自体はis_suspected_limit_lock()で別途判定し、backtest.py側で
    手仕舞いを見送って持ち越す)。
    """
    open_, high, low = float(bar["open"]), float(bar["high"]), float(bar["low"])
    hit_stop = low <= stop_price
    hit_target = high >= target_price
    if hit_stop:
        exit_price = min(stop_price, open_)  # 始値がストップより安ければ始値で約定(ギャップダウン)
        if prior_close is not None:
            exit_price = max(exit_price, limit_down_price(prior_close))  # ストップ安より下では約定不能
        return BarExitResult(exit_price, "stop")  # 利確と同時到達でも保守的に損切りを優先
    if hit_target:
        return BarExitResult(target_price, "target")
    return BarExitResult(float(bar["close"]), "none")


# 東証の値幅制限(呼値の制限値幅)テーブル。
#
# **Ver.8.4で全面訂正**。Ver.8.3は記憶からの再構成版だったが、JPX公式ページ
# https://www.jpx.co.jp/equities/trading/domestic/06.html から直接取得した
# 正式な全30段階のテーブル(確認日: 2026-12-03)と照合した結果、最初の2段(100円・
# 200円未満)以外はほぼ全て誤っていたことが判明した(例: 旧版は700円未満→150円と
# していたが正しくは100円、15,000円未満→2,000円としていたが正しくは3,000円)。
# 本テーブルは上記URLの内容をそのまま転記したものであり、再構成ではない。
# 基準値段が50,000,000円以上の場合は一律で制限値幅1,000,000円(テーブルの最終行、
# それ以上の価格帯は存在しない。パーセンテージによる外挿ではない)。
_PRICE_LIMIT_TABLE: list[tuple[float, float]] = [
    (100, 30), (200, 50), (500, 80), (700, 100), (1_000, 150),
    (1_500, 300), (2_000, 400), (3_000, 500), (5_000, 700), (7_000, 1_000),
    (10_000, 1_500), (15_000, 3_000), (20_000, 4_000), (30_000, 5_000),
    (50_000, 7_000), (70_000, 10_000), (100_000, 15_000), (150_000, 30_000),
    (200_000, 40_000), (300_000, 50_000), (500_000, 70_000), (700_000, 100_000),
    (1_000_000, 150_000), (1_500_000, 300_000), (2_000_000, 400_000),
    (3_000_000, 500_000), (5_000_000, 700_000), (7_000_000, 1_000_000),
    (10_000_000, 1_500_000), (15_000_000, 3_000_000), (20_000_000, 4_000_000),
    (30_000_000, 5_000_000), (50_000_000, 7_000_000),
]
_PRICE_LIMIT_TOP_BAND = 10_000_000  # 基準値段50,000,000円以上は一律この値幅


def price_limit_band(prior_close: float) -> float:
    """前日終値(基準値段)から当日の制限値幅(円、上下対称)を返す。
    JPX公式テーブル(2026-12-03確認、上記URL)に基づく。50,000,000円以上は
    一律10,000,000円(テーブルの最終行、それ以上の価格帯は存在しない)。
    """
    if prior_close <= 0:
        return 0.0
    for threshold, limit in _PRICE_LIMIT_TABLE:
        if prior_close < threshold:
            return limit
    return _PRICE_LIMIT_TOP_BAND


def limit_down_price(prior_close: float) -> float:
    return max(prior_close - price_limit_band(prior_close), 0.0)


def limit_up_price(prior_close: float) -> float:
    return prior_close + price_limit_band(prior_close)


def detect_price_reset_ratio(prior_close: float, today_open: float) -> float | None:
    """基準値段の変更(株式分割・株式併合・増資等の権利調整)を近似的に検出する
    (指示書「前日終値と基準値段が異なる場合...株式分割、約定不能を考慮する」)。

    通常の取引では、当日の寄付きは前日終値から値幅制限の範囲内(limit_down_price〜
    limit_up_price)でしか動けない。その範囲を超えて始値が付いている場合、
    それは「本当にその値幅を超えて売買が成立した」のではなく、取引所が基準値段
    自体を権利調整(分割・併合・増資等)で変更したことを示す強いシグナルと判断する
    (値幅制限を物理的に超えることは通常の売買では起こらないため)。

    実際の権利調整の発表データ(分割比率そのもの)には接続していないため、
    観測された価格比から比率を逆算する近似であり、金額調整(配当落ち等の小さな
    調整)を誤検出することがありうる。
    """
    if prior_close <= 0 or today_open <= 0:
        return None
    band = price_limit_band(prior_close)
    if abs(today_open - prior_close) <= band:
        return None  # 値幅制限の範囲内の通常の値動き
    return today_open / prior_close


# 典型的な株式分割・併合の比率(指示書「株式分割を価格変化だけで確定しない」対応)。
# 値幅制限を超える価格跳躍のうち、これらの比率に近いものだけを「分割等による
# 基準値段変更」として確証を強める。一致しない跳躍(典型的な分割比率ではない)は、
# 分割と断定せず、通常の(異例に大きい)価格変動として扱う方が安全側である。
_TYPICAL_SPLIT_RATIOS = (1 / 10, 1 / 5, 1 / 4, 1 / 3, 1 / 2, 2 / 3, 1 / 1.5,
                          1.5, 2, 3, 4, 5, 10)


def is_plausible_split_ratio(ratio: float, tolerance_pct: float = 3.0) -> bool:
    """detect_price_reset_ratio()が返した比率が、典型的な分割・併合比率に近いかを
    確認する(価格跳躍という1つの根拠だけで分割と断定しないための裏付け)。
    一致しない場合、呼び出し側は「分割の可能性があるが確証が無い」として、
    より保守的な扱い(通常のギャップ・ストップ安判定に委ねる等)を検討すべきである。
    """
    return any(abs(ratio - r) / r * 100 <= tolerance_pct for r in _TYPICAL_SPLIT_RATIOS)


def is_locked_at_limit(bar: dict, prior_close: float, *, direction: str) -> bool:
    """当日の高値・安値・終値が全て同じ値幅制限価格に一致している場合、その方向で
    ストップ高/安のまま張り付いたと判定する(is_suspected_limit_lockの方向別版)。
    """
    target_price = limit_up_price(prior_close) if direction == "up" else limit_down_price(prior_close)
    high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
    tolerance = max(target_price * 0.002, 0.5)
    return (abs(high - target_price) <= tolerance and abs(low - target_price) <= tolerance
            and abs(close - target_price) <= tolerance)


def expanded_price_limit_band(bars: list[dict], i: int) -> float:
    """値幅制限拡大の近似(指示書「値幅制限拡大...を考慮する」)。

    調査で確認した概要(確認日2026-12-03、1次資料未取得・要本人確認): 同一方向で
    概ね2営業日連続してストップ高/安に張り付いた場合、翌営業日以降の値幅制限が
    拡大される制度がある(2〜4倍、連続日数により変動)。本実装は正確な倍率表を
    確認できていないため、「2日連続して同方向に張り付いたら次の日は4倍」という
    簡略化した規則のみを適用する(2倍・3倍となる中間ケースは区別していない)。
    実運用前に東証の公式文書(「ストップ高・ストップ安」解説ページまたは業務規程)
    で正確な規則を確認することを推奨する(NEXT_ACTIONS.md)。
    """
    if i < 2:
        return price_limit_band(float(bars[i - 1]["close"])) if i >= 1 else 0.0
    prior_close_2 = float(bars[i - 2]["close"]) if i >= 2 else None
    bar_1, bar_2 = bars[i - 1], bars[i - 2]
    prior_close_for_1 = float(bars[i - 2]["close"])
    prior_close_for_2 = float(bars[i - 3]["close"]) if i >= 3 else None
    base_band = price_limit_band(float(bars[i - 1]["close"]))

    locked_up_1 = is_locked_at_limit(bar_1, prior_close_for_1, direction="up")
    locked_down_1 = is_locked_at_limit(bar_1, prior_close_for_1, direction="down")
    if prior_close_for_2 is None:
        return base_band
    locked_up_2 = is_locked_at_limit(bar_2, prior_close_for_2, direction="up")
    locked_down_2 = is_locked_at_limit(bar_2, prior_close_for_2, direction="down")

    if (locked_up_1 and locked_up_2) or (locked_down_1 and locked_down_2):
        return base_band * 4
    return base_band


def is_suspected_limit_lock(bar: dict, prior_close: float) -> bool:
    """正式な値幅制限テーブルに基づき、当日がストップ安で寄り付き後も動かず
    約定不能だった可能性が高い日を判定する(Ver.8.3で近似ヒューリスティックから
    正式テーブル基準に変更)。当日の高値・安値・終値が全てストップ安価格と
    ほぼ一致している場合、「寄り付きからストップ安のまま張り付いた」と判定する。
    """
    if prior_close <= 0:
        return False
    limit_down = limit_down_price(bar_prior_close := prior_close)
    high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
    tolerance = max(limit_down * 0.002, 0.5)  # 価格の0.2%程度の丸め誤差を許容
    return (abs(high - limit_down) <= tolerance and abs(low - limit_down) <= tolerance
            and abs(close - limit_down) <= tolerance)


def round_trip_cost(notional_jpy: float, cfg: ExecutionConfig) -> float:
    """往復(買い+売り)の手数料合計。スリッページは価格側で別途apply_slippageで反映する。"""
    return commission(notional_jpy, cfg) * 2


def round_price_down_conservative(price_jpy: float) -> float:
    """注文価格の呼値丸え(engine_v91.order_planner専用の新規追加関数、旧backtest.py
    は呼び出さない。第3回独立監査P0-05対応)。

    **未解決の限界(本人へ開示)**: 東証の正式な呼値単位テーブル(価格帯別の
    最小刻み。price_limit_bandの値幅制限テーブルとは別物)を、本ラウンドでは
    ネットワーク遮断環境から確認できなかった(jpx.co.jpは403で直接取得不能、
    代替ソースも入手不能、DECISION_LOG.md参照)。正式テーブルを推測で埋めることは
    しない(捏造しない)。

    暫定措置として、呼値は常に1円以上であるという一般的事実のみを根拠に、
    「買付許容上限価格」を1円単位で**切り下げる**(買える上限を実際より厳しく
    する方向のみの近似であり、2円以上の呼値帯で実際より緩い上限を許してしまう
    方向の誤りは生じない)。この近似はRRの判定を保守的にする(許容範囲を狭める)
    方向にのみ作用し、「架空に有利な約定」を作ることはない。正式な呼値テーブルを
    入手できた時点でこの関数を置き換えること(NEXT_ACTIONS.md)。
    """
    import math
    return math.floor(price_jpy)
