"""オーケストレーター(Ver.9.1エンジン再設計指示2章対応)。

①データ管理・時点管理(data_provider)・②シグナル生成(signal_engine)・③発注計画
(order_planner)・④約定シミュレーション(execution_sim)・⑤ポートフォリオ会計
(portfolio_accounting)を、1日あたり以下の6段階(旧backtest.run_backtestから継続する
順序、第1回独立監査で確定した「当日後刻の決済資金を当日寄付きの発注に使っていた」
バグの修正以来の設計)で束ねる。旧エンジン(backtest.py)と異なり、legacy_*引数
(単独影響測定用の意図的なバグ再現スイッチ)は持たない(本エンジンの既定動作が
常に修正済みの挙動である)。

  ① 前営業日終了時点の資産・建玉を確定(ループ開始時点の状態)
  ② 当日の寄付きで既存建玉のギャップ対応(公式分割調整→ギャップ決済判定)
  ③ 寄付き時点で利用可能な資金(前営業日終値のみで評価)による新規発注
  ④ 当日の値動きに基づく損切り・利確(②生存者+③新規建玉)
  ⑤ 大引け時点のmark-to-market評価・DD停止判定
  ⑥ ウィンドウ末尾の未決済建玉の時価評価(確定損益には混入しない)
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
) -> EngineResult:
    exec_cfg = exec_cfg or em.ExecutionConfig()
    bar_lookup: dict[str, dict[str, dict]] = {
        code: {b["date"]: b for b in bars} for code, bars in raw_bars_by_code.items()
    }
    all_dates = sorted({d for bars in raw_bars_by_code.values() for d in (b["date"] for b in bars)})

    signals_by_date: dict[str, list[RawSignal]] = defaultdict(list)
    for sig in signals:
        signals_by_date[sig.date].append(sig)

    equity = risk_cfg.initial_capital_jpy
    peak_equity = equity
    open_positions: list[Trade] = []
    closed_trades: list[Trade] = []
    unsettled_trades: list[Trade] = []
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

        # --- ② 当日の寄付きで既存建玉のギャップ対応(公式分割調整→ギャップ決済判定) ---
        still_open: list[Trade] = []
        for trade in open_positions:
            bar = bar_lookup.get(trade.code, {}).get(date)
            if bar is None:
                still_open.append(trade)
                continue
            split_adjusted = ex.apply_official_split_adjustment(trade, bar)
            if split_adjusted:
                _log("official_split_adjustment", date=date, code=trade.code,
                     adj_factor=bar.get("adj_factor"), shares_after=trade.shares)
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

        # --- ②' 寄付きで日次・週次損失制限/DD停止に既に達している場合、新規発注(③)を停止 ---
        intraday_state = rm.PortfolioState(
            equity_jpy=equity, peak_equity_jpy=peak_equity,
            realized_pnl_today_jpy=realized_today, realized_pnl_this_week_jpy=realized_this_week,
            open_positions=len(open_positions),
            open_planned_risk_jpy=sum(t.planned_risk_jpy for t in open_positions),
        )
        intraday_halt = rm.check_trading_halt(intraday_state, risk_cfg)
        halted_after_gap = intraday_halt.daily_or_weekly_loss_halt or dd_cooldown_remaining > 0

        day_entries_skipped = (halted_for_today or halted_after_gap) and prior_date is not None
        if day_entries_skipped:
            shadow_signal_count = len(signals_by_date.get(prior_date, []))
            _log("day_entries_skipped", date=date, halted_for_today=halted_for_today,
                 halted_after_gap=halted_after_gap, shadow_signal_count=shadow_signal_count)

        # --- ③ 寄付き時点で利用可能な資金による新規発注(発注時刻より後の情報を渡さない) ---
        if not halted_for_today and not halted_after_gap and prior_date is not None:
            snapshot = op.compute_preopen_equity_snapshot(
                equity_before_todays_settlement, open_positions, prior_date, bar_lookup)
            open_notional = sum(t.entry_price * t.shares for t in open_positions)
            open_codes = {t.code for t in open_positions}
            total_planned_risk = sum(t.planned_risk_jpy for t in open_positions)

            ranked_signals_today = sorted(signals_by_date.get(prior_date, []), key=lambda s: s.code)
            for rank, sig in enumerate(ranked_signals_today, start=1):
                if len(open_positions) >= risk_cfg.max_concurrent_positions:
                    for later_rank, later_sig in enumerate(ranked_signals_today[rank - 1:], start=rank):
                        _log("signal_rejected", date=date, code=later_sig.code, rank_in_day=later_rank,
                             unfilled_reason="max_concurrent_positions_reached")
                    break
                if sig.code in open_codes:
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank,
                         unfilled_reason="duplicate_code_already_open")
                    continue
                bar_today = bar_lookup.get(sig.code, {}).get(date)
                if bar_today is None:
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank,
                         unfilled_reason="no_bar_for_entry_date")
                    continue
                prior_bar_for_sig = bar_lookup.get(sig.code, {}).get(prior_date)
                if prior_bar_for_sig is None:
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank,
                         unfilled_reason="no_prior_close_for_sizing")
                    continue
                if ex.resolve_entry_lock_check(bar_today, prior_bar_for_sig):
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank,
                         unfilled_reason="locked_up_cannot_buy")
                    continue

                planning_price = float(prior_bar_for_sig["close"])
                plan = op.plan_order(sig, planning_price, snapshot.equity_for_sizing_jpy, risk_cfg, exec_cfg,
                                      max_holding_sessions=max_holding_sessions, reward_multiple=reward_multiple)
                if not plan.is_viable:
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank,
                         unfilled_reason=plan.rejected_reason)
                    continue

                actual_entry_price = em.apply_slippage(float(bar_today["open"]), exec_cfg, "buy")
                if actual_entry_price > plan.max_buy_price_jpy:
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank,
                         max_buy_price_jpy=plan.max_buy_price_jpy, actual_open_price_jpy=actual_entry_price,
                         unfilled_reason="actual_open_exceeds_preopen_max_buy_price")
                    continue

                if (total_planned_risk + plan.planned_risk_jpy) > \
                        snapshot.equity_for_sizing_jpy * risk_cfg.max_total_planned_risk_pct / 100:
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank,
                         unfilled_reason="total_planned_risk_exceeded")
                    continue

                new_notional = actual_entry_price * plan.shares
                effective_margin_multiple = risk_cfg.margin_multiple if risk_cfg.allow_margin else 1.0
                margin_capacity_exceeded = (
                    (open_notional + new_notional) > snapshot.margin_buying_power_base_jpy * effective_margin_multiple
                )
                margin_floor_breached = (
                    risk_cfg.allow_margin
                    and snapshot.margin_buying_power_base_jpy < risk_cfg.margin_minimum_deposit_jpy
                )
                single_order_cap_exceeded = new_notional > risk_cfg.margin_max_single_order_jpy
                if margin_capacity_exceeded or margin_floor_breached or single_order_cap_exceeded:
                    reason = ("margin_minimum_deposit_breached" if margin_floor_breached
                              else "margin_single_order_cap_exceeded" if single_order_cap_exceeded
                              else "margin_capacity_exceeded")
                    _log("signal_rejected", date=date, code=sig.code, rank_in_day=rank, unfilled_reason=reason)
                    continue

                open_notional += new_notional
                total_planned_risk += plan.planned_risk_jpy
                open_codes.add(sig.code)
                new_trade = Trade(
                    code=sig.code, signal_date=sig.date, entry_date=date,
                    entry_price=actual_entry_price, stop_price=plan.stop_price_jpy,
                    target_price=plan.target_price_jpy, shares=plan.shares,
                    planned_risk_jpy=plan.planned_risk_jpy, atr_at_entry=sig.atr_at_entry,
                )
                open_positions.append(new_trade)
                _log("entry_filled", date=date, code=sig.code, rank_in_day=rank, shares=plan.shares,
                     entry_price=actual_entry_price, planning_price=planning_price,
                     planned_risk_jpy=plan.planned_risk_jpy)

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
                         equity_curve=equity_curve, halts=halts, dd_release_policy=dd_release_policy,
                         dd_halt_trigger_count=dd_halt_trigger_count,
                         dd_halt_resume_count=dd_halt_resume_count, dd_halt_days=dd_halt_days,
                         audit_log=audit_log if audit_log is not None else [])
