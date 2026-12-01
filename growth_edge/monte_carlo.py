"""モンテカルロシミュレーション(指示書7章)。

実際に発生した取引のPnL列をブートストラップ再抽出し、取引順序が変わった場合の
資金曲線を多数生成する。これにより「資金100万円から1,000万円への到達確率と期間」
「資金減少・破綻リスク」を推定する。取引数が極端に少ない場合、結果は参考程度に
しかならない(trade_count_warningで明示する)。
"""
from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass
class MonteCarloResult:
    n_simulations: int
    n_trades_per_sim: int
    prob_reach_target: float
    median_sessions_to_target: float | None
    prob_ruin: float  # equityが初期資金のruin_fraction未満に落ちた確率
    worst_drawdown_pct_p95: float
    trade_count_warning: bool


def run_monte_carlo(
    trade_pnls_jpy: list[float],
    *,
    initial_capital_jpy: float,
    target_capital_jpy: float,
    n_simulations: int = 2000,
    n_trades_per_sim: int | None = None,
    ruin_fraction: float = 0.5,
    seed: int = 42,
) -> MonteCarloResult:
    if not trade_pnls_jpy:
        return MonteCarloResult(n_simulations, 0, 0.0, None, 0.0, 0.0, True)

    rng = random.Random(seed)
    n_trades_per_sim = n_trades_per_sim or len(trade_pnls_jpy)

    reached_count = 0
    sessions_to_target: list[int] = []
    ruin_count = 0
    worst_drawdowns: list[float] = []

    for _ in range(n_simulations):
        equity = initial_capital_jpy
        peak = equity
        worst_dd = 0.0
        reached_at = None
        for i in range(n_trades_per_sim):
            pnl = rng.choice(trade_pnls_jpy)
            equity += pnl
            peak = max(peak, equity)
            if peak > 0:
                worst_dd = max(worst_dd, (peak - equity) / peak * 100)
            if equity <= initial_capital_jpy * ruin_fraction:
                ruin_count += 1
                break
            if reached_at is None and equity >= target_capital_jpy:
                reached_at = i + 1
        if reached_at is not None:
            reached_count += 1
            sessions_to_target.append(reached_at)
        worst_drawdowns.append(worst_dd)

    worst_drawdowns.sort()
    p95_index = min(int(len(worst_drawdowns) * 0.95), len(worst_drawdowns) - 1)

    return MonteCarloResult(
        n_simulations=n_simulations,
        n_trades_per_sim=n_trades_per_sim,
        prob_reach_target=reached_count / n_simulations,
        median_sessions_to_target=(
            sorted(sessions_to_target)[len(sessions_to_target) // 2] if sessions_to_target else None
        ),
        prob_ruin=ruin_count / n_simulations,
        worst_drawdown_pct_p95=worst_drawdowns[p95_index],
        trade_count_warning=len(trade_pnls_jpy) < 30,
    )
