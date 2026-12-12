"""④ 約定シミュレーション(第3回独立監査前・必須検収指示3章・4章、
第3回独立監査後の最小修正指示書1章対応、Ver.9.1.2)。

生値系列(data_provider.build_raw_bars_by_code)のみを使う。株式分割・併合の
保有株数・取得原価・ストップ・目標価格への変換は、公式のAdjFactor(その日の
バーに含まれる、J-Quants公式データ)で行い、価格ジャンプからの推測
(execution_model.detect_price_reset_ratio等)は使わない。

値幅制限による約定不能判定(Ver.9.1.2で修正): J-Quants公式仕様(確認日
2026-12-12、https://jpx-jquants.com/ja/spec/eq-bars-daily)「UL/LLフラグは
終値に基づく判定ではなく、当日の約定値段[高値/安値]が当日の制限値幅上限/下限に
到達していれば1になる」ことを確認した。これは「到達した」ことの一次情報であり、
「その方向の約定が終日不能だった」ことは意味しない。旧版はフラグのみで約定不能を
断定していたため、O100/H150/L99/C100(UL=1)のような「一時的に上限へ到達したが
大半は別の値段で普通に売買された日」でも寄り付きの買い注文を無条件に棄却していた
(第3回独立監査P0-01反例)。本版はUL/LLフラグを「到達した」という一次情報として
ログ・隔離判定に残しつつ、約定可否そのものは当日のH/L/Cが実質的に値幅制限価格へ
一致しているか(execution_model.is_locked_at_limit/is_suspected_limit_lock、
backtest.pyと共有する既存の正式テーブル判定。本モジュールは当該関数を変更せず
再利用する、旧エンジンの再現性を保つためexecution_model.pyは不変とする)でのみ
判定する。

企業行動種別の分類(Ver.9.1.2で修正): 第3回独立監査の指摘により、J-Quants公式
ドキュメント(https://jpx-jquants.com/ja/spec/eq-bars-daily)でExRTフィールドが
「1：株式分割[株式無償割当を含む]、2：株式併合、3：ライツイシュー」と公式に
定義されていることを確認した(確認日2026-12-12)。前ラウンド(Ver.9.1.1)は
ネットワーク遮断環境のため公式定義を確認できておらず、典型的な分割・併合比率と
一致するかどうか(execution_model.is_plausible_split_ratio)だけで種別不明を
判定していたが、本版はExRTの公式値を直接使う。ExRT=3(ライツイシュー)は
調整計算仕様上「AdjFactorを1とみなして別に累積する」特殊な扱いが必要であり、
本エンジンはその特殊計算を実装していないため、ExRT=3は常に企業行動種別不明として
隔離する(捏造しない)。ExRT=1・2についても、典型的な分割・併合比率との整合性
チェック(is_plausible_split_ratio)を裏付けとして併用し、公式種別とAdjFactorの
比率が食い違う場合(データ不整合の疑い)も隔離する。
"""
from __future__ import annotations

from dataclasses import dataclass

import execution_model as em


@dataclass
class FillDecision:
    filled: bool
    price: float | None
    reason: str  # "stop"|"target"|"time_exit"|"none"|"limit_lock_cannot_sell"


def classify_corporate_action(adj_factor: float, ex_rights_type: str | None = None) -> str:
    """AdjFactorとExRT(公式種別)から企業行動の種別を分類する。"none"(変更無し)・
    "clean_split_or_consolidation"(ExRTが1[株式分割]か2[株式併合]、かつ比率が
    典型的な分割・併合比率に一致、公式調整を適用)・"unknown_adjustment_type_isolated"
    (ExRT=3[ライツイシュー]・ExRT欠損・比率不整合のいずれか。確証が無いため調整を
    適用せず隔離する)の3値。
    """
    if adj_factor == 1.0:
        return "none"
    if ex_rights_type in ("1", "2") and em.is_plausible_split_ratio(adj_factor):
        return "clean_split_or_consolidation"
    return "unknown_adjustment_type_isolated"


