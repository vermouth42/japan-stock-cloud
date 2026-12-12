"""⑥⑦ 統計分析・報告書生成(Ver.9.1.1第3回独立監査前・必須検収指示6章・7章対応)。

第2回独立監査の指摘:「依頼の『リスク率4水準×暦期間4水準』には、取引のない日・
発注不能・100株丸め・永久DD停止と停止後の既存建玉が必要」「信頼できる推定が
不可能な条件はnullと理由を出力する。無理に確率を算出しない」に対応する。

run_monte_carlo_grid()(取引単位のR倍率リサンプリング)は、指示書7章「平均取引
頻度を固定取引回数へ変換した旧モンテカルロ方式は参考分析に限定する」により、
**参考分析**に位置付けを変更した(正式結果ではない)。

正式検証はrun_daily_block_bootstrap_grid()が行う。指示書7章「正式検証では営業日
単位のブロック抽出から、候補・資金・発注・約定・未成立・建玉・DD停止を再生する」
対応: 取引(trade)単位でR倍率を再抽出するのではなく、実在の営業日をブロック単位で
復元抽出し、そのブロック列(シグナル・発注・約定・不成立・建玉・DD停止の全て)に
沿ってengine_v91.engine.run_backtest_v91を丸ごと再実行する(date_sequence_override)。
これにより、取引が1件も発生しない日・発注不能・100株丸め・DD停止後の既存建玉
処理等の実際のダイナミクスが、R倍率列への単純な置き換えでは再現できない形で
正しく再現される。暦期間(3/6/12/36か月)は、実際の営業日数(1か月≒21営業日の
近似)に対応する営業日数へ変換し、その日数分のブロックを連結してシミュレーション
対象の営業日列を作る(ブロックの継ぎ目でprior_date等の時点管理が実在しない日付
遷移になる近似上の限界があることを明示する、下記run_daily_block_bootstrap_grid
docstring参照)。
"""
from __future__ import annotations

import random
import statistics
from datetime import date as date_cls

import monte_carlo as mc

from .portfolio_accounting import Trade

RISK_LEVELS_PCT: tuple[float, ...] = (0.5, 1.0, 1.5, 2.0)
HORIZON_MONTHS: tuple[int, ...] = (3, 6, 12, 36)


def _profit_factor(pnls: list[float]) -> float | None:
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = -sum(p for p in pnls if p <= 0)
    return (gross_profit / gross_loss) if gross_loss > 0 else None


def _win_rate(pnls: list[float]) -> float | None:
    if not pnls:
        return None
    return sum(1 for p in pnls if p > 0) / len(pnls) * 100


def bootstrap_ci(values: list[float], stat_fn, *, n_resamples: int = 2000, seed: int = 7) -> dict:
    if not values:
        return {"point_estimate": None, "ci_low": None, "ci_high": None, "n_resamples": 0}
    rng = random.Random(seed)
    n = len(values)
    point = stat_fn(values)
    resampled = []
    for _ in range(n_resamples):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        s = stat_fn(sample)
        if s is not None:
            resampled.append(s)
    resampled.sort()
    if not resampled:
        return {"point_estimate": point, "ci_low": None, "ci_high": None, "n_resamples": 0}
    lo_idx = int(len(resampled) * 0.025)
    hi_idx = min(int(len(resampled) * 0.975), len(resampled) - 1)
    return {"point_estimate": point, "ci_low": resampled[lo_idx], "ci_high": resampled[hi_idx],
            "n_resamples": len(resampled)}


