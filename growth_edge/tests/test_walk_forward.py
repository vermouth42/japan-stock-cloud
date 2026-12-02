import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import walk_forward as wf


def daterange(start, end):
    from datetime import date, timedelta
    d = date.fromisoformat(start)
    e = date.fromisoformat(end)
    out = []
    while d <= e:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class TrainTestWindowGenerationTests(unittest.TestCase):
    def test_rolls_cover_full_range_without_gaps(self):
        dates = daterange("2023-01-01", "2026-01-01")
        rolls = wf.generate_train_test_windows(dates, train_months=12, test_months=3)
        self.assertGreater(len(rolls), 0)
        for i in range(1, len(rolls)):
            prior_test_end = rolls[i - 1][3]
            this_train_end = rolls[i][1]
            self.assertEqual(prior_test_end, this_train_end)  # 次の期間への移行が連続している

    def test_expanding_window_keeps_train_start_fixed(self):
        dates = daterange("2023-01-01", "2026-01-01")
        rolls = wf.generate_train_test_windows(dates, train_months=12, test_months=3, expanding=True)
        train_starts = {r[0] for r in rolls}
        self.assertEqual(len(train_starts), 1)  # expanding windowは開始日が全ロール共通

    def test_rolling_window_moves_train_start_forward(self):
        dates = daterange("2023-01-01", "2026-01-01")
        rolls = wf.generate_train_test_windows(dates, train_months=12, test_months=3, expanding=False)
        train_starts = [r[0] for r in rolls]
        self.assertGreater(len(set(train_starts)), 1)  # ローリングは開始日が移動する

    def test_test_period_never_overlaps_its_own_train_period(self):
        dates = daterange("2023-01-01", "2026-01-01")
        rolls = wf.generate_train_test_windows(dates, train_months=12, test_months=3)
        for train_start, train_end, test_start, test_end in rolls:
            self.assertEqual(train_end, test_start)
            self.assertLessEqual(train_end, test_end)


if __name__ == "__main__":
    unittest.main()
