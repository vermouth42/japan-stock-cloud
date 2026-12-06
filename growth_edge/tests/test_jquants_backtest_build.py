import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jquants_backtest_build as jb


class LoadProgressDatesTests(unittest.TestCase):
    def test_fins_summary_log_lines_do_not_break_daily_date_parsing(self):
        # Ver.8.8で発見: fins_summaryのログ行("code"キーのみ、"date"キーが無い)が
        # 日足日付の抽出条件(kind != "master")に誤って含まれ、KeyErrorになっていた。
        lines = [
            {"date": "2024-09-13", "status": "ok", "rows": 100},
            {"date": "2024-09-13", "status": "ok", "rows": 100, "kind": "master"},
            {"code": "14010", "status": "ok", "rows": 10, "kind": "fins_summary"},
            {"date": "2024-09-13", "status": "ok", "rows": 50, "kind": "fins_summary_by_date"},
        ]
        with tempfile.TemporaryDirectory() as d:
            progress_path = Path(d) / "cache" / "jquants_bulk_fetch_progress.jsonl"
            progress_path.parent.mkdir(parents=True, exist_ok=True)
            progress_path.write_text("\n".join(json.dumps(l) for l in lines), encoding="utf-8")

            with mock.patch.object(jb, "ROOT", Path(d)):
                master_dates, daily_dates = jb.load_progress_dates()

        self.assertEqual(daily_dates, ["2024-09-13"])
        self.assertEqual(master_dates, ["2024-09-13"])


if __name__ == "__main__":
    unittest.main()