def apply_official_split_adjustment(trade, bar_raw_today: dict) -> tuple[bool, str]:
    """当日が公式の分割・併合等の基準値段変更日(AdjFactor != 1.0)であれば、
    保有中の建玉の取得原価・ストップ・目標価格・株数をその場で変換する。
    戻り値は(調整を行ったか, 企業行動種別)。種別が"unknown_adjustment_type_isolated"
    の場合は調整を行わない(呼び出し元が隔離処理する、最小修正指示書1章)。

    同一企業行動の二重適用防止(最小修正指示書1章「適用済みaction IDを持ち、
    同じ企業行動を2回適用しない」): action_id(銘柄・日付)をtrade.
    applied_corporate_action_idsへ記録し、既に適用済みなら再適用しない
    (日次ブロックブートストラップ等で同じ日付が2回出現する場合の安全網。
    通常の連続run自体では各日付は1回しか処理されない)。

    端株の保存(最小修正指示書1章「端株をroundで消さない」): 株数/AdjFactorが
    整数にならない場合、floor(切り下げ)した整数株のみを通常取引単位として残し、
    残りの端数は`trade.fractional_entitlement_remainder`へ分離して保存する
    (経済的価値が確定できない未解決の持分として、通常の100株単位取引へ混ぜない。
    現金交付等の実際の処理方法は本人が別途確認する前提とし、本エンジンは
    「消さない」ことのみを保証する)。
    """
    adj_factor = bar_raw_today.get("adj_factor", 1.0) or 1.0
    ex_rights_type = bar_raw_today.get("ex_rights_type")
    action_type = classify_corporate_action(adj_factor, ex_rights_type)
    if action_type == "none":
        return False, action_type
    if action_type == "unknown_adjustment_type_isolated":
        return False, action_type
    action_id = f"{trade.code}:{bar_raw_today.get('date')}"
    if action_id in trade.applied_corporate_action_ids:
        return False, "already_applied_duplicate_action_id_skipped"
    trade.applied_corporate_action_ids.append(action_id)
    trade.entry_price *= adj_factor
    trade.stop_price *= adj_factor
    trade.target_price *= adj_factor
    raw_new_shares = trade.shares / adj_factor + trade.fractional_entitlement_remainder
    whole_shares = int(raw_new_shares // 1)
    trade.fractional_entitlement_remainder = raw_new_shares - whole_shares
    trade.shares = whole_shares
    return True, action_type


def is_unfillable_sell(bar_raw_today: dict, prior_bar_raw: dict | None) -> bool:
    """当日が寄り付きから終日ストップ安で一本値(約定不能)だったかどうか。
    reached_lower_limit_flag(到達の一次情報)だけでは判定しない(P0-01)。
    """
    if prior_bar_raw is None:
        return False
    return em.is_suspected_limit_lock(bar_raw_today, float(prior_bar_raw["close"]))


def is_locked_up(bar_raw_today: dict, prior_bar_raw: dict | None) -> bool:
    """当日が寄り付きから終日ストップ高で一本値(買い約定不能)だったかどうか。
    reached_upper_limit_flag(到達の一次情報)だけでは判定しない(P0-01)。
    """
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
    stop_price_jpy: float | None = None  # 当日分割調整後(発注日当日分割の場合のみ元値と異なる)
    target_price_jpy: float | None = None
    shares: int | None = None
    fractional_entitlement_remainder: float = 0.0


def resolve_reserved_order_fill(reserved_order, bar_today: dict, exec_cfg: em.ExecutionConfig
                                 ) -> ReservedOrderFillDecision:
    """指示書1章の手順4〜5(当日の価格情報を読み込んだ後の、予約済み注文の約定
    解決)。予約(order_planner.rank_and_reserve_orders)は当日のバーを一切見ていない
    ため、ここで初めて当日の情報を使う。

    指示書4章・最小修正指示書1章「発注前の分割...を検証する」対応: 発注日当日に
    AdjFactorが企業行動種別不明(ライツイシュー等の疑い)の場合、前日終値基準で
    計算したmax_buy_price_jpyが当日の実際の基準値段と整合しない可能性があるため、
    発注を見送る(隔離、捏造しない)。

    第3回独立監査P0-02対応(Ver.9.1.2)「予約後の分割も同じ」: 発注日当日が公式の
    クリーンな分割・併合(ExRTで確認済み)の場合、予約時(前営業日終値基準)の
    stop_price_jpy・target_price_jpy・max_buy_price_jpy・sharesは旧基準値段の
    スケールのままであり、当日の実際の基準値段(新スケール)と比較すると無関係な
    ギャップとして誤判定される(反例「シグナル翌日の分割も未変換のstop880で
    同様に純益19,757.448910円」)。本関数はこの場合、約定可否判定・新規建玉の
    生成に使う値を全てadj_factorでその場でスケールしてから使う(既存建玉の
    apply_official_split_adjustmentと同じ変換)。
    """
    adj_factor = bar_today.get("adj_factor", 1.0) or 1.0
    action_type = classify_corporate_action(adj_factor, bar_today.get("ex_rights_type"))
    if action_type == "unknown_adjustment_type_isolated":
        return ReservedOrderFillDecision(False, None, "entry_day_unknown_corporate_action_type_isolated")
    plan = reserved_order.plan
    max_buy_price_jpy = plan.max_buy_price_jpy
    stop_price_jpy = plan.stop_price_jpy
    target_price_jpy = plan.target_price_jpy
    shares = plan.shares
    fractional_entitlement_remainder = 0.0
    if action_type == "clean_split_or_consolidation":
        max_buy_price_jpy *= adj_factor
        stop_price_jpy *= adj_factor
        target_price_jpy *= adj_factor
        raw_new_shares = shares / adj_factor
        whole_shares = int(raw_new_shares // 1)
        fractional_entitlement_remainder = raw_new_shares - whole_shares
        shares = whole_shares
    if shares <= 0:
        return ReservedOrderFillDecision(False, None, "entry_day_split_reduced_shares_to_zero_isolated")
    prior_bar_for_sig = reserved_order.prior_bar_for_sig
    if is_locked_up(bar_today, prior_bar_for_sig):
        return ReservedOrderFillDecision(False, None, "locked_up_cannot_buy")
    actual_entry_price = em.apply_slippage(float(bar_today["open"]), exec_cfg, "buy")
    if actual_entry_price > max_buy_price_jpy:
        # max_buy_price_jpyは値幅制限上限とRR確保上限の小さい方(order_planner.
        # plan_order参照)であり、通常のギャップアップでもこれを超えることがある
        # (値幅制限そのものには達していないが、費用込みRRが最低基準を割る大きさの
        # ギャップ)。指示書3章「通常想定のストップ約定と、ギャップ・売却不能による
        # 超過損失を区別する」対応として、このような異例のギャップは見送る
        # (実際の約定価格が想定より不利な場合に無理に取引を成立させない)。
        return ReservedOrderFillDecision(False, None, "gap_up_exceeds_rr_acceptable_max_buy_price")
    return ReservedOrderFillDecision(True, actual_entry_price, "filled",
                                      stop_price_jpy=stop_price_jpy, target_price_jpy=target_price_jpy,
                                      shares=shares,
                                      fractional_entitlement_remainder=fractional_entitlement_remainder)


def resolve_intraday_exit(trade, bar_raw_today: dict, prior_bar_raw: dict | None,
                           *, holding_sessions_after_increment: int, max_holding_sessions: int) -> FillDecision:
    if is_unfillable_sell(bar_raw_today, prior_bar_raw):
        return FillDecision(False, None, "limit_lock_cannot_sell")
    exit_result = em.resolve_same_bar_exit(bar_raw_today, trade.stop_price, trade.target_price)
    if exit_result.exit_reason != "none":
        return FillDecision(True, exit_result.exit_price, exit_result.exit_reason)
    if holding_sessions_after_increment >= max_holding_sessions:
        return FillDecision(True, exit_result.exit_price, "time_exit")
    return FillDecision(False, None, "none")
