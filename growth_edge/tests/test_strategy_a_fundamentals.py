import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import strategy_a_fundamentals as saf


def make_row(disc_date, disc_time, cur_per_type, cur_per_st, cur_fy_end, sales, op, np, fnp):
    return {
        "DiscDate": disc_date, "DiscTime": disc_time, "CurPerType": cur_per_type,
        "CurPerSt": cur_per_st, "CurFYEn": cur_fy_end,
        "Sales": str(sales), "OP": str(op), "NP": str(np), "EPS": "",
        "FNP": str(fnp) if fnp is not None else "",
    }


class GuidanceSurpriseTests(unittest.TestCase):
    def test_surprise_uses_prior_disclosures_asof_forecast(self):
        # 直前開示(FY予想=1000万円)に対して、今回のFY実績が1200万円だった場合の
        # サプライズは +20%。
        rows = [
            make_row("2025-05-10", "15:00:00", "1Q", "2025-01-01", "2025-12-31", 100, 10, 5, 10_000_000),
            make_row("2025-11-10", "15:00:00", "FY", "2025-01-01", "2025-12-31", 500, 80, 12_000_000, 11_000_000),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertAlmostEqual(events[1].guidance_surprise_pct, 20.0, places=4)

    def test_no_surprise_when_fiscal_year_differs(self):
        # 直前開示が別のFYの予想だった場合は比較しない(異なる期間を混同しない)。
        rows = [
            make_row("2025-05-10", "15:00:00", "1Q", "2024-01-01", "2024-12-31", 100, 10, 5, 9_000_000),
            make_row("2025-11-10", "15:00:00", "FY", "2025-01-01", "2025-12-31", 500, 80, 12_000_000, 11_000_000),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[1].guidance_surprise_pct)


class UpwardRevisionTests(unittest.TestCase):
    def test_detects_upward_revision_within_same_fiscal_year(self):
        rows = [
            make_row("2025-05-10", "15:00:00", "1Q", "2025-01-01", "2025-12-31", 100, 10, 5, 10_000_000),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 250, 40, 20, 12_000_000),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertTrue(events[1].is_upward_revision)


class YoyGrowthTests(unittest.TestCase):
    def test_matches_same_period_type_exactly_one_fiscal_year_earlier(self):
        rows = [
            make_row("2023-08-10", "15:00:00", "2Q", "2023-01-01", "2023-12-31", 80, 8, 4, None),
            make_row("2024-08-10", "15:00:00", "2Q", "2024-01-01", "2024-12-31", 100, 10, 5, None),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        # 2025-08-10の前年同期は2024-08-10(CurPerSt年=2024)。2023-08-10
        # (2年前)を誤って使わない。
        self.assertAlmostEqual(events[2].yoy_sales_growth_pct, 50.0, places=4)  # (150-100)/100*100

    def test_returns_none_when_no_prior_year_same_period_exists(self):
        rows = [make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None)]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[0].yoy_sales_growth_pct)


class AfterMarketCloseTests(unittest.TestCase):
    def test_handles_hhmmss_time_format_without_crashing(self):
        # J-QuantsのDiscTimeは"HH:MM:SS"形式(例: "12:00:00")。
        rows = [make_row("2025-08-04", "16:00:00", "2Q", "2025-01-01", "2025-12-31", 100, 10, 5, None)]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNotNone(events[0].is_after_market_close)
        self.assertTrue(events[0].is_after_market_close)  # 16:00は後場引け(15:30)後


class OpAcceleratingTests(unittest.TestCase):
    def test_detects_acceleration_vs_prior_same_period(self):
        rows = [
            make_row("2024-08-10", "15:00:00", "2Q", "2024-01-01", "2024-12-31", 100, 10, 5, None),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None),
            make_row("2026-08-10", "15:00:00", "2Q", "2026-01-01", "2026-12-31", 300, 60, 30, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        # 2025: OP yoy = (20-10)/10=100%。2026: OP yoy = (60-20)/20=200%。加速している。
        self.assertTrue(saf.is_op_accelerating(events, 2))


if __name__ == "__main__":
    unittest.main()
