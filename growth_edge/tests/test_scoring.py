import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scoring


def make_bars(n=220, code="T"):
    bars = []
    price = 1000.0
    for i in range(n):
        price *= 1.002
        bars.append({
            "date": f"2024-{1 + i // 28:02d}-{1 + i % 28:02d}",
            "code": code, "open": price, "high": price * 1.01, "low": price * 0.99,
            "close": price, "volume": 10000,
        })
    return bars


class AggregateScoreTests(unittest.TestCase):
    def test_missing_fundamentals_and_float_marked_missing_not_zero(self):
        bars = make_bars()
        result = scoring.aggregate_score(bars)
        missing = [c for c in result.components if c.status == "missing_data"]
        self.assertTrue(any(c.name == "earnings_surprise" for c in missing))
        self.assertTrue(any(c.name == "material_relevance" for c in missing))
        # データ欠損要素は0点として合計に混ぜず、completenessに反映されること。
        self.assertLess(result.data_completeness_pct, 100.0)
        self.assertGreater(result.points_computed_total, 0.0)

    def test_score_on_computed_basis_is_0_to_100(self):
        bars = make_bars()
        result = scoring.aggregate_score(bars)
        self.assertGreaterEqual(result.score_on_computed_basis, 0.0)
        self.assertLessEqual(result.score_on_computed_basis, 100.0)

    def test_rank_for_boundaries(self):
        self.assertEqual(scoring.rank_for(95), "S+")
        self.assertEqual(scoring.rank_for(90), "S")
        self.assertEqual(scoring.rank_for(64), "C")
        self.assertEqual(scoring.rank_for(65), "B")

    def test_insufficient_history_returns_unevaluable(self):
        bars = make_bars(n=50)  # MA200に満たない
        result = scoring.aggregate_score(bars)
        technical_components = [c for c in result.components
                                 if c.name in ("ma_trend_alignment", "52week_high_proximity", "rsi_momentum",
                                               "technical")]
        self.assertTrue(all(c.status == "missing_data" for c in technical_components))


if __name__ == "__main__":
    unittest.main()