def profit_concentration(trades: list[Trade]) -> dict:
    pnls_with_code = [(t.pnl_jpy or 0.0, t.code, (t.exit_date or t.entry_date)[:7]) for t in trades]
    total_profit = sum(p for p, _, _ in pnls_with_code if p > 0)
    sorted_wins = sorted((p for p, _, _ in pnls_with_code if p > 0), reverse=True)

    def top_n_share(n: int) -> float | None:
        if total_profit <= 0 or not sorted_wins:
            return None
        return sum(sorted_wins[:n]) / total_profit * 100

    by_code: dict[str, float] = {}
    by_month: dict[str, float] = {}
    for p, code, month in pnls_with_code:
        by_code[code] = by_code.get(code, 0.0) + p
        by_month[month] = by_month.get(month, 0.0) + p
    codes_sorted = sorted(by_code.items(), key=lambda kv: kv[1], reverse=True)
    months_sorted = sorted(by_month.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "total_profit_jpy": total_profit,
        "total_profit_jpy_definition": "gross_profit(勝ち取引のみの合計、純利益ではない)",
        "top1_trade_share_pct": top_n_share(1), "top3_trade_share_pct": top_n_share(3),
        "top5_trade_share_pct": top_n_share(5),
        "distinct_codes": len(by_code), "distinct_months": len(by_month),
        "top_code_share_pct": (codes_sorted[0][1] / total_profit * 100
                                if codes_sorted and total_profit > 0 else None),
        "top_code": codes_sorted[0][0] if codes_sorted else None,
        "top_month_share_pct": (months_sorted[0][1] / total_profit * 100
                                 if months_sorted and total_profit > 0 else None),
        "top_month": months_sorted[0][0] if months_sorted else None,
    }


def excluding_top_trades(trades: list[Trade], n_exclude: int) -> dict:
    pnls = [t.pnl_jpy or 0.0 for t in trades]
    sorted_idx = sorted(range(len(pnls)), key=lambda i: pnls[i], reverse=True)
    excluded_idx = set(sorted_idx[:n_exclude])
    remaining = [p for i, p in enumerate(pnls) if i not in excluded_idx]
    return {"n_excluded": min(n_exclude, len(pnls)), "remaining_trade_count": len(remaining),
            "profit_factor": _profit_factor(remaining), "win_rate_pct": _win_rate(remaining),
            "total_pnl_jpy": sum(remaining) if remaining else 0.0}


def estimate_trades_per_month(trade_count: int, window_start_date: str | None,
                               window_end_date: str | None) -> float | None:
    if trade_count == 0 or not window_start_date or not window_end_date:
        return None
    start, end = date_cls.fromisoformat(window_start_date), date_cls.fromisoformat(window_end_date)
    total_days = (end - start).days
    if total_days <= 0:
        return None
    total_months = total_days / 30.4375
    if total_months <= 0:
        return None
    return trade_count / total_months


def run_monte_carlo_grid(
    r_multiples: list[float], trades: list[Trade], *,
    initial_capital_jpy: float, target_capital_jpy: float,
    window_start_date: str | None, window_end_date: str | None,
    block_size: int = 1, n_simulations: int = 2000,
) -> dict[str, dict]:
    """参考分析専用(指示書7章、正式結果ではない)。リスク率0.5/1/1.5/2%×暦期間
    3/6/12/36か月の16条件(block_size別に本関数を2回呼ぶことで合計32セル=実質
    16条件×2ブロック長)。取引単位のR倍率リサンプリングのため、取引が発生しない
    日・発注不能・DD停止後の既存建玉等の日次ダイナミクスは再現しない(正式検証は
    run_daily_block_bootstrap_grid参照)。
    """
    trades_per_month = estimate_trades_per_month(len(trades), window_start_date, window_end_date)
    out: dict[str, dict] = {}
    for risk_pct in RISK_LEVELS_PCT:
        for months in HORIZON_MONTHS:
            key = f"risk{risk_pct}pct_horizon{months}m"
            if trades_per_month is None or not r_multiples:
                out[key] = {"risk_per_trade_pct": risk_pct, "horizon_months": months,
                            "result": None,
                            "null_reason": "trade_count_zero_or_window_dates_missing_cannot_estimate_frequency"}
                continue
            n_trades_per_sim = int(round(trades_per_month * months))
            if n_trades_per_sim <= 0:
                out[key] = {"risk_per_trade_pct": risk_pct, "horizon_months": months, "result": None,
                            "null_reason": "estimated_trade_count_for_this_horizon_is_zero"}
                continue
            result = mc.run_monte_carlo_compounding(
                r_multiples, initial_capital_jpy=initial_capital_jpy, target_capital_jpy=target_capital_jpy,
                risk_per_trade_pct=risk_pct, n_trades_per_sim=n_trades_per_sim,
                block_size=block_size, n_simulations=n_simulations)
            out[key] = {"risk_per_trade_pct": risk_pct, "horizon_months": months,
                        "estimated_trades_per_month": trades_per_month,
                        "n_trades_per_sim": n_trades_per_sim,
                        "result": vars(result), "null_reason": None}
    return out


