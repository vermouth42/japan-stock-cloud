import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import monte_carlo as mc


class MonteCarloTests(unittest.TestCase):
    def test_empty_trades_returns_warning(self):
        result = mc.run_monte_carlo([], initial_capital_jpy=1_000_000, target_capital_jpy=10_000_000)
        self.assertTrue(result.trade_count_warning)

    def test_all_positive_trades_never_ruin(self):
        result = mc.run_monte_carlo([1000, 2000, 1500], initial_capital_jpy=1_000_000,
                                     target_capital_jpy=10_000_000, n_simulations=200)
        self.assertEqual(result.prob_ruin, 0.0)

    def test_gap_risk_increases_ruin_probability(self):
        pnls = [-50_000, -40_000, 60_000, 55_000, -45_000] * 10
        no_gap = mc.run_monte_carlo(pnls, initial_capital_jpy=1_000_000, target_capital_jpy=10_000_000,
                                     n_simulations=500, seed=1)
        with_gap = mc.run_monte_carlo(pnls, initial_capital_jpy=1_000_000, target_capital_jpy=10_000_000,
                                       n_simulations=500, seed=1, gap_risk_prob=0.9,
                                       gap_risk_extra_loss_multiple=5.0)
        self.assertGreaterEqual(with_gap.prob_ruin, no_gap.prob_ruin)
        self.assertTrue(with_gap.gap_risk_applied)
        self.assertFalse(no_gap.gap_risk_applied)

    def test_block_bootstrap_preserves_block_size(self):
        result = mc.run_monte_carlo([100, -200, 300], initial_capital_jpy=1_000_000,
                                     target_capital_jpy=10_000_000, n_simulations=10, block_size=3)
        self.assertEqual(result.block_size, 3)

    def test_trades_to_target_is_distinct_from_calendar_days(self):
        # 取引回数(median_trades_to_target)と、カレンダー日数換算(estimated_calendar_days_to_target)
        # が別の値として報告されることを確認する(指示書「取引回数と営業日数を区別する」)。
        pnls = [60_000] * 50  # 毎回必ず勝つ単純なケースで到達取引数を確定させる
        no_conversion = mc.run_monte_carlo(pnls, initial_capital_jpy=1_000_000,
                                            target_capital_jpy=1_300_000, n_simulations=10)
        with_conversion = mc.run_monte_carlo(pnls, initial_capital_jpy=1_000_000,
                                              target_capital_jpy=1_300_000, n_simulations=10,
                                              avg_calendar_days_per_trade=14.0)
        self.assertIsNone(no_conversion.estimated_calendar_days_to_target)
        self.assertIsNotNone(with_conversion.median_trades_to_target)
        self.assertIsNotNone(with_conversion.estimated_calendar_days_to_target)
        self.assertEqual(with_conversion.estimated_calendar_days_to_target,
                          with_conversion.median_trades_to_target * 14.0)
        self.assertNotEqual(with_conversion.median_trades_to_target,
                             with_conversion.estimated_calendar_days_to_target)


if __name__ == "__main__":
    unittest.main()
