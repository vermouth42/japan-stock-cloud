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


# 東証の値幅制限(呼値の制限値幅)テーブル。公式規則を基に再構成した(Ver.8.3)。
# 前日終値がこの価格未満の場合、制限値幅(円)は右側の値。本セッションではライブの
# 公式文書を直接取得していないため、既知の規則からの再構成であり、公式テーブルの
# 全価格帯を網羅する保証はない(高価格帯は概算)。実際の取引判断には東証の最新の
# 公式文書で検証すること(DECISION_LOG.md参照)。
_PRICE_LIMIT_TABLE: list[tuple[float, float]] = [
    (100, 30), (200, 50), (300, 80), (500, 100), (700, 150), (1_000, 200),
    (1_500, 300), (2_000, 400), (3_000, 500), (5_000, 700), (7_000, 1_000),
    (10_000, 1_500), (15_000, 2_000), (20_000, 3_000), (30_000, 4_000),
    (50_000, 5_000), (70_000, 7_000), (100_000, 10_000), (150_000, 15_000),
    (200_000, 20_000), (300_000, 30_000), (500_000, 50_000), (700_000, 70_000),
    (1_000_000, 100_000), (1_500_000, 150_000), (2_000_000, 200_000),
    (3_000_000, 300_000), (5_000_000, 500_000), (7_000_000, 700_000),
    (10_000_000, 1_000_000),
]


def price_limit_band(prior_close: float) -> float:
    """前日終値から当日の制限値幅(円、上下対称)を返す。テーブル外の高価格帯は
    最終行の比率(約10%)で概算する。
    """
    if prior_close <= 0:
        return 0.0
    for threshold, limit in _PRICE_LIMIT_TABLE:
        if prior_close < threshold:
            return limit
    return prior_close * 0.10  # テーブル範囲外の超高値格帯の概算


def limit_down_price(prior_close: float) -> float:
    return max(prior_close - price_limit_band(prior_close), 0.0)


def limit_up_price(prior_close: float) -> float:
    return prior_close + price_limit_band(prior_close)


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
