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


def resolve_same_bar_exit(bar: dict, stop_price: float, target_price: float) -> BarExitResult:
    """1本の日足の中で高値が目標に、安値がストップに同時に達した場合、
    どちらが先だったかは日足からは判定不能なため、保守的に損切りを優先する。

    ギャップダウン対応(Ver.8.2): 始値が既にストップ価格を下回って寄り付いた場合、
    ストップ注文は寄り付き値でしか約定できない(ストップ価格そのものでは約定不能)。
    この場合は始値を約定価格とする(ストップ価格より不利)。信用取引の制度上、
    ストップ安(値幅制限)で売り手が付かず約定不能になるケースは、
    is_suspected_limit_lock()で別途判定する。
    """
    open_, high, low = float(bar["open"]), float(bar["high"]), float(bar["low"])
    hit_stop = low <= stop_price
    hit_target = high >= target_price
    if hit_stop:
        exit_price = min(stop_price, open_)  # 始値がストップより安ければ始値で約定(ギャップダウン)
        return BarExitResult(exit_price, "stop")  # 利確と同時到達でも保守的に損切りを優先
    if hit_target:
        return BarExitResult(target_price, "target")
    return BarExitResult(float(bar["close"]), "none")


def is_suspected_limit_lock(bar: dict, prior_close: float, *,
                             narrow_range_pct: float = 0.5, big_move_pct: float = 8.0) -> bool:
    """ストップ安(値幅制限)で売買が成立しなかった可能性のある日を近似的に検出する。
    東証の正式な値幅制限テーブル(価格帯別)は実装していない(簡略化、DECISION_LOG.md参照)。
    その日の値幅が極端に狭く(高値≒安値)、かつ前日比で大きく下落している場合、
    「寄り付きから動かない=買い手が付かずストップ安のまま張り付いた」可能性が高いと
    近似する。真の値幅制限表より粗いため、過大・過少検出の両方がありうる。
    """
    high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
    if prior_close <= 0 or close >= prior_close:
        return False
    range_pct = (high - low) / prior_close * 100
    move_pct = (close - prior_close) / prior_close * 100
    return range_pct <= narrow_range_pct and move_pct <= -big_move_pct


def round_trip_cost(notional_jpy: float, cfg: ExecutionConfig) -> float:
    """往復(買い+売り)の手数料合計。スリッページは価格側で別途apply_slippageで反映する。"""
    return commission(notional_jpy, cfg) * 2
