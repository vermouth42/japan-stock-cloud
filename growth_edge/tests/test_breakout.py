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


class Ver87NewConditionTests(unittest.TestCase):
    """Ver.8.7で追加した年初来高値モード・カップウィズハンドル・相対強度フィルタの
    配線(breakout.py↔technicals.py)を確認する(各指標自体の単体テストは
    test_technicals.pyで実施済み。ここでは組み合わせたときの挙動のみ確認する)。
    """

    def test_year_to_date_mode_produces_signals_without_crashing(self):
        bars = make_trending_bars(breakout_at_end=True)
        signals = bo.detect_breakout_signals(bars, breakout_mode="year_to_date")
        self.assertGreater(len(signals), 0)

    def test_cup_with_handle_filter_rejects_pure_uptrend_noise(self):
        # 単純な右肩上がりのノイズ系列にはU字+ハンドルの形が無いため、
        # require_cup_with_handle=Trueは全て除外するはず。
        bars = make_trending_bars(breakout_at_end=True)
        signals = bo.detect_breakout_signals(bars, require_cup_with_handle=True)
        self.assertEqual(len(signals), 0)

    def test_relative_strength_filter_excludes_when_benchmark_is_unbeatable(self):
        bars = make_trending_bars(breakout_at_end=True)
        impossible_benchmark = {b["date"]: 1_000_000.0 * (1.5 ** i) for i, b in enumerate(bars)}
        signals = bo.detect_breakout_signals(
            bars, min_relative_strength=1.0, benchmark_bars_by_date=impossible_benchmark)
        self.assertEqual(len(signals), 0)

    def test_relative_strength_filter_passes_when_benchmark_is_flat(self):
        bars = make_trending_bars(breakout_at_end=True)
        flat_benchmark = {b["date"]: 1000.0 for b in bars}
        baseline = bo.detect_breakout_signals(bars)
        signals = bo.detect_breakout_signals(
            bars, min_relative_strength=1.0, benchmark_bars_by_date=flat_benchmark)
        self.assertEqual(len(signals), len(baseline))

    def test_relative_strength_filter_disabled_without_benchmark_data(self):
        # benchmark_bars_by_dateを渡さなければ、min_relative_strengthを指定しても
        # 捏造データで代替せずフィルタ自体を無効化する。
        bars = make_trending_bars(breakout_at_end=True)
        baseline = bo.detect_breakout_signals(bars)
        signals = bo.detect_breakout_signals(bars, min_relative_strength=1.0, benchmark_bars_by_date=None)
        self.assertEqual(len(signals), len(baseline))


if __name__ == "__main__":
    unittest.main()
