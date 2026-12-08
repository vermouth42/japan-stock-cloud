"""⑥ 統計分析・報告書生成(Ver.9.1エンジン再設計指示6章対応)。

第2回独立監査の指摘:「依頼の『リスク率4水準×暦期間4水準』には、取引のない日・
発注不能・100株丸め・永久DD停止と停止後の既存建玉が必要」「信頼できる推定が
不可能な条件はnullと理由を出力する。無理に確率を算出しない」に対応する。

モンテカルロの各条件(リスク率×暦期間)は、実際のバックテストで得たR倍率列
(trade.r_multiple、既にplanned_risk_jpyの実運用値を分母とした実現値)を再抽出し、
risk_per_trade_pctを「シミュレーション側で指定した値」に差し替えて複利計算する
(monte_carlo.run_monte_carlo_compoundingの既存設計、Ver.8.4)。暦期間は、実際の
取引頻度(trades_per_month、バックテスト窓の実際の暦月数で割った値)から
シミュレーション対象取引数に変換する。取引0件、または暦月数が算定不能
(開始日・終了日が無い)な場合はnull+理由を返す(確率を無理に算出しない)。
"""
from __future__ import annotations

import random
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
    """指示書6章「リスク率0.5/1/1.5/2%×暦期間3/6/12/36か月の16条件」対応
    (block_size別に本関数を2回呼ぶことで合計32セル=実質16条件×2ブロック長になる、
    STATISTICAL_VALIDATION_V91_REPORT.mdでblock_size=1/5を並べて報告する)。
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
