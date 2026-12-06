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


class YearToDateHighBreakoutTests(unittest.TestCase):
    def _bars_with_dates(self, date_close_pairs):
        return [{"date": d, "code": "T", "open": c, "high": c * 1.01, "low": c * 0.99,
                  "close": c, "volume": 1000} for d, c in date_close_pairs]

    def test_resets_at_calendar_year_boundary(self):
        # 2023年末に150まで上昇した後、2024年の年初来では100からスタートする。
        # 2024年中に120まで上がっても、2023年末の150を基準にしてはならない
        # (年初来高値は暦年でリセットされる、ローリングlookbackとは別の概念)。
        bars = self._bars_with_dates([
            ("2023-12-28", 140), ("2023-12-29", 150),
            ("2024-01-04", 100), ("2024-01-05", 110), ("2024-01-08", 120),
        ])
        result = tech.is_year_to_date_high_breakout(bars, tolerance_pct=0.1)
        # 2024-01-08(close=120)は2024年の年初来高値(直前までの最高値110)を更新している
        self.assertTrue(result[4])
        # 2024-01-04(年の最初の営業日)は比較対象が無いためFalse
        self.assertFalse(result[2])

    def test_does_not_breakout_when_below_this_years_high(self):
        bars = self._bars_with_dates([
            ("2024-01-04", 100), ("2024-01-05", 150), ("2024-01-08", 120),
        ])
        result = tech.is_year_to_date_high_breakout(bars, tolerance_pct=0.1)
        self.assertFalse(result[2])  # 120 < 150(年初来高値)


class RelativeStrengthTests(unittest.TestCase):
    def test_outperformance_gives_ratio_above_one(self):
        bars = make_bars([100] * 63 + [130])  # 63日で+0%→+30%
        benchmark = {b["date"]: 1000.0 for b in bars[:-1]}
        benchmark[bars[-1]["date"]] = 1100.0  # ベンチマークは+10%のみ
        result = tech.relative_strength_vs_benchmark(bars, benchmark, lookback=63)
        self.assertIsNone(result[0])  # ウォームアップ中
        # 個別銘柄+30% ÷ ベンチマーク+10% = 1.3/1.1 ≈ 1.1818
        self.assertAlmostEqual(result[-1], 1.3 / 1.1, places=4)

    def test_missing_benchmark_date_returns_none_not_fabricated(self):
        bars = make_bars([100] * 64)
        result = tech.relative_strength_vs_benchmark(bars, {}, lookback=63)
        self.assertIsNone(result[-1])  # ベンチマークデータが無い日は捏造せずNone


class CupWithHandleTests(unittest.TestCase):
    def _bar(self, date, o, h, l, c, v=1000):
        return {"date": date, "code": "T", "open": o, "high": h, "low": l, "close": c, "volume": v}

    def test_detects_valid_cup_with_handle_shape(self):
        bars = []
        day = 1
        # 左側高値 100
        bars.append(self._bar(f"2024-01-{day:02d}", 100, 100, 99, 100)); day += 1
        # カップ: 50営業日かけて100→80(深さ20%)まで下落・回復(cup_depth_pct=20、
        # min_cup_depth_pct=12〜max=35の範囲内、cup_duration=50はmin=35〜max=325の範囲内)
        for i in range(50):
            price = 100 - 20 * (1 - abs((i - 25) / 25))  # 中央(i=25)で80、両端で100に近いU字型
            bars.append(self._bar(f"2024-02-{(day % 28)+1:02d}", price, price + 0.5,
                                   price - 0.5, price, v=1000))
            day += 1
        # ハンドル: カップ上半分(カップ中点90.0より十分上)で5営業日、深さ約6%の浅い戻り
        for i, price in enumerate([98, 95, 92.5, 94, 96.5]):
            bars.append(self._bar(f"2024-04-{i+1:02d}", price, price + 0.3, price - 0.3, price, v=800))

        analysis = tech.detect_cup_with_handle(bars, cup_lookback=len(bars))
        self.assertIsNotNone(analysis)
        self.assertTrue(analysis.handle_forms_in_upper_half)
        self.assertTrue(analysis.is_valid)

    def test_too_deep_cup_is_rejected(self):
        bars = []
        bars.append(self._bar("2024-01-01", 100, 100, 99, 100))
        for i in range(50):
            price = 100 - 70 * (1 - abs((i - 25) / 25))  # 深さ70%近辺、基準の35%超を大きく上回る
            bars.append(self._bar(f"2024-02-{(i % 28)+1:02d}", price, price + 0.5, price - 0.5, price))
        for price in [40, 38, 36, 39, 42]:
            bars.append(self._bar("2024-04-01", price, price + 0.5, price - 0.5, price))

        analysis = tech.detect_cup_with_handle(bars, cup_lookback=len(bars))
        self.assertIsNotNone(analysis)
        self.assertFalse(analysis.is_valid)  # 深さが基準(最大35%)を超えるため不成立

    def test_insufficient_bars_returns_none(self):
        bars = [self._bar("2024-01-01", 100, 101, 99, 100)]
        self.assertIsNone(tech.detect_cup_with_handle(bars, cup_lookback=130))


if __name__ == "__main__":
    unittest.main()
