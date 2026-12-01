import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backtest as bt
import execution_model as em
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


class FakeSignal:
    def __init__(self, date, code, entry_price, stop_price):
        self.date, self.code = date, code
        self.entry_price, self.stop_price = entry_price, stop_price


def make_bars(prices, code="T"):
    bars = []
    for i, c in enumerate(prices):
        bars.append({
            "date": f"2024-{1 + i // 28:02d}-{1 + i % 28:02d}",
            "code": code, "open": c, "high": c * 1.02, "low": c * 0.98, "close": c, "volume": 1000,
        })
    return bars


class RunBacktestTests(unittest.TestCase):
    def test_target_hit_produces_winning_trade(self):
        prices = [1000] * 3 + [1300] * 5  # entry ~1000, jumps straight to target
        bars = make_bars(prices)
        sig = FakeSignal(date=bars[1]["date"], code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg())
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertGreater(trade.pnl_jpy, 0)
        self.assertEqual(trade.exit_reason, "target")

    def test_stop_hit_produces_losing_trade(self):
        prices = [1000] * 3 + [900] * 5  # entry ~1000, drops straight to stop
        bars = make_bars(prices)
        sig = FakeSignal(date=bars[1]["date"], code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg())
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertLess(trade.pnl_jpy, 0)
        self.assertEqual(trade.exit_reason, "stop")

    def test_respects_max_concurrent_positions(self):
        bars_a = make_bars([1000] * 10, code="A")
        bars_b = make_bars([1000] * 10, code="B")
        bars_c = make_bars([1000] * 10, code="C")
        signals = [
            FakeSignal(bars_a[1]["date"], "A", 1000, 950),
            FakeSignal(bars_b[1]["date"], "B", 1000, 950),
            FakeSignal(bars_c[1]["date"], "C", 1000, 950),
        ]
        cfg = make_risk_cfg(max_concurrent_positions=2)
        result = bt.run_backtest(signals, {"A": bars_a, "B": bars_b, "C": bars_c}, risk_cfg=cfg)
        max_open = max(p["open_positions"] for p in result.equity_curve)
        self.assertLessEqual(max_open, 2)

    def test_forced_exit_after_max_holding_sessions(self):
        prices = [1000] * 12  # stays flat, never hits stop or target
        bars = make_bars(prices)
        sig = FakeSignal(date=bars[1]["date"], code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(), max_holding_sessions=5)
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0].exit_reason, "time_exit")
        self.assertEqual(result.trades[0].holding_sessions, 5)


class MetricsTests(unittest.TestCase):
    def test_compute_metrics_on_empty_trades(self):
        metrics = bt.compute_metrics([], [{"date": "2024-01-01", "equity_jpy": 1_000_000}],
                                      initial_capital_jpy=1_000_000)
        self.assertEqual(metrics["trade_count"], 0)
        self.assertIsNone(metrics["profit_factor"])


if __name__ == "__main__":
    unittest.main()
