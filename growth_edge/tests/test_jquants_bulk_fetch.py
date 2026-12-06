import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jquants_bulk_fetch as jbf


class TradingDaysTests(unittest.TestCase):
    def test_excludes_weekends(self):
        # 2026-01-03/04は土日
        days = jbf.trading_days("2026-01-01", "2026-01-05")
        self.assertNotIn("2026-01-03", days)
        self.assertNotIn("2026-01-04", days)


class MonthStartTradingDaysTests(unittest.TestCase):
    def test_keeps_only_first_trading_day_per_month(self):
        days = ["2024-09-13", "2024-09-17", "2024-10-01", "2024-10-02"]
        result = jbf.month_start_trading_days(days)
        self.assertEqual(result, ["2024-09-13", "2024-10-01"])


class WeekStartTradingDaysTests(unittest.TestCase):
    def test_keeps_only_first_trading_day_per_iso_week(self):
        # 2024-09-13(金)と2024-09-17(火)は別のISO週。
        days = ["2024-09-13", "2024-09-17", "2024-09-18", "2024-09-23"]
        result = jbf.week_start_trading_days(days)
        self.assertEqual(result, ["2024-09-13", "2024-09-17", "2024-09-23"])

    def test_week_granularity_is_finer_than_month(self):
        # 同じ入力に対し、週次サンプリングは月次サンプリングと同じか、より多くの
        # サンプル点を返す(指示書「月次マスタのみでは不十分」への対応の検証)。
        days = jbf.trading_days("2024-09-01", "2024-12-31")
        monthly = jbf.month_start_trading_days(days)
        weekly = jbf.week_start_trading_days(days)
        self.assertGreater(len(weekly), len(monthly))


class CrossCheckTradingCalendarTests(unittest.TestCase):
    def test_reports_missing_and_unexpected_days(self):
        rng = ("2026-01-01", "2026-01-10")
        expected = jbf.trading_days(*rng)
        # 1日分を欠落させ、1日分を余分に追加した「実際の取得結果」を作る
        actual = expected[1:] + ["2026-01-11"]
        result = jbf.cross_check_trading_calendar(actual, rng)
        self.assertIn(expected[0], result["missing_from_actual"])
        self.assertIn("2026-01-11", result["unexpected_extra_days"])

    def test_perfect_match_reports_no_gaps(self):
        rng = ("2026-01-01", "2026-01-10")
        expected = jbf.trading_days(*rng)
        result = jbf.cross_check_trading_calendar(expected, rng)
        self.assertEqual(result["missing_from_actual"], [])
        self.assertEqual(result["unexpected_extra_days"], [])


if __name__ == "__main__":
    unittest.main()
