import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import execution_model as em


class ExecutionModelTests(unittest.TestCase):
    def test_commission_is_proportional(self):
        cfg = em.ExecutionConfig(commission_rate=0.001)
        self.assertAlmostEqual(em.commission(1_000_000, cfg), 1_000)

    def test_slippage_hurts_buyer_and_seller(self):
        cfg = em.ExecutionConfig(slippage_bps=10)
        buy = em.apply_slippage(1000, cfg, "buy")
        sell = em.apply_slippage(1000, cfg, "sell")
        self.assertGreater(buy, 1000)
        self.assertLess(sell, 1000)

    def test_same_bar_conservative_resolution_prefers_stop(self):
        bar = {"open": 100, "high": 120, "low": 80, "close": 110}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=115)
        self.assertEqual(result.exit_reason, "stop")
        self.assertEqual(result.exit_price, 90)

    def test_same_bar_target_only(self):
        bar = {"open": 100, "high": 120, "low": 95, "close": 110}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=115)
        self.assertEqual(result.exit_reason, "target")

    def test_same_bar_neither_hit_returns_close(self):
        bar = {"open": 100, "high": 105, "low": 98, "close": 102}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=115)
        self.assertEqual(result.exit_reason, "none")
        self.assertEqual(result.exit_price, 102)

    def test_margin_interest_scales_with_holding_days(self):
        cfg = em.ExecutionConfig(margin_annual_rate=0.0365)  # 1%/day for easy math
        interest_1d = em.margin_interest(1_000_000, 1, cfg)
        interest_5d = em.margin_interest(1_000_000, 5, cfg)
        self.assertAlmostEqual(interest_5d, interest_1d * 5)


if __name__ == "__main__":
    unittest.main()
