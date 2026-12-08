import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import risk_manager as rm


def make_risk_cfg(**overrides):
    base = dict(
        initial_capital_jpy=1_000_000, risk_per_trade_pct=2.0, min_risk_reward=2.0,
        target_risk_reward=3.0, lot_size=100, daily_loss_stop_pct=4.0,
        weekly_loss_stop_pct=6.0, max_concurrent_positions=2,
        max_total_planned_risk_pct=4.0, max_drawdown_stop_pct=10.0,
    )
    base.update(overrides)
    return rm.RiskConfig(**base)


class SizePositionTests(unittest.TestCase):
    def test_caps_risk_at_configured_percent_and_rounds_to_lot(self):
        cfg = make_risk_cfg()
        plan = rm.size_position(1_000_000, entry_price=1000, stop_price=950, risk=cfg)
        # max risk = 1,000,000 * 2% = 20,000円。stop_distance=50。raw shares=400 -> already lot-aligned.
        self.assertEqual(plan.shares, 400)
        self.assertLessEqual(plan.planned_risk_jpy, 20_000)
        self.assertEqual(plan.shares % cfg.lot_size, 0)

    def test_rejects_when_rounds_to_zero_lots(self):
        cfg = make_risk_cfg()
        plan = rm.size_position(1_000_000, entry_price=1000, stop_price=999, risk=cfg)
        # max risk=20,000, stop_distance=1 -> raw shares=20,000 but lot rounding still fine;
        # use a tiny equity instead to force zero.
        plan2 = rm.size_position(100, entry_price=1000, stop_price=950, risk=cfg)
        self.assertEqual(plan2.shares, 0)
        self.assertIsNotNone(plan2.rejected_reason)

    def test_rejects_when_stop_above_entry(self):
        cfg = make_risk_cfg()
        plan = rm.size_position(1_000_000, entry_price=1000, stop_price=1000, risk=cfg)
        self.assertEqual(plan.shares, 0)
        self.assertIsNotNone(plan.rejected_reason)


class TradingHaltTests(unittest.TestCase):
    def test_halts_on_daily_loss_stop(self):
        cfg = make_risk_cfg()
        state = rm.PortfolioState(equity_jpy=960_000, peak_equity_jpy=1_000_000,
                                   realized_pnl_today_jpy=-40_000)
        result = rm.check_trading_halt(state, cfg)
        self.assertTrue(result.halted)
        self.assertTrue(any("daily loss" in r for r in result.reasons))

    def test_halts_on_drawdown_stop(self):
        cfg = make_risk_cfg()
        state = rm.PortfolioState(equity_jpy=890_000, peak_equity_jpy=1_000_000)
        result = rm.check_trading_halt(state, cfg)
        self.assertTrue(result.halted)

    def test_halts_on_max_concurrent_positions(self):
        cfg = make_risk_cfg()
        state = rm.PortfolioState(equity_jpy=1_000_000, peak_equity_jpy=1_000_000, open_positions=2)
        result = rm.check_trading_halt(state, cfg)
        self.assertTrue(result.halted)

    def test_no_halt_when_within_limits(self):
        cfg = make_risk_cfg()
        state = rm.PortfolioState(equity_jpy=1_000_000, peak_equity_jpy=1_000_000)
        result = rm.check_trading_halt(state, cfg)
        self.assertFalse(result.halted)


class GuardrailTests(unittest.TestCase):
    def test_rejects_averaging_down(self):
        cfg = make_risk_cfg()
        self.assertTrue(rm.reject_averaging_down(cfg, is_adding_to_losing_position=True))
        self.assertFalse(rm.reject_averaging_down(cfg, is_adding_to_losing_position=False))

    def test_rejects_widening_stop_for_long(self):
        cfg = make_risk_cfg()
        self.assertTrue(rm.reject_stop_widening(cfg, original_stop=950, new_stop=900, is_long=True))
        self.assertFalse(rm.reject_stop_widening(cfg, original_stop=950, new_stop=960, is_long=True))


class MarginConfigDefaultsTests(unittest.TestCase):
    """第2回独立監査準備指示1章「SBI証券の信用余力計算を訂正」の回帰テスト。"""

    def test_default_margin_multiple_uses_sbi_official_31_percent_ratio(self):
        cfg = make_risk_cfg()
        self.assertAlmostEqual(cfg.margin_multiple, 1 / 0.31, places=8)

    def test_from_config_default_margin_multiple_uses_31_percent(self):
        cfg = rm.RiskConfig.from_config({"capital": {
            "initial_jpy": 1_000_000, "risk_per_trade_pct": 2.0, "min_risk_reward": 2.0,
            "target_risk_reward": 3.0, "lot_size": 100, "daily_loss_stop_pct": 4.0,
            "weekly_loss_stop_pct": 6.0, "max_concurrent_positions": 2,
            "max_total_planned_risk_pct": 4.0, "max_drawdown_stop_pct": 10.0,
        }})
        self.assertAlmostEqual(cfg.margin_multiple, 1 / 0.31, places=8)

    def test_default_margin_floor_and_single_order_cap_match_sbi_official_values(self):
        cfg = make_risk_cfg()
        self.assertEqual(cfg.margin_minimum_deposit_jpy, 300_000)
        self.assertEqual(cfg.margin_max_single_order_jpy, 100_000_000)


if __name__ == "__main__":
    unittest.main()
