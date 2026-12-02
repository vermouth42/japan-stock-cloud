import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import market_calendar as mcal


class MarketCloseTimeTests(unittest.TestCase):
    def test_close_was_15_00_before_extension(self):
        self.assertEqual(mcal.market_close_time(date(2024, 11, 4)), (15, 0))

    def test_close_became_15_30_on_effective_date(self):
        self.assertEqual(mcal.market_close_time(mcal.EXTENDED_HOURS_EFFECTIVE_DATE), (15, 30))

    def test_disclosure_at_1510_is_after_close_before_extension(self):
        # 旧基準(15:00引け)の時期: 15:10は引け後。
        self.assertTrue(mcal.is_after_market_close("2024-10-01", "15:10"))

    def test_disclosure_at_1510_is_before_close_after_extension(self):
        # 新基準(15:30引け)の時期: 15:10はまだ取引時間中。
        self.assertFalse(mcal.is_after_market_close("2024-12-01", "15:10"))

    def test_disclosure_at_1530_is_exactly_close_after_extension(self):
        self.assertTrue(mcal.is_after_market_close("2024-12-01", "15:30"))


if __name__ == "__main__":
    unittest.main()
