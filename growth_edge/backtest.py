"""バックテスト・エンジン(指示書7章)。

複数銘柄のシグナルを日付順にマージし、共有の口座資金(equity)・最大同時保有2銘柄・
合計予定リスク4%などの資金管理制約(risk_manager.py)の下でシミュレーションする。

未来情報の混入を避けるため、シグナルはN日目の終値で判定し、約定はN+1日目の始値
(スリッページ込み)とする。保有期間は最大5営業日(指示書6章)で、それまでに損切り・
利確に達しなければ5日目の終値で強制手仕舞いする。同一日内で利確・損切りの両方に
達した場合はexecution_model.resolve_same_bar_exitにより保守的(損切り優先)に評価する。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as date_cls

import execution_model as em
import risk_manager as rm

# Ver.9.0追加監査指示書2章「リスク停止と保有数制限の分離」対応。発注・決済が
# 行われなかった理由を6分類のいずれかに正規化する(RISK_HALT/CAPACITY_FULL/
# INSUFFICIENT_FUNDS/DATA_INVALID/EXECUTION_BLOCKED/SIGNAL_REJECTED)。
# RISK_HALTのみ、その日全体の新規発注ループ自体をスキップする(halted_for_today/
# halted_after_gap)。他の5分類はいずれも個別候補ごとの判定であり、当日の残り候補や
# 翌日には影響しない。
REASON_CATEGORY: dict[str, str] = {
    "max_concurrent_positions_reached": "CAPACITY_FULL",
    "duplicate_code_already_open": "SIGNAL_REJECTED",
    "no_bar_for_entry_date": "DATA_INVALID",
    "no_prior_close_for_sizing": "DATA_INVALID",
    "locked_up_cannot_buy": "EXECUTION_BLOCKED",
    "limit_down_lock_cannot_sell": "EXECUTION_BLOCKED",
    "position_size_rounds_to_zero_lots": "INSUFFICIENT_FUNDS",
    "position_size_rounds_to_zero_lots_after_cost_buffer": "INSUFFICIENT_FUNDS",
    "total_planned_risk_exceeded": "INSUFFICIENT_FUNDS",
    "margin_capacity_exceeded": "INSUFFICIENT_FUNDS",
    "actual_open_exceeds_preopen_max_buy_price": "EXECUTION_BLOCKED",
    "window_end_not_realized_mark_to_market_only": "EXECUTION_BLOCKED",
}


@dataclass
class Trade:
    code: str
    signal_date: str
    entry_date: str
    entry_price: float
    stop_price: float
    target_price: float
    shares: int
    planned_risk_jpy: float
    exit_date: str | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    holding_sessions: int = 0
    pnl_jpy: float | None = None
    r_multiple: float | None = None
    fees_jpy: float = 0.0
    atr_at_entry: float | None = None


@dataclass
class BacktestResult:
    trades: list[Trade]
    equity_curve: list[dict]  # [{"date": ..., "equity_jpy": ...}]
    halts: list[dict] = field(default_factory=list)
    # 指示書P0「期末未決済建玉は時価評価するが、実現損益・PF・勝率・実現RRに算入しない」対応。
    # ウィンドウ末尾でまだ戦略の決済条件(損切り・利確・時間切れ)に達していない建玉は、
    # ここに分離して記録する(compute_metricsが読むtradesには含めない)。時価評価そのものは
    # equity_curveの最終日分に既に反映されている(⑤のmark-to-market)ため失われない。
    unsettled_trades: list[Trade] = field(default_factory=list)
    # Ver.9.0追加監査指示書1章「DD停止解除条件の再設計」対応。DD_POLICY_COMPARISON_REPORT.md
    # で使う、DD理由での新規発注停止の発動回数・解除回数・停止日数(dd_release_policyに依存)。
    dd_release_policy: str = "none"
    dd_halt_trigger_count: int = 0
    dd_halt_resume_count: int = 0
    dd_halt_days: int = 0


def _iso_week_key(iso_date: str) -> str:
    y, w, _ = date_cls.fromisoformat(iso_date).isocalendar()
    return f"{y}-W{w:02d}"


def run_backtest(
    signals: list,  # BreakoutSignal等、.date/.code/.entry_price/.stop_price を持つもの
    bars_by_code: dict[str, list[dict]],
    *,
    risk_cfg: rm.RiskConfig,
    exec_cfg: em.ExecutionConfig | None = None,
    max_holding_sessions: int = 5,
    reward_multiple: float | None = None,
    trailing_atr_multiple: float | None = None,
    close_open_positions_at_end: bool = True,
    audit_log: list[dict] | None = None,
    run_id: str = "default",
    legacy_lookahead_sizing: bool = False,
    legacy_window_end_settles_pnl: bool = False,
    legacy_capacity_risk_conflation: bool = False,
    legacy_same_open_settlement_funds_available: bool = False,
    legacy_preopen_cost_and_price_cap: bool = False,
    dd_release_policy: str = "none",
) -> BacktestResult:
    """audit_logにリストを渡すと、各意思決定・発注・約定・未約定の記録を追記する
    (Ver.9.0監査指示書2章)。判定ロジック自体は一切変更しない、純粋な観測用の
    副作用(追記のみ)。audit_log=None(既定)なら既存呼び出し元の挙動は変わらない。

    legacy_*引数(いずれも既定False=現在の修正済み挙動)はVer.9.0追加監査指示書
    「満席とDD停止の分離だけを適用した中間結果」の単独影響測定のために用意した。
    3つ全てをTrueにすると、本ラウンドのP0/P1修正を一切適用していない旧実装と
    完全に一致する(STRATEGY_BEFORE_AFTER_COMPARISON.md参照)。将来の本番運用コードで
    Trueを指定することは想定していない(測定目的専用)。
      legacy_lookahead_sizing: 新規発注の数量決定に、まだ観測できないはずの当日の
        実際の始値を使う(修正前の先読みバグを再現する)。
      legacy_window_end_settles_pnl: 期末未決済建玉を強制的に売却したことにし、
        確定損益・PF・勝率・実現RRに混入させる(修正前の挙動を再現する)。
      legacy_capacity_risk_conflation: 「満席」を本当のリスク停止と同一フラグで
        扱い、DD停止の解除条件(クールダウン)自体を無効化する(修正前の挙動を
        再現する。一度最大DDを超えると以後ずっと新規発注が止まる)。
      legacy_same_open_settlement_funds_available: Ver.9.0追加監査指示書3章の
        修正を適用せず、当日②のギャップ決済で生じた現金を当日③の新規発注の
        数量決定・予定リスク判定にそのまま使う(発注前には未確定だった資金を
        使っていた旧実装を再現する)。
      legacy_preopen_cost_and_price_cap: Ver.9.0追加監査指示書3章「寄付き発注の
        追加監査」の修正を適用せず、手数料・信用金利を予定リスクに含めず、
        寄付き前の買付上限価格による見送りも行わない旧実装を再現する。

    dd_release_policy(既定"none"): 満席とDD停止を分離した後(legacy_capacity_risk_
      conflation=Falseの場合のみ有効)、最大DD停止そのものをいつ解除するかという
      独立した資金管理方針(Ver.9.0追加監査指示書1章)。本人指示により"none"
      (自動解除しない)を正式な比較基準とする。他の値は研究目的の比較専用であり、
      本番運用での使用は想定しない:
        "none":      自動解除しない。最大DDに一度でも抵触したら、そのバックテスト
                     期間内は新規発注を再開しない(正式な比較基準)。
        "cooldown":  risk_cfg.drawdown_stop_cooldown_sessions営業日のクールダウン
                     後に自動解除する(研究用途専用)。
        "no_dd_stop": 最大DD停止そのものを適用しない(研究用途専用、資金管理上の
                     上限が無いことに相当するため実運用では用いない)。

    trailing_atr_multipleを指定すると、ストップをエントリー時ATR×倍数で追随させる
    (安値側にのみ引き上げる。指示書6章の「損切り幅の事後拡大禁止」を守り、縮める方向のみ)。

    Ver.8.4で日次の処理順序を指示書通りの6段階に厳密化した(実装監査で発見した
    「当日後刻の決済資金を当日寄付きの発注に使っていた」バグの修正):
      ① 前営業日終了時点の資産・建玉・シグナルを確定(このループに入った時点の状態)
      ② 当日の寄付きで既存建玉のギャップ対応(前日から持つ建玉のみ。始値がストップ/
         目標を飛び越えていれば始値で約定)
      ③ 寄付き時点で利用可能な資金(②までの確定損益を反映、③以降の損益は含まない)・
         信用余力による新規発注
      ④ 当日の値動きに基づく損切り・利確(②で生き残った既存建玉+③の新規建玉の両方を、
         当日バーの高値・安値で判定。新規建玉もエントリー当日に利確・損切りしうる)
      ⑤ 大引け時点の資産評価(mark-to-market)
      ⑥ 翌営業日向けシグナルは既に外部で生成済みのsignals_by_dateを使う
    """
    exec_cfg = exec_cfg or em.ExecutionConfig()

    bar_lookup: dict[str, dict[str, dict]] = {
        code: {b["date"]: b for b in bars} for code, bars in bars_by_code.items()
    }
    all_dates = sorted({d for bars in bars_by_code.values() for d in (b["date"] for b in bars)})

    signals_by_date: dict[str, list] = defaultdict(list)
    for sig in signals:
        signals_by_date[sig.date].append(sig)

    equity = risk_cfg.initial_capital_jpy  # 前営業日終了時点で確定している資産(①)
    peak_equity = equity
    open_positions: list[Trade] = []  # 前営業日終了時点で保有していた建玉(①)
    closed_trades: list[Trade] = []
    unsettled_trades: list[Trade] = []
    equity_curve: list[dict] = []
    halts: list[dict] = []
    realized_this_week = 0.0
    current_week_key = None
    halted_for_today = False  # 前日の大引け時点(⑤)で判定し、当日の新規発注(③)に適用する
    dd_cooldown_remaining = 0  # dd_release_policy="cooldown"時のクールダウン残営業日数
    dd_breached_yesterday = False  # "cooldown"方針でクールダウンの新規開始を「新たな」ブレイクのみに限定するための前日値
    dd_ever_breached = False  # dd_release_policy="none"方針での恒久停止フラグ(一度Trueになったら以後常にTrue)
    dd_block_active_prev = False  # DD理由での新規発注停止が前日時点で有効だったか(発動・解除の回数を数えるための前日値)
    dd_halt_trigger_count = 0  # DD理由での新規発注停止が「新たに」始まった回数
    dd_halt_resume_count = 0  # DD理由での新規発注停止が解除された回数
    dd_halt_days = 0  # DD理由での新規発注停止が有効だった営業日数の合計

    last_known_close: dict[str, float] = {}  # 欠損日の評価額を直近有効価格で維持する(指示書対応)

    def _log(event: str, *, date: str, code: str | None = None, **fields) -> None:
        if audit_log is not None:
            reason = fields.get("unfilled_reason")
            category = REASON_CATEGORY.get(reason) if reason else None
            audit_log.append({"run_id": run_id, "date": date, "code": code, "event": event,
                               "category": category, **fields})

    def _calendar_days_held(entry_date: str, exit_date: str) -> int:
        # 信用金利は営業日数ではなく実際の経過日数(土日祝日を含む)で計算する(指示書対応)。
        days = (date_cls.fromisoformat(exit_date) - date_cls.fromisoformat(entry_date)).days
        return max(days, 1)

    def _close_trade(trade: Trade, exit_date: str, exit_price: float, exit_reason: str) -> float:
        sell_price = em.apply_slippage(exit_price, exec_cfg, "sell")
        notional_entry = trade.entry_price * trade.shares
        notional_exit = sell_price * trade.shares
        calendar_days = _calendar_days_held(trade.entry_date, exit_date)
        interest = (em.margin_interest(notional_entry, calendar_days, exec_cfg)
                    if risk_cfg.allow_margin else 0.0)
        fees = em.commission(notional_entry, exec_cfg) + em.commission(notional_exit, exec_cfg) + interest
        pnl = notional_exit - notional_entry - fees
        trade.exit_date, trade.exit_price, trade.exit_reason = exit_date, sell_price, exit_reason
        trade.pnl_jpy, trade.fees_jpy = pnl, fees
        trade.r_multiple = pnl / trade.planned_risk_jpy if trade.planned_risk_jpy else None
        closed_trades.append(trade)
        return pnl

    def _mark_unsettled(trade: Trade, as_of_date: str, valuation_price: float, exit_reason: str) -> float:
        # 指示書P0対応: ウィンドウ末尾でまだ戦略の決済条件に達していない建玉は、実際に
        # 売却したわけではないため、スリッページ・手数料・金利を適用した「決済」としては
        # 扱わない(時価評価のみ)。closed_tradesには入れず、equityも変更しない
        # (実現損益・PF・勝率・実現RRから除外。⑤のmark-to-market評価で既にequity_curveの
        # 最終日分に反映済みのため、総リターンの評価からは失われない)。
        trade.exit_date, trade.exit_price, trade.exit_reason = as_of_date, valuation_price, exit_reason
        pnl = (valuation_price - trade.entry_price) * trade.shares
        trade.pnl_jpy, trade.fees_jpy = pnl, 0.0
        trade.r_multiple = pnl / trade.planned_risk_jpy if trade.planned_risk_jpy else None
        unsettled_trades.append(trade)
        return pnl

    for i, date in enumerate(all_dates):
        week_key = _iso_week_key(date)
        if week_key != current_week_key:
            realized_this_week = 0.0
            current_week_key = week_key
        realized_today = 0.0
        prior_date = all_dates[i - 1] if i > 0 else None
        # Ver.9.0追加監査指示書3章「同一寄付きの決済資金を発注前の利用可能資金として
        # 扱わない」対応。新規発注の数量・予定損失は、当日②のギャップ決済が実際に
        # 成立するかどうかに関わらず発注前に確定していた前営業日終値時点のequityのみを
        # 使う(②の決済で生じた現金は③の数量決定には使わない)。一方、②のギャップ決済
        # で実際に建玉数が減ること自体(枠=capacity)は、同日③のopen_positions件数判定に
        # そのまま反映する(指示書追加2章シナリオ2、枠の空きは資金の額とは別の構造的事実)。
        equity_before_todays_settlement = equity

        # --- ①で持ち込んだ既存建玉のトレーリングストップを前日高値で確定(未来情報防止) ---
        for trade in open_positions:
            prior_bar = bar_lookup.get(trade.code, {}).get(prior_date) if prior_date else None
            if trailing_atr_multiple is not None and trade.atr_at_entry and prior_bar is not None:
                candidate_stop = float(prior_bar["high"]) - trade.atr_at_entry * trailing_atr_multiple
                trade.stop_price = max(trade.stop_price, candidate_stop)  # 引き上げのみ

        # --- ② 当日の寄付きで既存建玉のギャップ対応 ---
        still_open: list[Trade] = []
        for trade in open_positions:
            bar = bar_lookup.get(trade.code, {}).get(date)
            if bar is None:
                still_open.append(trade)
                continue
            open_price = float(bar["open"])
            prior_bar_for_reset = bar_lookup.get(trade.code, {}).get(prior_date) if prior_date else None
            prior_close_for_trade = float(prior_bar_for_reset["close"]) if prior_bar_for_reset is not None else None

            if prior_close_for_trade is not None:
                reset_ratio = em.detect_price_reset_ratio(prior_close_for_trade, open_price)
                # 株式分割を価格変化だけで確定しない(指示書対応): 典型的な分割・併合比率に
                # 近い場合のみ分割等とみなす。一致しない極端な跳躍は分割と断定せず、
                # 通常の(異例に大きい)ギャップとして後続のストップ/目標判定に委ねる。
                if reset_ratio is not None and reset_ratio > 0 and em.is_plausible_split_ratio(reset_ratio):
                    trade.entry_price *= reset_ratio
                    trade.stop_price *= reset_ratio
                    trade.target_price *= reset_ratio
                    trade.shares = max(int(round(trade.shares / reset_ratio)), 1)

            gapped_through_stop = open_price <= trade.stop_price
            gapped_through_target = open_price >= trade.target_price

            # 寄付きのギャップ決済より前に約定可能性を判定する(指示書対応)。
            # ストップ安に張り付いて売却できない場合は決済しない(手仕舞いを見送り持ち越す)。
            # ストップ高に張り付いている場合は売却(利確)は可能なので妨げない。
            unfillable_sell = (
                gapped_through_stop and prior_close_for_trade is not None
                and em.is_suspected_limit_lock(bar, prior_close_for_trade)
            )

            if (gapped_through_stop or gapped_through_target) and not unfillable_sell:
                trade.holding_sessions += 1
                exit_reason = "stop" if gapped_through_stop else "target"
                pnl = _close_trade(trade, date, open_price, exit_reason)
                equity += pnl
                realized_today += pnl
                realized_this_week += pnl
                _log("exit_filled_gap", date=date, code=trade.code, decision_time="prior_session_close",
                     order_time=f"{date}_open", fill_time=f"{date}_open", order_type=f"gap_{exit_reason}",
                     shares=trade.shares, exit_price=trade.exit_price, pnl_jpy=pnl, unfilled_reason=None)
            else:
                if gapped_through_stop and unfillable_sell:
                    _log("exit_unfilled_limit_lock", date=date, code=trade.code,
                         decision_time="prior_session_close", order_time=f"{date}_open", fill_time=None,
                         order_type="gap_stop", shares=trade.shares, exit_price=None, pnl_jpy=None,
                         unfilled_reason="limit_down_lock_cannot_sell")
                still_open.append(trade)
        open_positions = still_open

        # --- ②': 寄付きで日次・週次損失制限に既に達した場合、新規発注(③)を停止する ---
        # (指示書「寄付きで日次、週次損失制限に達した場合は新規発注を停止する」対応。
        # halted_for_todayは前日大引け時点の判定であり、当日②のギャップ決済で生じた
        # 新たな損失は反映していないため、ここで改めて判定する。
        # 指示書P1/追加指示書2章対応: ここでは資金管理上の本当のリスク停止
        # (daily_or_weekly_loss_halt、時限的)+DDクールダウンのみを見る。単に同時保有
        # 上限に達している(capacity_full)・合計予定リスク超過(insufficient_funds)
        # だけなら、当日②のギャップ決済で枠や余力が空いた可能性があるため、新規発注の
        # 判断自体は③側の個別候補ループに委ねる(そちらでも都度len(open_positions)・
        # total_planned_riskを見て拒否するので、安全性は変わらない)。
        intraday_state = rm.PortfolioState(
            equity_jpy=equity, peak_equity_jpy=peak_equity,
            realized_pnl_today_jpy=realized_today, realized_pnl_this_week_jpy=realized_this_week,
            open_positions=len(open_positions),
            open_planned_risk_jpy=sum(t.planned_risk_jpy for t in open_positions),
        )
        intraday_halt = rm.check_trading_halt(intraday_state, risk_cfg)
        if legacy_capacity_risk_conflation:
            halted_after_gap = intraday_halt.halted  # 旧実装: 満席も区別せず持ち越す
        else:
            # 自己点検で発見した既知の軽微な非対称性(未修正、次ラウンドへ引き継ぎ):
            # このintraday再判定はdd_cooldown_remaining(="cooldown"方針専用の変数、
            # 他の方針では常に0)のみを見ており、当日②のギャップ決済そのもので
            # 新たに最大DD基準を超えた場合、その日のうちは③の新規発注を止めず、
            # 翌日の⑤判定から停止が始まる(1日遅れる)。「intraday_halt.
            # drawdown_halt_active」を直接ORすれば同日から止められるが、
            # "cooldown"方針ではクールダウン終了後も等価的にDDが基準を超えたまま
            # (equityが回復していない)ことが多く、それをそのままORすると
            # クールダウンによる解除そのものが機能しなくなる(回帰テストで確認済み、
            # 単純な修正では解決しない)。正式方針("none")はこの非対称性の影響が
            # 相対的に小さい(どのみち恒久停止のため)。DECISION_LOG.md参照。
            halted_after_gap = intraday_halt.daily_or_weekly_loss_halt or dd_cooldown_remaining > 0

        day_entries_skipped = (halted_for_today or halted_after_gap) and prior_date is not None
        if day_entries_skipped:
            # Ver.9.0追加監査指示書3章「DD停止前後のシグナル数...を記録する」対応。
            # 正式な口座(系列A)が停止している日に、もし停止していなければ③の
            # 候補ループに入ったはずのシグナル数を記録する(仮想的な取引機会の件数
            # のみ。仮想的な約定・損益は計算せず、実際の確定損益には一切混入させない)。
            # この件数自体がdd_release_policy="no_dd_stop"(系列B、研究用途)での
            # 実際の約定試行数の上限に相当する。
            shadow_signal_count = len(signals_by_date.get(prior_date, []))
            _log("day_entries_skipped", date=date, code=None, category="RISK_HALT",
                 halted_for_today=halted_for_today, halted_after_gap=halted_after_gap,
                 shadow_signal_count=shadow_signal_count,
                 reasons="; ".join(intraday_halt.reasons) if intraday_halt.reasons else None)

        # --- ③ 寄付き時点で利用可能な資金・信用余力による新規発注(②までのequityのみ使う) ---
        if not halted_for_today and not halted_after_gap and prior_date is not None:
            # 含み損益を信用余力とリスク計算に反映する(指示書対応): 既存建玉を
            # 寄付き時点の始値で評価した未実現損益を加味した資金で新規発注を判断する
            # (確定していない④以降の損益は含めない。寄付き時点で既に分かる範囲のみ)。
            unrealized_at_open = 0.0
            for t in open_positions:
                bar_open_only = bar_lookup.get(t.code, {}).get(date)
                if bar_open_only is not None:
                    unrealized_at_open += (float(bar_open_only["open"]) - t.entry_price) * t.shares
            # legacy_same_open_settlement_funds_available=True(単独影響測定専用)の場合のみ、
            # 当日②のギャップ決済で生じた現金(equity、既にpnl加算済み)を使う旧実装を再現する。
            base_equity_for_sizing = (
                equity if legacy_same_open_settlement_funds_available
                else equity_before_todays_settlement
            )
            equity_for_sizing = base_equity_for_sizing + unrealized_at_open
            # 第2回独立監査準備指示1章対応。SBI証券公式ページ(確認日2026-12-08、
            # risk_manager.pyのコメント参照)は、信用建余力の計算において保有建玉の
            # 評価損益合計を「マイナス(損)の場合のみ差し引き、プラス(益)の場合は
            # ゼロとして計算する」と明記している。equity_for_sizing(リスク予算の
            # サイジング用、2%ルール等の内部基準)は評価損益を対称に加算する既存設計の
            # ままとし(こちらはブローカーの規則ではなく本戦略自身の内部リスク管理
            # パラメータ)、信用余力(ブローカー規則そのもの)の判定にのみ、評価益を
            # ゼロとして扱う非対称な基準を別途適用する。
            margin_buying_power_base = base_equity_for_sizing + min(unrealized_at_open, 0.0)

            open_notional = sum(t.entry_price * t.shares for t in open_positions)
            open_codes = {t.code for t in open_positions}
            total_planned_risk = sum(t.planned_risk_jpy for t in open_positions)
            # Ver.9.0追加監査指示書「発注前に確定した...発注順序」対応。従来は
            # signals_by_date[date]の格納順(=呼び出し元がbars_by_code等を列挙した順、
            # キャッシュの読み込み順序に依存する再現可能だが無意味な順序)をそのまま
            # 使っていた。銘柄コード昇順という中立的な(成績を良くする方向を選んでいない)
            # タイブレークを明示的に採用し、発注前に確定可能な基準であることを保証する。
            # シグナルの強さ等による優先順位付けの業務要件は指示書で specifiedされていない
            # ため、ここでは中立な既定のみを置く(NEXT_ACTIONS.md参照)。
            ranked_signals_today = sorted(signals_by_date.get(prior_date, []), key=lambda s: s.code)
            for rank, sig in enumerate(ranked_signals_today, start=1):
                if len(open_positions) >= risk_cfg.max_concurrent_positions:
                    # 指示書2章「全候補...棄却理由」: breakで評価を打ち切っても、
                    # 当日の残り候補を「未評価」のまま台帳から欠落させない
                    # (満席に達した事実は以降の全候補に等しく適用されるため、
                    # 判定ロジック自体は変えずログだけ残す)。
                    for later_rank, later_sig in enumerate(
                            ranked_signals_today[rank - 1:], start=rank):
                        _log("signal_rejected", date=date, code=later_sig.code, decision_time=prior_date,
                             order_time=None, fill_time=None, order_type=None, rank_in_day=later_rank,
                             shares=None, buying_power_jpy=equity_for_sizing,
                             unfilled_reason="max_concurrent_positions_reached")
                    break
                if sig.code in open_codes:
                    _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                         order_time=None, fill_time=None, order_type=None, rank_in_day=rank,
                         shares=None, buying_power_jpy=equity_for_sizing,
                         unfilled_reason="duplicate_code_already_open")
                    continue  # 同一銘柄の重複建玉を防止
                bar_today = bar_lookup.get(sig.code, {}).get(date)
                if bar_today is None:
                    _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                         order_time=None, fill_time=None, order_type=None, rank_in_day=rank,
                         shares=None, buying_power_jpy=equity_for_sizing,
                         unfilled_reason="no_bar_for_entry_date")
                    continue

                prior_bar_for_sig = bar_lookup.get(sig.code, {}).get(prior_date)
                if prior_bar_for_sig is not None and em.is_locked_at_limit(
                        bar_today, float(prior_bar_for_sig["close"]), direction="up"):
                    _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                         order_time=f"{date}_open", fill_time=None, order_type="market_buy", rank_in_day=rank,
                         shares=None, buying_power_jpy=equity_for_sizing,
                         unfilled_reason="locked_up_cannot_buy")
                    continue  # ストップ高に張り付いて買えない場合は新規約定させない(指示書対応)

                actual_entry_price = em.apply_slippage(float(bar_today["open"]), exec_cfg, "buy")
                if prior_bar_for_sig is None and not legacy_lookahead_sizing:
                    _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                         order_time=None, fill_time=None, order_type=None, rank_in_day=rank,
                         shares=None, buying_power_jpy=equity_for_sizing,
                         unfilled_reason="no_prior_close_for_sizing")
                    continue

                # 指示書P0「寄付き発注時の先読み排除/発注数量決定と約定時刻の整合」対応。
                # 寄付き前発注型は前営業日終値(発注前に確定済み)を数量・目標値決定の
                # 基準価格(planning_price)とし、当日の実際の始値は未知として扱う。
                # 実際の約定価格(actual_entry_price、当日始値+スリッページ)は数量決定には
                # 使わず、約定後の損益計算にのみ使う(数量=plan.shares、目標値も
                # planning_price基準のまま固定。ストップ価格のみ元々シグナルの絶対値)。
                # legacy_lookahead_sizing=True(単独影響測定専用)の場合のみ、修正前の
                # 先読みバグ(当日の実際の始値を数量決定に使う)を再現する。
                planning_price = float(prior_bar_for_sig["close"]) if prior_bar_for_sig is not None else None
                sizing_price = actual_entry_price if legacy_lookahead_sizing else planning_price
                plan = rm.size_position(equity_for_sizing, sizing_price, sig.stop_price, risk_cfg, reward_multiple)
                if plan.shares <= 0:
                    _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                         order_time=f"{date}_open", fill_time=None, order_type="market_buy", rank_in_day=rank,
                         shares=0, buying_power_jpy=equity_for_sizing,
                         unfilled_reason="position_size_rounds_to_zero_lots")
                    continue

                # Ver.9.0追加監査指示書3章「寄付き発注の追加監査」対応。寄付き前に確定
                # している情報(前日終値・手数料率・信用金利率)のみを使い、(a)手数料・
                # 信用金利を含めても予定リスクが2%予算を超えないよう株数を切り下げ、
                # (b)その株数・ストップ価格から導かれる買付上限価格を超えた場合は見送る
                # (前日終値で株数を決めるだけでは翌朝のギャップで予定リスクを超過しうる
                # という指摘への対応。スリッページは既にactual_entry_priceに反映済み)。
                if not legacy_preopen_cost_and_price_cap:
                    max_risk_budget_jpy = equity_for_sizing * risk_cfg.risk_per_trade_pct / 100
                    shares = plan.shares
                    while shares > 0:
                        notional_entry_est = sizing_price * shares
                        notional_exit_est = sig.stop_price * shares  # 最悪ケース(ストップ決済)を想定
                        est_margin_interest = (
                            em.margin_interest(notional_entry_est, 1, exec_cfg)
                            if risk_cfg.allow_margin else 0.0
                        )
                        est_cost_jpy = (em.commission(notional_entry_est, exec_cfg)
                                        + em.commission(notional_exit_est, exec_cfg) + est_margin_interest)
                        stop_distance = sizing_price - sig.stop_price
                        actual_risk_jpy = shares * stop_distance + est_cost_jpy
                        if actual_risk_jpy <= max_risk_budget_jpy:
                            break
                        shares -= risk_cfg.lot_size
                    if shares <= 0:
                        _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                             order_time=f"{date}_open", fill_time=None, order_type="market_buy", rank_in_day=rank,
                             shares=0, buying_power_jpy=equity_for_sizing,
                             unfilled_reason="position_size_rounds_to_zero_lots_after_cost_buffer")
                        continue
                    if shares != plan.shares:
                        plan.shares = shares
                        plan.planned_risk_jpy = shares * stop_distance
                    max_buy_price = sig.stop_price + (max_risk_budget_jpy - est_cost_jpy) / plan.shares
                    if actual_entry_price > max_buy_price:
                        _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                             order_time=f"{date}_open", fill_time=None, order_type="market_buy", rank_in_day=rank,
                             shares=plan.shares, buying_power_jpy=equity_for_sizing,
                             max_buy_price_jpy=max_buy_price, actual_open_price_jpy=actual_entry_price,
                             unfilled_reason="actual_open_exceeds_preopen_max_buy_price")
                        continue  # 寄付き前に確定した上限価格を超えるギャップアップは見送る

                if (total_planned_risk + plan.planned_risk_jpy) > equity_for_sizing * risk_cfg.max_total_planned_risk_pct / 100:
                    _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                         order_time=f"{date}_open", fill_time=None, order_type="market_buy", rank_in_day=rank,
                         shares=plan.shares, buying_power_jpy=equity_for_sizing,
                         unfilled_reason="total_planned_risk_exceeded")
                    continue  # 合計予定リスク4%超過を防止
                new_notional = actual_entry_price * plan.shares
                # 第2回独立監査準備指示1章対応。allow_margin=False(現物、信用口座区分が
                # 不明または現物のみでの検証)の場合は倍率1.0(レバレッジ無し)を使う。
                # margin_multiple自体は「本人の信用口座区分が不明な場合は断定しない」
                # 制約により、通常信用の理論倍率1/0.31のみを表し、はじめて信用(倍率1.0、
                # 現物と事実上同じ)はallow_margin=Falseの実行で別途検証する。
                effective_margin_multiple = risk_cfg.margin_multiple if risk_cfg.allow_margin else 1.0
                margin_capacity_exceeded = (
                    (open_notional + new_notional) > margin_buying_power_base * effective_margin_multiple
                )
                # 最低委託保証金30万円を下回る場合、新規建は一切できない(SBI証券公式
                # ページ)。信用取引(allow_margin=True)のみに適用する規則であり、現物には
                # 適用しない。
                margin_floor_breached = (
                    risk_cfg.allow_margin and margin_buying_power_base < risk_cfg.margin_minimum_deposit_jpy
                )
                # 1回の新規建の上限(SBI証券公式ページ、原則1億円)。信用・現物いずれにも
                # 単一注文の上限として適用する。
                single_order_cap_exceeded = new_notional > risk_cfg.margin_max_single_order_jpy
                if margin_capacity_exceeded or margin_floor_breached or single_order_cap_exceeded:
                    if margin_floor_breached:
                        reason = "margin_minimum_deposit_breached"
                    elif single_order_cap_exceeded:
                        reason = "margin_single_order_cap_exceeded"
                    else:
                        reason = "margin_capacity_exceeded"
                    _log("signal_rejected", date=date, code=sig.code, decision_time=prior_date,
                         order_time=f"{date}_open", fill_time=None, order_type="market_buy", rank_in_day=rank,
                         shares=plan.shares, buying_power_jpy=margin_buying_power_base,
                         unfilled_reason=reason)
                    continue  # 信用余力超過を防止(約定不能として見送る。約定時点で判明する実際の
                              # 発注金額(actual_entry_price基準)で判定するため、数量決定自体とは別)
                open_notional += new_notional
                total_planned_risk += plan.planned_risk_jpy
                open_codes.add(sig.code)
                new_trade = Trade(
                    code=sig.code, signal_date=sig.date, entry_date=date,
                    entry_price=actual_entry_price, stop_price=sig.stop_price,
                    target_price=plan.risk_reward_target_price, shares=plan.shares,
                    planned_risk_jpy=plan.planned_risk_jpy,
                    atr_at_entry=getattr(sig, "atr_at_entry", None),
                )
                open_positions.append(new_trade)
                _log("entry_filled", date=date, code=sig.code, decision_time=prior_date,
                     order_time=f"{date}_open", fill_time=f"{date}_open", order_type="market_buy",
                     rank_in_day=rank, shares=plan.shares, buying_power_jpy=equity_for_sizing,
                     entry_price=actual_entry_price, planning_price=planning_price,
                     planned_risk_jpy=plan.planned_risk_jpy, unfilled_reason=None)

        # --- ④ 当日の値動きに基づく損切り・利確(②の生存者+③の新規建玉の両方) ---
        still_open = []
        for trade in open_positions:
            bar = bar_lookup.get(trade.code, {}).get(date)
            if bar is None:
                still_open.append(trade)
                continue
            trade.holding_sessions += 1
            prior_bar = bar_lookup.get(trade.code, {}).get(prior_date) if prior_date else None

            limit_locked = (prior_bar is not None
                             and em.is_suspected_limit_lock(bar, float(prior_bar["close"])))
            if limit_locked:
                # ストップ安で約定不能と推定される日は手仕舞いせず持ち越す(指示書「約定不能」対応)。
                _log("exit_unfilled_limit_lock", date=date, code=trade.code, decision_time=date,
                     order_time=date, fill_time=None, order_type="stop_or_target", shares=trade.shares,
                     exit_price=None, pnl_jpy=None, unfilled_reason="limit_down_lock_cannot_sell")
                still_open.append(trade)
                continue

            exit_result = em.resolve_same_bar_exit(
                bar, trade.stop_price, trade.target_price,
                prior_close=float(prior_bar["close"]) if prior_bar is not None else None)
            forced_exit = exit_result.exit_reason == "none" and trade.holding_sessions >= max_holding_sessions
            if exit_result.exit_reason != "none" or forced_exit:
                exit_reason = exit_result.exit_reason if exit_result.exit_reason != "none" else "time_exit"
                pnl = _close_trade(trade, date, exit_result.exit_price, exit_reason)
                equity += pnl
                realized_today += pnl
                realized_this_week += pnl
                _log("exit_filled_intraday", date=date, code=trade.code, decision_time=date,
                     order_time=date, fill_time=date, order_type=exit_reason, shares=trade.shares,
                     exit_price=trade.exit_price, pnl_jpy=pnl, unfilled_reason=None)
            else:
                still_open.append(trade)
        open_positions = still_open

        # --- ⑤ 大引け時点のmark-to-market評価 ---
        # 欠損日(その銘柄のバーが無い日)は直近有効価格を維持する(指示書対応。
        # 価格が無い=損益ゼロと誤って評価しない)。
        mtm_equity = equity
        unrealized_total = 0.0
        for t in open_positions:
            bar_now = bar_lookup.get(t.code, {}).get(date)
            if bar_now is not None:
                last_known_close[t.code] = float(bar_now["close"])
            valuation_price = last_known_close.get(t.code)
            if valuation_price is None:
                continue
            unrealized_price_pnl = (valuation_price - t.entry_price) * t.shares
            entry_commission = em.commission(t.entry_price * t.shares, exec_cfg)
            unrealized_total += unrealized_price_pnl - entry_commission
            mtm_equity += unrealized_price_pnl - entry_commission
            _log("open_position_snapshot", date=date, code=t.code, entry_date=t.entry_date,
                 entry_price=t.entry_price, shares=t.shares, stop_price=t.stop_price,
                 target_price=t.target_price, valuation_price=valuation_price,
                 unrealized_pnl_jpy=unrealized_price_pnl - entry_commission,
                 holding_sessions=t.holding_sessions)

        peak_equity = max(peak_equity, mtm_equity)

        state = rm.PortfolioState(
            equity_jpy=mtm_equity, peak_equity_jpy=peak_equity,
            realized_pnl_today_jpy=realized_today, realized_pnl_this_week_jpy=realized_this_week,
            open_positions=len(open_positions),
            open_planned_risk_jpy=sum(t.planned_risk_jpy for t in open_positions),
        )
        halt = rm.check_trading_halt(state, risk_cfg)
        if legacy_capacity_risk_conflation:
            # 旧実装: 満席も本当のリスク停止も区別せず、解除条件(クールダウン)も存在しない。
            in_dd_cooldown = False
            if halt.halted:
                halts.append({"date": date, "reasons": halt.reasons})
            halted_for_today = halt.halted
        else:
            # Ver.9.0追加監査指示書1章「DD停止解除条件の再設計」対応: dd_release_policy
            # ("none"/"cooldown"/"no_dd_stop")によって、最大DD停止をいつ解除するかが
            # 変わる。"none"(自動解除しない)が正式な比較基準、他は研究用途専用。
            if dd_release_policy == "no_dd_stop":
                # 研究用途専用: 最大DD停止そのものを適用しない。
                dd_block_active = False
            elif dd_release_policy == "cooldown":
                # 研究用途専用: クールダウンを開始するのは「新たに」しきい値を超えた日
                # (前日は超えていなかった)に限定する。新規発注を止めている間はequity
                # 自体が動かないため、「まだ超えたままか」を毎日見てクールダウンを
                # 再始動すると、一度も解除されない。前日比で新規にブレイクした場合のみ、
                # risk_cfg.drawdown_stop_cooldown_sessions営業日のクールダウンを(再)設定する。
                new_dd_breach = halt.drawdown_halt_active and not dd_breached_yesterday
                if new_dd_breach:
                    dd_cooldown_remaining = risk_cfg.drawdown_stop_cooldown_sessions
                dd_breached_yesterday = halt.drawdown_halt_active
                dd_block_active = dd_cooldown_remaining > 0
                if dd_cooldown_remaining > 0:
                    dd_cooldown_remaining -= 1
            else:  # "none"(正式な比較基準): 自動解除しない。一度でも超えたら恒久的に停止する。
                if halt.drawdown_halt_active:
                    dd_ever_breached = True
                dd_block_active = dd_ever_breached

            if dd_block_active and not dd_block_active_prev:
                dd_halt_trigger_count += 1
            if dd_block_active_prev and not dd_block_active:
                dd_halt_resume_count += 1
            if dd_block_active:
                dd_halt_days += 1
            dd_block_active_prev = dd_block_active

            if halt.halted or dd_block_active:
                halts.append({"date": date, "reasons": halt.reasons,
                              "daily_or_weekly_loss_halt": halt.daily_or_weekly_loss_halt,
                              "capacity_full": halt.capacity_full,
                              "insufficient_funds": halt.insufficient_funds,
                              "dd_release_policy": dd_release_policy,
                              "dd_block_active": dd_block_active,
                              "drawdown_cooldown_sessions_remaining": dd_cooldown_remaining})
            # Ver.9.0追加監査指示書2章対応: 翌営業日(③)に引き継ぐのは資金管理上の
            # 本当のリスク停止のうち、自然に時限で解消する日次/週次損失
            # (daily_or_weekly_loss_halt)と、dd_release_policyによるDD停止状態
            # (dd_block_active)のみ。単なる満席(capacity_full)・合計予定リスク超過
            # (insufficient_funds)はいずれも翌日の③側ループが都度自分で判定するので
            # 持ち越す必要が無い(持ち越すと、翌日の寄付きギャップ決済で枠や余力が
            # 空いてもブロックされ続けるという不要な取引数の抑制になる)。
            halted_for_today = halt.daily_or_weekly_loss_halt or dd_block_active

        drawdown_pct = ((peak_equity - mtm_equity) / peak_equity * 100) if peak_equity > 0 else 0.0
        _log("daily_equity", date=date, code=None, realized_equity_jpy=equity,
             unrealized_pnl_jpy=unrealized_total, mark_to_market_equity_jpy=mtm_equity,
             open_positions=len(open_positions), peak_equity_jpy=peak_equity,
             drawdown_pct=drawdown_pct, halted=halt.halted,
             halt_reasons="; ".join(halt.reasons) if halt.reasons else None)

        equity_curve.append({
            "date": date, "equity_jpy": equity, "mark_to_market_equity_jpy": mtm_equity,
            "open_positions": len(open_positions), "peak_equity_jpy": peak_equity,
            "drawdown_pct": drawdown_pct,
        })

    # --- ウィンドウ末尾の未決済建玉を消失させない(指示書「境界処理」対応) ---
    # 指示書P0「期末未決済建玉は時価評価するが、実現損益・PF・勝率・実現RRに算入しない」
    # 対応: まだ戦略自体の決済条件(損切り・利確・時間切れ)に達していない建玉を、ここで
    # 強制的に「売却した」と見なして実現損益に加えることはしない(以前のVer.8.9まではこれを
    # 行っていたが、バックテストの期間境界という技術的な都合による評価であり、戦略の実際の
    # 判断による決済ではないため、トレード統計を歪める)。_mark_unsettledで時価評価のみを
    # 記録し、unsettled_tradesに分離する(equity・equity_curveは変更しない。⑤のmark-to-market
    # で既に最終日分のequity_curveに反映済み)。約定不能(ストップ安張り付き)かどうかの区別は
    # 監査ログ上の理由分けとしてのみ残す("window_end_mark_to_market" / "window_end_unfillable_estimate")。
    if close_open_positions_at_end and open_positions and all_dates:
        last_date = all_dates[-1]
        second_last_date = all_dates[-2] if len(all_dates) >= 2 else None
        for trade in open_positions:
            bar_last = bar_lookup.get(trade.code, {}).get(last_date)
            if bar_last is not None:
                last_known_close[trade.code] = float(bar_last["close"])
            valuation_price = last_known_close.get(trade.code)
            if valuation_price is None:
                continue

            prior_close_for_last = None
            if bar_last is not None and second_last_date is not None:
                prior_bar_last = bar_lookup.get(trade.code, {}).get(second_last_date)
                if prior_bar_last is not None:
                    prior_close_for_last = float(prior_bar_last["close"])
            unfillable = (bar_last is not None and prior_close_for_last is not None
                          and em.is_suspected_limit_lock(bar_last, prior_close_for_last))
            exit_reason = "window_end_unfillable_estimate" if unfillable else "window_end_mark_to_market"

            if legacy_window_end_settles_pnl:
                # 旧実装: 期末未決済建玉を強制的に「売却した」ことにし、確定損益・PF・
                # 勝率・実現RRに混入させる(単独影響測定専用、本番運用では使わない)。
                pnl = _close_trade(trade, last_date, valuation_price, exit_reason)
                equity += pnl
                if equity_curve:
                    equity_curve[-1]["equity_jpy"] = equity
                    equity_curve[-1]["mark_to_market_equity_jpy"] = equity
                    equity_curve[-1]["open_positions"] = 0
                _log("exit_" + exit_reason, date=last_date, code=trade.code, decision_time=last_date,
                     order_time=last_date, fill_time=None if unfillable else last_date,
                     order_type=exit_reason, shares=trade.shares, exit_price=trade.exit_price,
                     pnl_jpy=pnl, unfilled_reason="window_end_no_further_bars" if unfillable else None)
            else:
                pnl = _mark_unsettled(trade, last_date, valuation_price, exit_reason)
                _log("exit_" + exit_reason, date=last_date, code=trade.code, decision_time=last_date,
                     order_time=last_date, fill_time=None, order_type=exit_reason, shares=trade.shares,
                     exit_price=trade.exit_price, pnl_jpy=pnl,
                     unfilled_reason="window_end_not_realized_mark_to_market_only")

    return BacktestResult(trades=closed_trades, unsettled_trades=unsettled_trades,
                           equity_curve=equity_curve, halts=halts,
                           dd_release_policy=dd_release_policy,
                           dd_halt_trigger_count=dd_halt_trigger_count,
                           dd_halt_resume_count=dd_halt_resume_count,
                           dd_halt_days=dd_halt_days)


def filter_signals_by_regime(signals: list, regime_by_date: dict[str, str],
                              allowed: tuple[str, ...] = ("bull",)) -> list:
    """指示書7章「地合いフィルタあり・なしの比較」用。regime_by_dateは
    technicals.market_regime_by_dateの出力(日経平均・東証グロース250指数等)。
    日付が無い場合は通す(指数側のデータ欠損で機会的に除外しない)。
    """
    return [s for s in signals if regime_by_date.get(s.date, "unknown") in allowed or
            regime_by_date.get(s.date, "unknown") == "unknown"]


def filter_signals_by_dow_trend(signals: list, bars_by_code: dict[str, list[dict]],
                                 allowed: tuple[str, ...] = ("uptrend",)) -> list:
    """ダウ理論(technicals.dow_trend)の追加効果を個別に検証するためのフィルタ
    (指示書7章)。各銘柄のシグナル日時点までのバーでdow_trendを評価する
    (シグナル日以降のバーは使わない。未来情報混入防止)。
    """
    import technicals as tech

    out = []
    for sig in signals:
        bars = bars_by_code.get(sig.code)
        if not bars:
            continue
        dates = [b["date"] for b in bars]
        try:
            idx = dates.index(sig.date)
        except ValueError:
            continue
        trend = tech.dow_trend(bars[:idx + 1])
        if trend in allowed:
            out.append(sig)
    return out


def split_train_test_by_date(all_dates: list[str], train_fraction: float = 0.7) -> tuple[str, str, str]:
    """日付リストを学習期間と最終評価期間に分割する分割点を返す。
    (train_start, split_date, test_end) — [train_start, split_date) が学習期間、
    [split_date, test_end] が最終評価期間(ホールドアウト)。
    """
    if not all_dates:
        raise ValueError("empty date range")
    idx = int(len(all_dates) * train_fraction)
    idx = min(max(idx, 1), len(all_dates) - 1)
    return all_dates[0], all_dates[idx], all_dates[-1]


def buy_and_hold_return_pct(bars_by_code: dict[str, list[dict]], *,
                             start_date: str | None = None, end_date: str | None = None) -> float | None:
    """ユニバース等分買い(各銘柄に同額配分)で単純保有した場合のリターン(指示書7章の比較対象)。"""
    returns = []
    for bars in bars_by_code.values():
        window = [b for b in bars if (start_date is None or b["date"] >= start_date)
                  and (end_date is None or b["date"] <= end_date)]
        if len(window) < 2:
            continue
        first_close, last_close = float(window[0]["close"]), float(window[-1]["close"])
        if first_close > 0:
            returns.append((last_close - first_close) / first_close * 100)
    return sum(returns) / len(returns) if returns else None


def max_drawdown_pct(equity_curve: list[dict]) -> float:
    """保有中の含み損益を反映したmark-to-market equityでドローダウンを計算する
    (実装監査で発見: 決済時の確定損益だけでは保有中の最大の振れを見逃す)。
    """
    peak = float("-inf")
    worst = 0.0
    for point in equity_curve:
        value = point.get("mark_to_market_equity_jpy", point["equity_jpy"])
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak * 100)
    return worst


def max_losing_streak(trades: list[Trade]) -> int:
    streak = worst = 0
    for t in sorted(trades, key=lambda t: t.exit_date or ""):
        if (t.pnl_jpy or 0) < 0:
            streak += 1
            worst = max(worst, streak)
        else:
            streak = 0
    return worst


def compute_metrics(trades: list[Trade], equity_curve: list[dict], *, initial_capital_jpy: float) -> dict:
    n = len(trades)
    if n == 0:
        return {
            "trade_count": 0, "win_rate_pct": None, "profit_factor": None,
            "expectancy_jpy": None, "realized_risk_reward": None, "avg_r_multiple": None,
            "max_drawdown_pct": max_drawdown_pct(equity_curve),
            "total_return_pct": 0.0, "max_losing_streak": 0,
            "avg_holding_sessions": None, "by_year": {}, "by_month": {},
        }

    wins = [t for t in trades if (t.pnl_jpy or 0) > 0]
    losses = [t for t in trades if (t.pnl_jpy or 0) <= 0]
    gross_profit = sum(t.pnl_jpy for t in wins)
    gross_loss = -sum(t.pnl_jpy for t in losses)
    final_equity = (equity_curve[-1].get("mark_to_market_equity_jpy", equity_curve[-1]["equity_jpy"])
                    if equity_curve else initial_capital_jpy)

    # 実現リスクリワード = 平均利益額 ÷ 平均損失額(絶対値)。勝率とは独立に
    # 「勝った時の大きさ vs 負けた時の大きさ」を見る、指示書6章のリスクリワードと
    # 同じ定義(目標値/ストップ値の比)の実績版。R倍数の単純平均(avg_r_multiple)は
    # 勝率の影響を含むため別の補助指標として扱う。
    avg_win = (gross_profit / len(wins)) if wins else None
    avg_loss = (gross_loss / len(losses)) if losses else None
    realized_risk_reward = (avg_win / avg_loss) if (avg_win is not None and avg_loss) else None

    r_multiples = [t.r_multiple for t in trades if t.r_multiple is not None]

    by_year: dict[str, list[Trade]] = defaultdict(list)
    by_month: dict[str, list[Trade]] = defaultdict(list)
    for t in trades:
        key_date = t.exit_date or t.entry_date
        by_year[key_date[:4]].append(t)
        by_month[key_date[:7]].append(t)

    def _bucket_stats(bucket: list[Trade]) -> dict:
        w = [t for t in bucket if (t.pnl_jpy or 0) > 0]
        return {
            "trade_count": len(bucket),
            "win_rate_pct": len(w) / len(bucket) * 100 if bucket else None,
            "total_pnl_jpy": sum(t.pnl_jpy or 0 for t in bucket),
        }

    return {
        "trade_count": n,
        "win_rate_pct": len(wins) / n * 100,
        "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else None,
        "expectancy_jpy": sum(t.pnl_jpy or 0 for t in trades) / n,
        "realized_risk_reward": realized_risk_reward,
        "avg_r_multiple": (sum(r_multiples) / len(r_multiples)) if r_multiples else None,
        "max_drawdown_pct": max_drawdown_pct(equity_curve),
        "total_return_pct": (final_equity - initial_capital_jpy) / initial_capital_jpy * 100,
        "max_losing_streak": max_losing_streak(trades),
        "avg_holding_sessions": sum(t.holding_sessions for t in trades) / n,
        "total_fees_jpy": sum(t.fees_jpy for t in trades),
        "by_year": {k: _bucket_stats(v) for k, v in sorted(by_year.items())},
        "by_month": {k: _bucket_stats(v) for k, v in sorted(by_month.items())},
    }
