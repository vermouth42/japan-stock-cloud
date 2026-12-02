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
        # 新基準(15:30引け)の時期、平日(2024-12-02は月曜日): 15:10はまだ取引時間中。
        self.assertFalse(mcal.is_after_market_close("2024-12-02", "15:10"))

    def test_disclosure_at_1530_is_exactly_close_after_extension(self):
        self.assertTrue(mcal.is_after_market_close("2024-12-02", "15:30"))


class HolidayAndSessionTests(unittest.TestCase):
    def test_weekend_is_holiday(self):
        self.assertTrue(mcal.is_market_holiday(date(2024, 12, 1)))  # 日曜日

    def test_weekday_is_not_holiday(self):
        self.assertFalse(mcal.is_market_holiday(date(2024, 12, 2)))  # 月曜日

    def test_year_end_is_holiday(self):
        self.assertTrue(mcal.is_market_holiday(date(2024, 12, 31)))
        self.assertTrue(mcal.is_market_holiday(date(2025, 1, 2)))

    def test_disclosure_on_holiday_treated_as_after_close(self):
        self.assertTrue(mcal.is_after_market_close("2024-12-01", "10:00"))  # 日曜日

    def test_session_classification_covers_full_day(self):
        weekday = date(2024, 12, 2)
        self.assertEqual(mcal.session_at(weekday, "08:00"), "pre_market")
        self.assertEqual(mcal.session_at(weekday, "10:00"), "morning_session")
        self.assertEqual(mcal.session_at(weekday, "12:00"), "lunch_break")
        self.assertEqual(mcal.session_at(weekday, "14:00"), "afternoon_session")
        self.assertEqual(mcal.session_at(weekday, "16:00"), "after_hours")
        self.assertEqual(mcal.session_at(date(2024, 12, 1), "10:00"), "holiday")

    def test_next_trading_day_skips_weekend(self):
        friday = date(2024, 11, 29)
        self.assertEqual(mcal.next_trading_day(friday), date(2024, 12, 2))  # 月曜日へ


if __name__ == "__main__":
    unittest.main()
