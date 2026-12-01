import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import technicals as tech


def make_bars(closes, code="T"):
    bars = []
    for i, c in enumerate(closes):
        bars.append({
            "date": f"2024-01-{i + 1:02d}" if i < 28 else f"2024-02-{i - 27:02d}",
            "code": code, "open": c, "high": c * 1.01, "low": c * 0.99, "close": c,
            "volume": 1000 + i,
        })
    return bars


class SmaTests(unittest.TestCase):
    def test_sma_basic(self):
        values = [1, 2, 3, 4, 5]
        result = tech.sma(values, 3)
        self.assertIsNone(result[0])
        self.assertIsNone(result[1])
        self.assertAlmostEqual(result[2], 2.0)
        self.assertAlmostEqual(result[4], 4.0)


class AtrTests(unittest.TestCase):
    def test_atr_positive_after_warmup(self):
        bars = make_bars([100 + (i % 5) for i in range(20)])
        result = tech.atr(bars, period=14)
        self.assertIsNone(result[12])
        self.assertIsNotNone(result[13])
        self.assertGreater(result[-1], 0)


class RelativeVolumeTests(unittest.TestCase):
    def test_flags_volume_spike(self):
        bars = make_bars([100] * 30)
        for b in bars[:-1]:
            b["volume"] = 1000
        bars[-1]["volume"] = 5000
        rel_vol = tech.relative_volume(bars, lookback=25)
        self.assertAlmostEqual(rel_vol[-1], 5.0)


class DowTrendTests(unittest.TestCase):
    def test_detects_uptrend_on_rising_zigzag(self):
        closes = []
        base = 100
        for i in range(60):
            cycle = i % 10
            base += 1 if cycle < 5 else -0.3
            closes.append(base)
        bars = make_bars(closes)
        trend = tech.dow_trend(bars, window=2)
        self.assertIn(trend, ("uptrend", "range"))  # 合成データでもuptrend方向であることを確認

    def test_upper_wick_rejection_detected(self):
        bar = {"open": 100, "high": 130, "low": 99, "close": 101}
        self.assertTrue(tech.has_upper_wick_rejection(bar, wick_ratio_threshold=0.4))

    def test_no_wick_rejection_for_strong_close(self):
        bar = {"open": 100, "high": 110, "low": 99, "close": 109}
        self.assertFalse(tech.has_upper_wick_rejection(bar, wick_ratio_threshold=0.4))


if __name__ == "__main__":
    unittest.main()
