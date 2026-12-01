"""100点満点の暫定評価方式(指示書5章)。

需給40点・ファンダメンタルズ30点・テクニカル30点の合計で評価する。ただし需給・
ファンダメンタルズの大半の要素は無料・無契約データ源が無い(DATA_AUDIT.md)。
欠損要素は0点として扱うのではなく「評価対象外」として明示し、合計点と並べて
「実際に評価できた点数の割合(data_completeness)」を必ず出力する。これにより、
現状のランクが系統的に低く出ること(データ欠損による減点ではなく、単に評価不能)を
誤解なく示す。データ接続が進めばdata_completenessが上がり、ランクの意味も変わる。
"""
from __future__ import annotations

from dataclasses import dataclass

import technicals as tech
from fundamentals import ComponentScore, EarningsEvent, MaterialEvent, fundamentals_score
from supply_demand import FloatData, supply_demand_score

RANKS = [
    ("S+", 95, 100),
    ("S", 90, 94),
    ("A+", 85, 89),
    ("A", 80, 84),
    ("B", 65, 79),
    ("C", 0, 64),
]


def technical_score(bars: list[dict], *, total_points: float = 30.0) -> list[ComponentScore]:
    if len(bars) < 210:
        return [ComponentScore("technical", total_points, None, "missing_data", "日数不足(MA200未算出)")]

    close_series = tech.closes(bars)
    ma20 = tech.sma(close_series, 20)[-1]
    ma100 = tech.sma(close_series, 100)[-1]
    ma200 = tech.sma(close_series, 200)[-1]
    rsi_series = tech.rsi(close_series, 14)[-1]
    breakout = tech.is_52w_high_breakout(bars, tolerance_pct=0.5)[-1]
    trend = tech.dow_trend(bars)

    third = total_points / 3
    trend_aligned = ma20 is not None and ma100 is not None and ma200 is not None and ma20 > ma100 > ma200
    trend_score = ComponentScore("ma_trend_alignment", third, third if trend_aligned else 0.0, "computed")

    proximity_score_val = third if breakout else third * 0.3
    proximity_score = ComponentScore("52week_high_proximity", third, proximity_score_val, "computed")

    if rsi_series is None:
        momentum_score = ComponentScore("rsi_momentum", third, None, "missing_data", "日数不足")
    else:
        # 50-80を強いが過熱でない領域として最も加点。
        if 50 <= rsi_series <= 80:
            val = third
        elif rsi_series > 80:
            val = third * 0.5  # 過熱警戒
        else:
            val = third * (rsi_series / 50)
        momentum_score = ComponentScore("rsi_momentum", third, val, "computed",
                                         f"rsi={rsi_series:.1f}, dow_trend={trend}")
    return [trend_score, proximity_score, momentum_score]


@dataclass
class ScoreResult:
    code: str
    date: str
    components: list[ComponentScore]
    points_possible_total: float
    points_computed_total: float  # 評価できた要素の満点合計
    points_earned_total: float    # 評価できた要素の獲得点合計
    data_completeness_pct: float  # points_computed_total / points_possible_total * 100
    score_on_computed_basis: float  # 評価できた範囲だけで100点満点に換算した点数
    rank: str


def rank_for(score_0_100: float) -> str:
    for label, low, high in RANKS:
        if low <= score_0_100 <= high:
            return label
    return "C"


def aggregate_score(
    bars: list[dict],
    *,
    float_data: FloatData | None = None,
    earnings_event: EarningsEvent | None = None,
    material_event: MaterialEvent | None = None,
    supply_demand_points: float = 40.0,
    fundamentals_points: float = 30.0,
    technical_points: float = 30.0,
) -> ScoreResult:
    components: list[ComponentScore] = []
    components += supply_demand_score(bars, float_data, total_points=supply_demand_points)
    components += fundamentals_score(earnings_event, material_event, total_points=fundamentals_points)
    components += technical_score(bars, total_points=technical_points)

    possible_total = sum(c.points_possible for c in components)
    computed = [c for c in components if c.status == "computed" and c.points_earned is not None]
    computed_possible_total = sum(c.points_possible for c in computed)
    earned_total = sum(c.points_earned for c in computed)

    completeness = (computed_possible_total / possible_total * 100) if possible_total else 0.0
    score_on_computed_basis = (earned_total / computed_possible_total * 100) if computed_possible_total else 0.0

    return ScoreResult(
        code=bars[-1]["code"] if bars else "",
        date=bars[-1]["date"] if bars else "",
        components=components,
        points_possible_total=possible_total,
        points_computed_total=computed_possible_total,
        points_earned_total=earned_total,
        data_completeness_pct=completeness,
        score_on_computed_basis=score_on_computed_basis,
        rank=rank_for(score_on_computed_basis) if computed_possible_total > 0 else "評価不能",
    )
