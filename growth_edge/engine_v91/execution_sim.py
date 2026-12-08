"""④ 約定シミュレーション(Ver.9.1エンジン再設計指示2章・3章対応)。

生値系列(data_provider.build_raw_bars_by_code)のみを使う。株式分割・併合の
保有株数・取得原価・ストップ・目標価格への変換は、公式のAdjFactor(その日の
バーに含まれる、J-Quants公式データ)で行い、価格ジャンプからの推測
(execution_model.detect_price_reset_ratio/is_plausible_split_ratio)は使わない
(指示書3章「価格ジャンプだけによる分割推測を正式経路から排除する」)。

値幅制限による約定不能判定は、J-QuantsのUL/LLフラグ(公式、当日ストップ高/安で
張り付いたことの一次情報)を優先し、フラグが無い場合のみ既存の価格テーブル照合
(execution_model.is_suspected_limit_lock等)にフォールバックする。
"""
from __future__ import annotations

from dataclasses import dataclass

import execution_model as em


@dataclass
class FillDecision:
    filled: bool
    price: float | None
    reason: str  # "stop"|"target"|"time_exit"|"none"|"limit_lock_cannot_sell"


def apply_official_split_adjustment(trade, bar_raw_today: dict) -> bool:
    """当日が公式の分割・併合等の基準値段変更日(AdjFactor != 1.0)であれば、
    保有中の建玉の取得原価・ストップ・目標価格・株数をその場で変換する。
    変換を行った場合True(監査ログ用)。
    """
    adj_factor = bar_raw_today.get("adj_factor", 1.0) or 1.0
    if adj_factor == 1.0:
        return False
    trade.entry_price *= adj_factor
    trade.stop_price *= adj_factor
    trade.target_price *= adj_factor
    trade.shares = max(int(round(trade.shares / adj_factor)), 1)
    return True


def is_unfillable_sell(bar_raw_today: dict, prior_bar_raw: dict | None) -> bool:
    if bar_raw_today.get("limit_down_flag"):
        return True
    if prior_bar_raw is None:
        return False
    return em.is_suspected_limit_lock(bar_raw_today, float(prior_bar_raw["close"]))


def is_locked_up(bar_raw_today: dict, prior_bar_raw: dict | None) -> bool:
    if bar_raw_today.get("limit_up_flag"):
        return True
    if prior_bar_raw is None:
        return False
    return em.is_locked_at_limit(bar_raw_today, float(prior_bar_raw["close"]), direction="up")


def resolve_gap_fill(trade, bar_raw_today: dict, prior_bar_raw: dict | None) -> FillDecision:
    """寄付きのギャップ決済判定(既存建玉のみ)。公式分割調整は呼び出し元が
    apply_official_split_adjustmentで事前に適用済みであることを前提とする。
    """
    open_price = float(bar_raw_today["open"])
    gapped_through_stop = open_price <= trade.stop_price
    gapped_through_target = open_price >= trade.target_price
    unfillable_sell = gapped_through_stop and is_unfillable_sell(bar_raw_today, prior_bar_raw)
    if (gapped_through_stop or gapped_through_target) and not unfillable_sell:
        return FillDecision(True, open_price, "stop" if gapped_through_stop else "target")
    if gapped_through_stop and unfillable_sell:
        return FillDecision(False, None, "limit_lock_cannot_sell")
    return FillDecision(False, None, "none")


def resolve_entry_lock_check(bar_raw_today: dict, prior_bar_raw: dict | None) -> bool:
    """新規発注(買い)がストップ高張り付きで約定不能かどうか。"""
    return is_locked_up(bar_raw_today, prior_bar_raw)


def resolve_intraday_exit(trade, bar_raw_today: dict, prior_bar_raw: dict | None,
                           *, holding_sessions_after_increment: int, max_holding_sessions: int) -> FillDecision:
    if is_unfillable_sell(bar_raw_today, prior_bar_raw):
        return FillDecision(False, None, "limit_lock_cannot_sell")
    exit_result = em.resolve_same_bar_exit(
        bar_raw_today, trade.stop_price, trade.target_price,
        prior_close=float(prior_bar_raw["close"]) if prior_bar_raw is not None else None)
    if exit_result.exit_reason != "none":
        return FillDecision(True, exit_result.exit_price, exit_result.exit_reason)
    if holding_sessions_after_increment >= max_holding_sessions:
        return FillDecision(True, exit_result.exit_price, "time_exit")
    return FillDecision(False, None, "none")