TRADING_DAYS_PER_MONTH_APPROX = 21  # 近似(1か月≒21営業日)。指示書7章の暦期間→営業日数変換専用。


def build_daily_blocks(all_dates: list[str], block_size_days: int) -> list[list[str]]:
    """実在の営業日列を、重複しない固定長の連続ブロックに分割する(指示書7章
    「営業日単位のブロック抽出」)。最後の余り(block_size_days未満)は捨てる
    (固定長ブロックの復元抽出という方式の定義上、半端なブロックは抽出母集団に
    含めない)。
    """
    n = len(all_dates)
    return [all_dates[i:i + block_size_days] for i in range(0, n - block_size_days + 1, block_size_days)]


def run_daily_block_bootstrap_grid(
    all_dates: list[str], signals, raw_bars_by_code: dict[str, list[dict]], *,
    risk_cfg, exec_cfg, max_holding_sessions: int, reward_multiple: float | None,
    initial_capital_jpy: float, target_capital_jpy: float,
    block_size_days: int = 21, n_resamples: int = 100, seed: int = 11,
) -> dict[str, dict]:
    """第3回独立監査P0-07対応(Ver.9.1.2)「現行MCを正式利用からまず停止する」。

    第3回独立監査は、実在の営業日をランダムに復元抽出・連結する方式
    (_run_daily_block_bootstrap_grid_invalid_reference_only、旧実装)について、
    ブロック境界で「実在しない日付遷移」(あるブロックの最終営業日の翌日が、
    無関係な別時期のブロック先頭日になる)が生じ、(1)価格レベルが直結する人工的な
    ギャップが発生する、(2)同じ分割日が複数回出現すると同一建玉へ二重に分割が
    適用される、(3)`calendar_days_held`が逆行した日付差を1日に丸めてエラーを
    隠す、ことを実証した(証跡`boundary_gap`/`duplicate_split`/`backward_time`)。
    これは暦日・価格・状態を整合させない実装上の欠陥であり、ブートストラップに
    内在する近似ではないと判定された。

    最小修正指示書4章「現行MCの現行方式で確率を報告しない。16条件の枠は維持し、
    各指標をnull+`invalid_chronology_and_price_path_model`にする。元の出力は
    invalidとして証跡保全する」対応。本関数は16セルの枠を維持したまま全てnullを
    返す(無理に確率を算出しない)。旧方式の実装自体は
    `_run_daily_block_bootstrap_grid_invalid_reference_only`として保存し、
    `include_invalid_reference_for_audit_trail=True`を指定した場合のみ
    `invalid_reference_only`キーへその出力を証跡として含める(正式指標としては
    一切使わない)。
    """
    out: dict[str, dict] = {}
    for risk_pct in RISK_LEVELS_PCT:
        for months in HORIZON_MONTHS:
            key = f"risk{risk_pct}pct_horizon{months}m"
            out[key] = {
                "risk_per_trade_pct": risk_pct, "horizon_months": months,
                "method": "daily_block_bootstrap_full_engine_replay_DISABLED_PENDING_REDESIGN",
                "result": None, "null_reason": "invalid_chronology_and_price_path_model",
            }
    return out


