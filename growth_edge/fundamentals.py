"""ファンダメンタルズ・材料スコア(指示書5章、30点)。

決算発表日時・市場予想・会社予想・公式材料の発表時刻を自動取得できる無料・無契約の
データ源は、本セッションのデータ監査(DATA_AUDIT.md)で見つかっていない。したがって
本モジュールは「データが与えられれば計算する」関数群として実装し、データが無い場合は
欠損(missing)として明示する。捏造はしない。

与えるデータの例:
  - EarningsEvent: 決算発表(時刻、実績、会社予想、市場予想)
  - MaterialEvent: 政策・IR等の公式材料(発表時刻、テーマ、企業の実事業との関連度)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class EarningsEvent:
    announced_at: datetime
    actual_value: float | None = None
    consensus_estimate: float | None = None   # 市場予想(取得できれば)
    company_guidance: float | None = None      # 会社予想

    def surprise_pct_vs_consensus(self) -> float | None:
        if self.actual_value is None or self.consensus_estimate in (None, 0):
            return None
        return (self.actual_value - self.consensus_estimate) / abs(self.consensus_estimate) * 100

    def surprise_pct_vs_guidance(self) -> float | None:
        """市場予想が取得できない場合の別戦略(指示書4章)。会社予想比較。"""
        if self.actual_value is None or self.company_guidance in (None, 0):
            return None
        return (self.actual_value - self.company_guidance) / abs(self.company_guidance) * 100


@dataclass
class MaterialEvent:
    announced_at: datetime
    theme: str
    business_relevance_score: float | None = None  # 0-1。人による評価が前提(自動化未接続)


@dataclass
class ComponentScore:
    name: str
    points_possible: float
    points_earned: float | None  # Noneは「データ欠損のため評価不能」
    status: str  # "computed" | "missing_data"
    note: str = ""


def earnings_surprise_score(event: EarningsEvent | None, *, max_points: float,
                             surprise_threshold_pct: float = 20.0) -> ComponentScore:
    if event is None:
        return ComponentScore("earnings_surprise", max_points, None, "missing_data",
                               "決算イベントデータ未接続")
    surprise = event.surprise_pct_vs_consensus()
    basis = "consensus"
    if surprise is None:
        surprise = event.surprise_pct_vs_guidance()
        basis = "company_guidance"
    if surprise is None:
        return ComponentScore("earnings_surprise", max_points, None, "missing_data",
                               "実績値・予想値のいずれかが欠損")
    ratio = min(max(surprise / surprise_threshold_pct, 0.0), 2.0) / 2.0
    return ComponentScore("earnings_surprise", max_points, max_points * ratio, "computed",
                           f"basis={basis}, surprise_pct={surprise:.1f}")


def material_relevance_score(event: MaterialEvent | None, *, max_points: float) -> ComponentScore:
    if event is None or event.business_relevance_score is None:
        return ComponentScore("material_relevance", max_points, None, "missing_data",
                               "公式材料と実事業の関連性データ未接続(人による評価が前提)")
    score = max_points * max(0.0, min(event.business_relevance_score, 1.0))
    return ComponentScore("material_relevance", max_points, score, "computed")


def fundamentals_score(
    earnings_event: EarningsEvent | None,
    material_event: MaterialEvent | None,
    *,
    total_points: float = 30.0,
) -> list[ComponentScore]:
    half = total_points / 2
    return [
        earnings_surprise_score(earnings_event, max_points=half),
        material_relevance_score(material_event, max_points=half),
    ]
