import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jquants_strategy_a_build as jsa


def bar(date, o, h, l, c):
    return {"date": date, "code": "T", "open": o, "high": h, "low": l, "close": c, "volume": 1000}


class ComputePriceReactionTests(unittest.TestCase):
    def test_after_close_disclosure_reacts_next_session(self):
        bars = [
            bar("2026-01-05", 100, 101, 99, 100),
            bar("2026-01-06", 95, 103, 94, 102),   # 開示翌営業日(寄付き95)
            bar("2026-01-07", 102, 106, 101, 105),
            bar("2026-01-08", 105, 108, 104, 107),
        ]
        # 2026-01-05の16:00(後場引け後)の開示 -> 翌営業日(2026-01-06)の寄付きが起点
        reaction = jsa.compute_price_reaction(bars, "2026-01-05", "16:00:00")
        self.assertEqual(reaction["entry_date"], "2026-01-06")
        self.assertAlmostEqual(reaction["gap_pct_at_open"], (95 - 100) / 100 * 100, places=4)
        self.assertAlmostEqual(reaction["return_pct_1_session"], (102 - 95) / 95 * 100, places=4)

    def test_returns_none_when_no_future_bars_exist(self):
        bars = [bar("2026-01-05", 100, 101, 99, 100)]
        reaction = jsa.compute_price_reaction(bars, "2026-01-05", "16:00:00")
        self.assertIsNone(reaction)  # 翌営業日のバーが無い(捏造しない)

    def test_missing_session_ahead_returns_none_for_that_field_only(self):
        bars = [
            bar("2026-01-05", 100, 101, 99, 100),
            bar("2026-01-06", 95, 103, 94, 102),
        ]
        reaction = jsa.compute_price_reaction(bars, "2026-01-05", "16:00:00")
        self.assertIsNotNone(reaction["return_pct_1_session"])
        self.assertIsNone(reaction["return_pct_3_sessions"])  # データが無い範囲


if __name__ == "__main__":
    unittest.main()
