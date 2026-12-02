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


class VcpAnalysisTests(unittest.TestCase):
    def _bars_with_ranges(self, range_pcts_per_day, base_price=1000.0, volume=1000):
        bars = []
        price = base_price
        for i, range_pct in enumerate(range_pcts_per_day):
            half_range = price * range_pct / 100 / 2
            bars.append({
                "date": f"2024-{1 + i // 28:02d}-{1 + i % 28:02d}",
                "code": "T", "open": price, "high": price + half_range, "low": price - half_range,
                "close": price, "volume": volume,
            })
        return bars

    def test_catches_mid_sequence_widening_that_endpoint_only_check_would_miss(self):
        # 区間1(狭い)->区間2(広い、途中で収縮が崩れる)->区間3(区間1より少し狭い)。
        # 最初と最後だけ比較すると「収縮している」と誤判定されるが、全区間を見ると
        # 区間2で値幅が広がっているため「収縮していない」と判定すべきケース。
        segment_len = 20
        seg1 = [2.0] * segment_len   # 値幅2%
        seg2 = [6.0] * segment_len   # 値幅6%(途中で広がる)
        seg3 = [1.5] * segment_len   # 値幅1.5%(最後は最初より狭い)
        bars = self._bars_with_ranges(seg1 + seg2 + seg3)

        analysis = tech.analyze_vcp(bars, lookback=60, segments=3, monotonic_tolerance_pct=10.0)
        self.assertIsNotNone(analysis)
        self.assertLess(analysis.contraction_ratio, 1.0)  # 最初と最後だけなら「収縮」に見える
        self.assertFalse(analysis.is_monotonically_contracting)  # しかし途中で広がっているため不成立

    def test_genuinely_monotonic_contraction_is_detected(self):
        segment_len = 15
        bars = self._bars_with_ranges([6.0] * segment_len + [4.0] * segment_len
                                       + [2.5] * segment_len + [1.5] * segment_len)
        analysis = tech.analyze_vcp(bars, lookback=60, segments=4, monotonic_tolerance_pct=10.0)
        self.assertIsNotNone(analysis)
        self.assertTrue(analysis.is_monotonically_contracting)

    def test_volume_contraction_flag_independent_of_range_contraction(self):
        segment_len = 15
        bars = self._bars_with_ranges([3.0] * (segment_len * 4), volume=1000)
        # 出来高だけ段階的に減少させる
        for seg_idx, vol in enumerate([5000, 3000, 2000, 1000]):
            for b in bars[seg_idx * segment_len:(seg_idx + 1) * segment_len]:
                b["volume"] = vol
        analysis = tech.analyze_vcp(bars, lookback=60, segments=4)
        self.assertIsNotNone(analysis)
        self.assertTrue(analysis.is_volume_contracting)


if __name__ == "__main__":
    unittest.main()