def _run_daily_block_bootstrap_grid_invalid_reference_only(
    all_dates: list[str], signals, raw_bars_by_code: dict[str, list[dict]], *,
    risk_cfg, exec_cfg, max_holding_sessions: int, reward_multiple: float | None,
    initial_capital_jpy: float, target_capital_jpy: float,
    block_size_days: int = 21, n_resamples: int = 100, seed: int = 11,
) -> dict[str, dict]:
    """Ver.9.1.1の旧実装(証跡保全専用、正式指標には使わない。P0-07参照)。
    指示書6章・7章の正式モンテカルロ16条件(リスク率0.5/1/1.5/2% ×
    暦期間3/6/12/36か月)。各条件につき、risk_cfgのrisk_per_trade_pctだけを
    その条件の値に差し替え、暦期間に対応する営業日数(TRADING_DAYS_PER_MONTH_APPROX
    ×months、実在ブロック長の倍数に切り詰め)分だけ実在ブロックを復元抽出して
    連結した営業日列で、engine_v91.engine.run_backtest_v91を丸ごと再実行する
    (候補生成・発注予約・約定・不成立・建玉・DD停止の全ダイナミクスを含む)。

    **近似上の限界(開示する)**: ブロックの継ぎ目では、実在しない日付遷移が発生する
    (例: あるブロックの最終営業日の翌「日」が、別ブロックの先頭営業日になる)。
    prior_dateベースの時点管理(前営業日終値による発注計画等)は、継ぎ目でも
    実在するprior_dateの実在するバーを参照するため計算自体は破綻しないが、実際の
    暦日としての連続性(週末・休場日の間隔)は保持されない。これは営業日単位の
    ブロックブートストラップという手法に内在する近似であり、本関数はこれを隠さず
    明示する(DECISION_LOG.md参照)。

    標本数(all_datesの長さ)がblock_size_daysに対して著しく少ない場合、
    または取引可能な候補が0件の場合は、null+理由を返す(無理に確率を算出しない)。
    """
    from .engine import run_backtest_v91
    import dataclasses

    # 候補銘柄数が多いデータセット(実データでは数千銘柄)で、多数回のリサンプリング
    # ごとにbar_lookupを再構築しないための最適化(計算結果には影響しない)。
    bar_lookup_override = {
        code: {b["date"]: b for b in bars} for code, bars in raw_bars_by_code.items()
    }
    blocks = build_daily_blocks(all_dates, block_size_days)
    out: dict[str, dict] = {}
    if not blocks:
        for risk_pct in RISK_LEVELS_PCT:
            for months in HORIZON_MONTHS:
                key = f"risk{risk_pct}pct_horizon{months}m"
                out[key] = {"risk_per_trade_pct": risk_pct, "horizon_months": months, "result": None,
                            "null_reason": "insufficient_trading_days_for_block_size"}
        return out

    rng = random.Random(seed)
    for risk_pct in RISK_LEVELS_PCT:
        trial_risk_cfg = dataclasses.replace(risk_cfg, risk_per_trade_pct=risk_pct)
        for months in HORIZON_MONTHS:
            key = f"risk{risk_pct}pct_horizon{months}m"
            n_days_target = max(round(TRADING_DAYS_PER_MONTH_APPROX * months), 1)
            n_blocks_per_sim = max(round(n_days_target / block_size_days), 1)
            final_equities: list[float] = []
            trade_counts: list[int] = []
            dd_halt_days_list: list[int] = []
            for _ in range(n_resamples):
                resampled_dates: list[str] = []
                for _ in range(n_blocks_per_sim):
                    resampled_dates.extend(rng.choice(blocks))
                result = run_backtest_v91(
                    signals, raw_bars_by_code, risk_cfg=trial_risk_cfg, exec_cfg=exec_cfg,
                    max_holding_sessions=max_holding_sessions, reward_multiple=reward_multiple,
                    dd_release_policy="none", close_open_positions_at_end=True,
                    date_sequence_override=resampled_dates, bar_lookup_override=bar_lookup_override)
                final_equity = (result.equity_curve[-1]["mark_to_market_equity_jpy"]
                                 if result.equity_curve else initial_capital_jpy)
                final_equities.append(final_equity)
                trade_counts.append(len(result.trades))
                dd_halt_days_list.append(result.dd_halt_days)
            n = len(final_equities)
            prob_reach_target_pct = sum(1 for e in final_equities if e >= target_capital_jpy) / n * 100
            out[key] = {
                "risk_per_trade_pct": risk_pct, "horizon_months": months,
                "method": "daily_block_bootstrap_full_engine_replay",
                "block_size_trading_days": block_size_days, "n_blocks_per_sim": n_blocks_per_sim,
                "n_trading_days_per_sim": n_blocks_per_sim * block_size_days,
                "n_resamples": n, "null_reason": None,
                "result": {
                    "prob_reach_target_pct": prob_reach_target_pct,
                    "median_final_equity_jpy": statistics.median(final_equities),
                    "mean_final_equity_jpy": sum(final_equities) / n,
                    "mean_trade_count_per_sim": sum(trade_counts) / n,
                    "mean_dd_halt_days_per_sim": sum(dd_halt_days_list) / n,
                },
            }
    return out
