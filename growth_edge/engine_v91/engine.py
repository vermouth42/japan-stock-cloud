"""オーケストレーター(Ver.9.1.1第3回独立監査前・必須検収指示1章対応)。

指示書1章「発注・約定処理の時系列を完全に分離」に対応し、1日あたりの処理を
以下の順序に変更した(旧Ver.9.1は②当日ギャップ決済→③新規発注の順で、③が
②の決済結果[枠の空き・資金]を当日中に流用できてしまっていた。指示書1章の
反例②「前日満席ならAの当日始値がどうでも同一寄付きでBを追加しない」に対応する
構造的修正):

  ① 前営業日終了時点の資産・建玉を不変スナップショットとして確定(フリーズ)。
     当日のいずれのバーもまだ読まない。
  ② フリーズした状態のみを基準に、発注候補を順位付けし、注文(数量・指値・
     予定リスク・資金・保有枠)を予約する(order_planner.rank_and_reserve_orders)。
     この時点でも当日のバーは一切読まない。
  ③ ここで初めて当日の価格情報を読み込む。既存建玉のギャップ決済(公式分割
     調整→ギャップ判定)と、②で確定した予約注文の約定解決を、同じ当日の情報
     から独立に処理する(どちらの結果も、もう一方の処理結果には影響しない。
     ②で予約されなかった注文が、③で生じた空き枠に遡って入り込むことは
     構造上発生しない)。
  ④ 当日の値動きに基づく損切り・利確(③の生存者+新規建玉)。
  ⑤ 大引け時点のmark-to-market評価・DD停止判定。
  ⑥ ウィンドウ末尾の未決済建玉の時価評価(確定損益には混入しない)。

旧エンジン(backtest.py)と異なり、legacy_*引数(単独影響測定用の意図的なバグ
再現スイッチ)は持たない(本エンジンの既定動作が常に修正済みの挙動である)。

指示書1章「当日の日次損失制限が、発注時刻より後に確定する当日自身のギャップ
決済結果を使って同日の新規発注を止めていた(Ver.9.1に残存)」への対応: 新規発注の
停止判定は、前営業日終了時点で既に確定しているhalted_for_todayのみを使う
(当日のギャップ決済がどれだけ大きな損失になっても、それを理由に同日の新規発注を
追加で止めることはしない。当日の損失の反映は翌営業日のhalted_for_today計算に
現れる)。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as date_cls

import execution_model as em
import risk_manager as rm

from . import execution_sim as ex
from . import order_planner as op
from . import portfolio_accounting as pa
from .portfolio_accounting import Trade
from .signal_engine import RawSignal


@dataclass
class EngineResult:
    trades: list[Trade]
    equity_curve: list[dict]
    unsettled_trades: list[Trade] = field(default_factory=list)
    isolated_trades: list[Trade] = field(default_factory=list)
    halts: list[dict] = field(default_factory=list)
    dd_release_policy: str = "none"
    dd_halt_trigger_count: int = 0
    dd_halt_resume_count: int = 0
    dd_halt_days: int = 0
    audit_log: list[dict] = field(default_factory=list)


def _iso_week_key(iso_date: str) -> str:
    y, w, _ = date_cls.fromisoformat(iso_date).isocalendar()
    return f"{y}-W{w:02d}"


def run_backtest_v91(
    signals: list[RawSignal],
    raw_bars_by_code: dict[str, list[dict]],
    *,
    risk_cfg: rm.RiskConfig,
    exec_cfg: em.ExecutionConfig | None = None,
    max_holding_sessions: int = 5,
    reward_multiple: float | None = None,
    dd_release_policy: str = "none",
    close_open_positions_at_end: bool = True,
    audit_log: list[dict] | None = None,
    date_sequence_override: list[str] | None = None,
    bar_lookup_override: dict[str, dict[str, dict]] | None = None,
) -> EngineResult:
    exec_cfg = exec_cfg or em.ExecutionConfig()
    # bar_lookup_overrideは指示書7章の日次ブロックブートストラップ専用の最適化。
    # 候補銘柄数が多いデータセットでは、{code: {date: bar}}の構築自体が無視できない
    # コストになるため、多数回の再実行(リサンプリング)で毎回再構築しない
    # (計算結果そのものには影響しない、reporting.run_daily_block_bootstrap_grid参照)。
    bar_lookup: dict[str, dict[str, dict]] = bar_lookup_override if bar_lookup_override is not None else {
        code: {b["date"]: b for b in bars} for code, bars in raw_bars_by_code.items()
    }
    # date_sequence_overrideは指示書7章の日次ブロックブートストラップ専用
    # (reporting.run_daily_block_bootstrap_grid参照)。実在の営業日の並び替え・
    # 重複抽出を許すが、各日の発注候補・バーはbar_lookup/signals_by_dateを
    # 実際の日付文字列で引くため、どの位置に出現しても常に同じ内容を参照する。
    all_dates = (date_sequence_override if date_sequence_override is not None
                 else sorted({d for bars in raw_bars_by_code.values() for d in (b["date"] for b in bars)}))

    signals_by_date: dict[str, list[RawSignal]] = defaultdict(list)
    for sig in signals:
        signals_by_date[sig.date].append(sig)

    equity = risk_cfg.initial_capital_jpy
    peak_equity = equity
    open_positions: list[Trade] = []
    closed_trades: list[Trade] = []
    unsettled_trades: list[Trade] = []
    isolated_trades: list[Trade] = []
    equity_curve: list[dict] = []
    halts: list[dict] = []
    realized_this_week = 0.0
    current_week_key = None
    halted_for_today = False
    dd_cooldown_remaining = 0
    dd_breached_yesterday = False
    dd_ever_breached = False
    dd_block_active_prev = False
    dd_halt_trigger_count = 0
    dd_halt_resume_count = 0
    dd_halt_days = 0
    last_known_close: dict[str, float] = {}

    def _log(event: str, *, date: str, code: str | None = None, **fields) -> None:
        if audit_log is not None:
            audit_log.append({"date": date, "code": code, "event": event, **fields})

    for i, date in enumerate(all_dates):
        week_key = _iso_week_key(date)
        if week_key != current_week_key:
            realized_this_week = 0.0
            current_week_key = week_key
        realized_today = 0.0
        prior_date = all_dates[i - 1] if i > 0 else None
        equity_before_todays_settlement = equity

        # --- ① 前営業日終了時点の資産・建玉スナップショットを確定(フリーズ) ---
        # ここではまだ当日のいずれのバーも読まない。open_positionsはこの時点では
        # 前日大引け時点の状態そのもの(前日の②③④⑤処理後、本日まだ何も適用していない)。
        frozen_open_positions = list(open_positions)

        # --- ② フリーズした状態のみを基準に発注候補を順位付け・予約する ---
        # halted_for_todayは前営業日終了時点(前回ループの⑤)で確定済みの値であり、
        # 当日のバーには一切依存しない。
        reserved_orders: list[op.ReservedOrder] = []
        if not halted_for_today and prior_date is not None:
            snapshot = op.compute_preopen_equity_snapshot(
                equity_before_todays_settlement, frozen_open_positions, prior_date, bar_lookup)
            ranked_signals_today = sorted(signals_by_date.get(prior_date, []), key=lambda s: s.code)
            reserved_orders = op.rank_and_reserve_orders(
                ranked_signals_today, frozen_open_positions, snapshot, risk_cfg, exec_cfg, prior_date,
                bar_lookup, max_holding_sessions=max_holding_sessions, reward_multiple=reward_multiple,
                log_fn=_log, date=date)
        elif halted_for_today and prior_date is not None:
            shadow_signal_count = len(signals_by_date.get(prior_date, []))
            _log("day_entries_skipped", date=date, halted_for_today=True,
                 shadow_signal_count=shadow_signal_count)

        # --- ③ ここで初めて当日の価格情報を読む。既存建玉のギャップ決済と、②で
        #     確定した予約注文の約定解決を、互いに独立に処理する ---
        still_open: list[Trade] = []
        for trade in frozen_open_positions:
            bar = bar_lookup.get(trade.code, {}).get(date)
            if bar is None:
                still_open.append(trade)
                continue
            split_adjusted, action_type = ex.apply_official_split_adjustment(trade, bar)
            if split_adjusted:
                _log("official_split_adjustment", date=date, code=trade.code, action_type=action_type,
                     adj_factor=bar.get("adj_factor"), shares_after=trade.shares)
            if action_type == "unknown_adjustment_type_isolated":
                # 指示書4章: 企業行動種別が不明(典型的な分割・併合比率に一致しない)な
                # ため、調整を適用せず直近既知値で時価決済して隔離する(正式指標には
                # 混入しない)。
                valuation_price = last_known_close.get(trade.code, trade.entry_price)
                pa.mark_unsettled(trade, date, valuation_price, "isolated_unknown_corporate_action_type")
                trade.isolated_reason = action_type
                isolated_trades.append(trade)
                _log("isolated_unknown_corporate_action", date=date, code=trade.code,
                     adj_factor=bar.get("adj_factor"))
                continue
            prior_bar = bar_lookup.get(trade.code, {}).get(prior_date) if prior_date else None
            decision = ex.resolve_gap_fill(trade, bar, prior_bar)
            if decision.filled:
                trade.holding_sessions += 1
                pnl = pa.close_trade(trade, date, decision.price, decision.reason,
                                      exec_cfg=exec_cfg, allow_margin=risk_cfg.allow_margin)
                equity += pnl
                realized_today += pnl
                realized_this_week += pnl
                closed_trades.append(trade)
                _log("exit_filled_gap", date=date, code=trade.code, order_type=f"gap_{decision.reason}",
                     shares=trade.shares, exit_price=trade.exit_price, pnl_jpy=pnl)
            else:
                if decision.reason == "limit_lock_cannot_sell":
                    _log("exit_unfilled_limit_lock", date=date, code=trade.code, order_type="gap_stop",
                         unfilled_reason="limit_down_lock_cannot_sell")
                still_open.append(trade)
        open_positions = still_open

        for ro in reserved_orders:
            bar_today = bar_lookup.get(ro.sig.code, {}).get(date)
            if bar_today is None:
                _log("signal_rejected", date=date, code=ro.sig.code, rank_in_day=ro.rank_in_day,
                     unfilled_reason="no_bar_for_entry_date")
                continue
            decision = ex.resolve_reserved_order_fill(ro, bar_today, exec_cfg)
            if not decision.filled:
                _log("signal_rejected", date=date, code=ro.sig.code, rank_in_day=ro.rank_in_day,
                     unfilled_reason=decision.reason, max_buy_price_jpy=ro.plan.max_buy_price_jpy)
                continue
            new_trade = Trade(
                code=ro.sig.code, signal_date=ro.sig.date, entry_date=date,
                entry_price=decision.price, stop_price=ro.plan.stop_price_jpy,
                target_price=ro.plan.target_price_jpy, shares=ro.plan.shares,
                planned_risk_jpy=ro.plan.planned_risk_jpy, atr_at_entry=ro.sig.atr_at_entry,
            )
            open_positions.append(new_trade)
            _log("entry_filled", date=date, code=ro.sig.code, rank_in_day=ro.rank_in_day,
                 shares=ro.plan.shares, entry_price=decision.price,
                 planning_price=ro.plan.planning_price_jpy, planned_risk_jpy=ro.plan.planned_risk_jpy,
                 max_buy_price_jpy=ro.plan.max_buy_price_jpy)

        # --- ④ 当日の値動きに基づく損切り・利確 ---
        still_open = []
        for trade in open_positions:
            bar = bar_lookup.get(trade.code, {}).get(date)
            if bar is None:
                still_open.append(trade)
                continue
            trade.holding_sessions += 1
            prior_bar = bar_lookup.get(trade.code, {}).get(prior_date) if prior_date else None
            decision = ex.resolve_intraday_exit(
                trade, bar, prior_bar, holding_sessions_after_increment=trade.holding_sessions,
                max_holding_sessions=max_holding_sessions)
            if decision.reason == "limit_lock_cannot_sell":
                _log("exit_unfilled_limit_lock", date=date, code=trade.code,
                     unfilled_reason="limit_down_lock_cannot_sell")
                still_open.append(trade)
                continue
            if decision.filled:
                pnl = pa.close_trade(trade, date, decision.price, decision.reason,
                                      exec_cfg=exec_cfg, allow_margin=risk_cfg.allow_margin)
                equity += pnl
                realized_today += pnl
                realized_this_week += pnl
                closed_trades.append(trade)
                _log("exit_filled_intraday", date=date, code=trade.code, order_type=decision.reason,
                     shares=trade.shares, exit_price=trade.exit_price, pnl_jpy=pnl)
            else:
                still_open.append(trade)
        open_positions = still_open

        # --- ⑤ 大引け時点のmark-to-market評価・DD停止判定 ---
        mtm_equity, unrealized_total = pa.mark_to_market_equity(
            equity, open_positions, bar_lookup, date, last_known_close, exec_cfg)
        peak_equity = max(peak_equity, mtm_equity)

        state = rm.PortfolioState(
            equity_jpy=mtm_equity, peak_equity_jpy=peak_equity,
            realized_pnl_today_jpy=realized_today, realized_pnl_this_week_jpy=realized_this_week,
            open_positions=len(open_positions),
            open_planned_risk_jpy=sum(t.planned_risk_jpy for t in open_positions),
        )
        halt = rm.check_trading_halt(state, risk_cfg)
        if dd_release_policy == "no_dd_stop":
            dd_block_active = False
        elif dd_release_policy == "cooldown":
            new_dd_breach = halt.drawdown_halt_active and not dd_breached_yesterday
            if new_dd_breach:
                dd_cooldown_remaining = risk_cfg.drawdown_stop_cooldown_sessions
            dd_breached_yesterday = halt.drawdown_halt_active
            dd_block_active = dd_cooldown_remaining > 0
            if dd_cooldown_remaining > 0:
                dd_cooldown_remaining -= 1
        else:  # "none"(正式な比較基準)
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
            halts.append({"date": date, "reasons": halt.reasons, "dd_block_active": dd_block_active})
        halted_for_today = halt.daily_or_weekly_loss_halt or dd_block_active

        drawdown_pct = ((peak_equity - mtm_equity) / peak_equity * 100) if peak_equity > 0 else 0.0
        equity_curve.append({
            "date": date, "equity_jpy": equity, "mark_to_market_equity_jpy": mtm_equity,
            "open_positions": len(open_positions), "peak_equity_jpy": peak_equity,
            "drawdown_pct": drawdown_pct,
        })

    # --- ⑥ ウィンドウ末尾の未決済建玉の時価評価(確定損益・PF等には混入しない) ---
    if close_open_positions_at_end and open_positions and all_dates:
        last_date = all_dates[-1]
        for trade in open_positions:
            bar_last = bar_lookup.get(trade.code, {}).get(last_date)
            if bar_last is not None:
                last_known_close[trade.code] = float(bar_last["close"])
            valuation_price = last_known_close.get(trade.code)
            if valuation_price is None:
                continue
            pnl = pa.mark_unsettled(trade, last_date, valuation_price, "window_end_mark_to_market")
            unsettled_trades.append(trade)
            _log("exit_window_end_mark_to_market", date=last_date, code=trade.code,
                 shares=trade.shares, exit_price=trade.exit_price, pnl_jpy=pnl,
                 unfilled_reason="window_end_not_realized_mark_to_market_only")

    return EngineResult(trades=closed_trades, unsettled_trades=unsettled_trades,
                         isolated_trades=isolated_trades,
                         equity_curve=equity_curve, halts=halts, dd_release_policy=dd_release_policy,
                         dd_halt_trigger_count=dd_halt_trigger_count,
                         dd_halt_resume_count=dd_halt_resume_count, dd_halt_days=dd_halt_days,
                         audit_log=audit_log if audit_log is not None else [])
