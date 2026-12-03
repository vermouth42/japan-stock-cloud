"""モンテカルロシミュレーション(指示書7章、Ver.8.3で取引間の相関・連敗・ギャップリスクを追加)。

実際に発生した取引のPnL列を再抽出し、取引順序が変わった場合の資金曲線を多数生成する。
これにより「資金100万円から1,000万円への到達確率と期間」「資金減少・破綻リスク」を
推定する。取引数が極端に少ない場合、結果は参考程度にしかならない
(trade_count_warningで明示する)。

Ver.8.3の拡張:
  - block_size>1で連続した取引をブロックごと再抽出する(ブロックブートストラップ)。
    1取引ずつ完全に独立に抽出する従来方式は、連敗の連鎖(あるトレードの後に同じ
    銘柄・同じ地合いで損切りが続く等の自己相関)を壊してしまう。ブロック単位で
    抽出することで、実際に発生した連続した結果のまとまりを保ったまま再抽出する。
  - gap_risk_prob/gap_risk_extra_loss_multipleで、実際の履行データには含まれない
    (標本数が少なく発生していない)ギャップダウン・ストップ安による極端な損失を
    一定確率で追加するストレスシナリオを選択的に適用できる。これは実データの外挿
    であり「実際に観測された結果」ではないことを明示する。
"""
from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass
class MonteCarloResult:
    n_simulations: int
    n_trades_per_sim: int
    prob_reach_target: float
    median_trades_to_target: float | None  # 取引回数ベース(Ver.8.5で"sessions"から改名、
    # 営業日数ではないことを明示。モンテカルロは取引単位で抽出しており、各取引の間に
    # 実際に何営業日かかるかは別途estimated_calendar_days_to_targetで区別する)
    prob_ruin: float  # equityが初期資金のruin_fraction未満に落ちた確率
    worst_drawdown_pct_p95: float
    trade_count_warning: bool
    block_size: int = 1
    gap_risk_applied: bool = False
    estimated_calendar_days_to_target: float | None = None  # avg_calendar_days_per_trade指定時のみ


def _draw_sequence(trade_pnls_jpy: list[float], n_trades_per_sim: int, block_size: int,
                    rng: random.Random) -> list[float]:
    if block_size <= 1:
        return [rng.choice(trade_pnls_jpy) for _ in range(n_trades_per_sim)]
    n = len(trade_pnls_jpy)
    out: list[float] = []
    while len(out) < n_trades_per_sim:
        start = rng.randrange(n)
        block = [trade_pnls_jpy[(start + k) % n] for k in range(block_size)]
        out.extend(block)
    return out[:n_trades_per_sim]


