"""④ 約定シミュレーション(Ver.9.1.1第3回独立監査前・必須検収指示3章・4章対応)。

生値系列(data_provider.build_raw_bars_by_code)のみを使う。株式分割・併合の
保有株数・取得原価・ストップ・目標価格への変換は、公式のAdjFactor(その日の
バーに含まれる、J-Quants公式データ)で行い、価格ジャンプからの推測
(execution_model.detect_price_reset_ratio/is_plausible_split_ratio)は使わない。

値幅制限による約定不能判定は、J-QuantsのUL/LLフラグ(公式、当日ストップ高/安で
張り付いたことの一次情報)を優先し、フラグが無い場合のみ既存の価格テーブル照合
(execution_model.is_suspected_limit_lock等)にフォールバックする。

指示書4章「AdjFactorが1以外という理由だけで、全てを通常の株式分割として処理して
よいか確認する。分割・併合・ライツイシューを区別し、企業行動種別が不明な場合は
隔離する」対応。全キャッシュ(cache/jquants/equities_bars_daily_*.json)を実査した
結果(確認日2026-12-09)、AdjFactor!=1の535行のうち523行はExRT="1"かつ典型的な
分割・併合比率(0.5・0.333...等)に一致し、残り12行(ExRT="2"が8行・ExRT="3"が4行)
は比率が0.64〜1.2等の非典型値だった。ExRTフィールドの正式な値定義はJ-Quants公式
ドキュメントで確認できていない(ネットワーク遮断環境のため本ラウンドでは照会不能)
ため、ExRTの値そのものには依拠せず、**比率が典型的な分割・併合比率と一致するか
どうか**(execution_model.is_plausible_split_ratio、既存の公式方式)のみを基準に
「通常の分割・併合」と「企業行動種別不明」を区別する(確証の無いExRT値の意味を
推測で確定しない)。種別不明のAdjFactor変更日に遭遇した建玉は、調整を適用せず
即座に時価決済して隔離する(isolated_trades、確定損益・PF等の正式指標には混入
しない。DECISION_LOG.md D9x参照)。
"""
from __future__ import annotations

from dataclasses import dataclass

import execution_model as em


@dataclass
class FillDecision:
    filled: bool
    price: float | None
    reason: str  # "stop"|"target"|"time_exit"|"none"|"limit_lock_cannot_sell"


def classify_corporate_action(adj_factor: float) -> str:
    """AdjFactorの値から企業行動の種別を分類する。"none"(変更無し)・
    "clean_split_or_consolidation"(典型的な分割・併合比率に一致、公式調整を適用)・
    "unknown_adjustment_type_isolated"(非典型比率、ライツイシュー等の疑いがあるが
    確証が無いため調整を適用せず隔離する)の3値。
    """
    if adj_factor == 1.0:
        return "none"
    if em.is_plausible_split_ratio(adj_factor):
        return "clean_split_or_consolidation"
    return "unknown_adjustment_type_isolated"


def apply_official_split_adjustment(trade, bar_raw_today: dict) -> tuple[bool, str]:
    """当日が公式の分割・併合等の基準値段変更日(AdjFactor != 1.0)であれば、
    保有中の建玉の取得原価・ストップ・目標価格・株数をその場で変換する。
    戻り値は(調整を行ったか, 企業行動種別)。種別が"unknown_adjustment_type_isolated"
    の場合は調整を行わない(呼び出し元が隔離処理する、指示書4章)。
    """
    adj_factor = bar_raw_today.get("adj_factor", 1.0) or 1.0
    action_type = classify_corporate_action(adj_factor)
    if action_type == "none":
        return False, action_type
    if action_type == "unknown_adjustment_type_isolated":
        return False, action_type
    trade.entry_price *= adj_factor
    trade.stop_price *= adj_factor
    trade.target_price *= adj_factor
    trade.shares = max(int(round(trade.shares / adj_factor)), 1)
    return True, action_type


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


@dataclass
class ReservedOrderFillDecision:
    filled: bool
    price: float | None
    reason: str  # "filled"|"locked_up_cannot_buy"|"entry_day_unknown_corporate_action_type_isolated"


def resolve_reserved_order_fill(reserved_order, bar_today: dict, exec_cfg: em.ExecutionConfig
                                 ) -> ReservedOrderFillDecision:
    """指示書1章の手順4〜5(当日の価格情報を読み込んだ後の、予約済み注文の約定
    解決)。予約(order_planner.rank_and_reserve_orders)は当日のバーを一切見ていない
    ため、ここで初めて当日の情報を使う。

    指示書4章「発注前の分割...を検証する」対応: 発注日当日にAdjFactorが企業行動
    種別不明(ライツイシュー等の疑い)の場合、前日終値基準で計算した
    max_buy_price_jpyが当日の実際の基準値段と整合しない可能性があるため、
    発注を見送る(隔離、捏造しない)。
    """
    action_type = classify_corporate_action(bar_today.get("adj_factor", 1.0) or 1.0)
    if action_type == "unknown_adjustment_type_isolated":
        return ReservedOrderFillDecision(False, None, "entry_day_unknown_corporate_action_type_isolated")
    prior_bar_for_sig = reserved_order.prior_bar_for_sig
    if is_locked_up(bar_today, prior_bar_for_sig):
        return ReservedOrderFillDecision(False, None, "locked_up_cannot_buy")
    actual_entry_price = em.apply_slippage(float(bar_today["open"]), exec_cfg, "buy")
    if actual_entry_price > reserved_order.plan.max_buy_price_jpy:
        # max_buy_price_jpyは値幅制限上限とRR確保上限の小さい方(order_planner.
        # plan_order参照)であり、通常のギャップアップでもこれを超えることがある
        # (値幅制限そのものには達していないが、費用込みRRが最低基準を割る大きさの
        # ギャップ)。指示書3章「通常想定のストップ約定と、ギャップ・売却不能による
        # 超過損失を区別する」対応として、このような異例のギャップは見送る
        # (実際の約定価格が想定より不利な場合に無理に取引を成立させない)。
        return ReservedOrderFillDecision(False, None, "gap_up_exceeds_rr_acceptable_max_buy_price")
    return ReservedOrderFillDecision(True, actual_entry_price, "filled")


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
