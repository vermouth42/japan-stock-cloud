import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import breakout as bo


def make_trending_bars(n=300, code="T", breakout_at_end=True, seed=1):
    rng = random.Random(seed)
    bars = []
    price = 1000.0
    for i in range(n):
        drift = 0.001
        if breakout_at_end and i >= n - 10:
            drift = 0.015
        price *= (1 + drift + rng.uniform(-0.01, 0.01))
        high = price * (1 + abs(rng.uniform(0, 0.008)))
        low = price * (1 - abs(rng.uniform(0, 0.008)))
        open_ = low + (high - low) * rng.random()
        volume = 100000 * (4 if breakout_at_end and i >= n - 10 else 1)
        bars.append({
            "date": f"2024-{1 + i // 28:02d}-{1 + i % 28:02d}",
            "code": code, "open": open_, "high": high, "low": low, "close": price, "volume": volume,
        })
    return bars


class BreakoutDetectionTests(unittest.TestCase):
    def test_detects_signal_on_volume_confirmed_breakout(self):
        bars = make_trending_bars(breakout_at_end=True)
        signals = bo.detect_breakout_signals(bars)
        self.assertGreater(len(signals), 0)
        for sig in signals:
            self.assertLess(sig.stop_price, sig.entry_price)
            self.assertGreaterEqual(sig.relative_volume, 2.0)

    def test_no_signal_without_volume_confirmation(self):
        bars = make_trending_bars(breakout_at_end=True)
        for b in bars[-10:]:
            b["volume"] = 1000  # 出来高の裏付けを無くす
        signals = bo.detect_breakout_signals(bars)
        self.assertEqual(len(signals), 0)

    def test_no_signal_on_flat_series(self):
        bars = make_trending_bars(breakout_at_end=False)
        signals = bo.detect_breakout_signals(bars)
        self.assertEqual(len(signals), 0)

    def test_short_history_returns_no_signals(self):
        bars = make_trending_bars(n=100)
        signals = bo.detect_breakout_signals(bars)
        self.assertEqual(len(signals), 0)


if __name__ == "__main__":
    unittest.main()