def run_monte_carlo(
    trade_pnls_jpy: list[float],
    *,
    initial_capital_jpy: float,
    target_capital_jpy: float,
    n_simulations: int = 2000,
    n_trades_per_sim: int | None = None,
    ruin_fraction: float = 0.5,
    block_size: int = 1,
    gap_risk_prob: float = 0.0,
    gap_risk_extra_loss_multiple: float = 2.0,
    avg_calendar_days_per_trade: float | None = None,
    seed: int = 42,
) -> MonteCarloResult:
    """block_size: 1なら従来の1取引ずつの独立抽出。2以上なら連続したblock_size件を
    まとめて抽出し、連敗・地合い依存などの自己相関を一部保持する。
    gap_risk_prob: 各取引について、この確率でgap_risk_extra_loss_multiple倍の追加損失
    (ギャップダウン・ストップ安で計画より大きく損をするシナリオ)を適用する
    ストレステスト。0なら無効(履行データのみに基づく通常のシミュレーション)。

    avg_calendar_days_per_trade: 指定すると、取引回数ベースの到達期間(median_trades_to_target)
    を実際の営業日数相当の見積もり(estimated_calendar_days_to_target)に変換する
    (指示書「モンテカルロの取引回数と実際の営業日数を区別する」対応)。未指定なら
    変換しない(取引回数のみを報告する)。
    """
    if not trade_pnls_jpy:
        return MonteCarloResult(n_simulations, 0, 0.0, None, 0.0, 0.0, True, block_size,
                                 gap_risk_prob > 0, None)

    rng = random.Random(seed)
    n_trades_per_sim = n_trades_per_sim or len(trade_pnls_jpy)

    reached_count = 0
    trades_to_target: list[int] = []
    ruin_count = 0
    worst_drawdowns: list[float] = []

    for _ in range(n_simulations):
        equity = initial_capital_jpy
        peak = equity
        worst_dd = 0.0
        reached_at = None
        sequence = _draw_sequence(trade_pnls_jpy, n_trades_per_sim, block_size, rng)
        for i, pnl in enumerate(sequence):
            if gap_risk_prob > 0 and pnl < 0 and rng.random() < gap_risk_prob:
                pnl *= gap_risk_extra_loss_multiple  # 損失のみ拡大(ギャップダウン想定)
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
            trades_to_target.append(reached_at)
        worst_drawdowns.append(worst_dd)

    worst_drawdowns.sort()
    p95_index = min(int(len(worst_drawdowns) * 0.95), len(worst_drawdowns) - 1)
    median_trades = sorted(trades_to_target)[len(trades_to_target) // 2] if trades_to_target else None

    return MonteCarloResult(
        n_simulations=n_simulations,
        n_trades_per_sim=n_trades_per_sim,
        prob_reach_target=reached_count / n_simulations,
        median_trades_to_target=median_trades,
        prob_ruin=ruin_count / n_simulations,
        worst_drawdown_pct_p95=worst_drawdowns[p95_index],
        trade_count_warning=len(trade_pnls_jpy) < 30,
        estimated_calendar_days_to_target=(
            median_trades * avg_calendar_days_per_trade
            if median_trades is not None and avg_calendar_days_per_trade is not None else None
        ),
        block_size=block_size,
        gap_risk_applied=gap_risk_prob > 0,
    )


def run_monte_carlo_compounding(
    trade_r_multiples: list[float],
    *,
    initial_capital_jpy: float,
    target_capital_jpy: float,
    risk_per_trade_pct: float,
    n_simulations: int = 2000,
    n_trades_per_sim: int | None = None,
    ruin_fraction: float = 0.5,
    block_size: int = 1,
    gap_risk_prob: float = 0.0,
    gap_risk_extra_loss_multiple: float = 2.0,
    avg_calendar_days_per_trade: float | None = None,
    seed: int = 42,
) -> MonteCarloResult:
    """Ver.8.4追加: 固定円損益の単純加算ではなく、R倍率(各取引のpnl÷planned_risk_jpy)を
    使った複利モデル。各取引で資産がrisk_per_trade_pct%リスクに晒される前提で、
    equity *= (1 + r_multiple * risk_per_trade_pct/100) として更新する。

    固定円加算モデルは、資産が増えてもポジションサイズ(円建て)が増えない(=指示書の
    「1取引2%リスク」という資金に対する相対ルールを反映できない)という問題があった。
    100万円から1,000万円(10倍)という目標の到達可能性を評価するには、ポジション
    サイズが資産に追随して複利的に成長するこのモデルの方が実態に近い。

    trade_count_warningは標本不足(30件未満)の場合Trueになる。指示書
    「標本不足時は信頼できる推定値として報告しない」に従い、呼び出し側は
    trade_count_warning=Trueの結果を確定的な数値として報告しないこと。
    """
    if not trade_r_multiples:
        return MonteCarloResult(n_simulations, 0, 0.0, None, 0.0, 0.0, True, block_size,
                                 gap_risk_prob > 0, None)

    rng = random.Random(seed)
    n_trades_per_sim = n_trades_per_sim or len(trade_r_multiples)

    reached_count = 0
    trades_to_target: list[int] = []
    ruin_count = 0
    worst_drawdowns: list[float] = []

    for _ in range(n_simulations):
        equity = initial_capital_jpy
        peak = equity
        worst_dd = 0.0
        reached_at = None
        sequence = _draw_sequence(trade_r_multiples, n_trades_per_sim, block_size, rng)
        for i, r in enumerate(sequence):
            if gap_risk_prob > 0 and r < 0 and rng.random() < gap_risk_prob:
                r *= gap_risk_extra_loss_multiple
            equity *= (1 + r * risk_per_trade_pct / 100)
            equity = max(equity, 0.0)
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
            trades_to_target.append(reached_at)
        worst_drawdowns.append(worst_dd)

    worst_drawdowns.sort()
    p95_index = min(int(len(worst_drawdowns) * 0.95), len(worst_drawdowns) - 1)
    median_trades = sorted(trades_to_target)[len(trades_to_target) // 2] if trades_to_target else None

    return MonteCarloResult(
        n_simulations=n_simulations,
        n_trades_per_sim=n_trades_per_sim,
        prob_reach_target=reached_count / n_simulations,
        median_trades_to_target=median_trades,
        prob_ruin=ruin_count / n_simulations,
        worst_drawdown_pct_p95=worst_drawdowns[p95_index],
        trade_count_warning=len(trade_r_multiples) < 30,
        estimated_calendar_days_to_target=(
            median_trades * avg_calendar_days_per_trade
            if median_trades is not None and avg_calendar_days_per_trade is not None else None
        ),
        block_size=block_size,
        gap_risk_applied=gap_risk_prob > 0,
    )
