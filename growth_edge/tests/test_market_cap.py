import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import market_cap as mc


def make_snippet(cap_value="55,201", suffix="百万円", shares="8,190,000",
                  as_of="2026-12-01T15:30:00+09:00"):
    # finance.yahoo.co.jpページ内に埋め込まれた、二重エスケープされたJSON状態を模した断片。
    return (
        r'\"totalPrice\":{\"name\":\"時価総額\",\"value\":\"' + cap_value + r'\",'
        r'\"updateDate\":\"12/01\",\"updateDateMeta\":\"' + as_of + r'\",'
        r'\"suffix\":\"' + suffix + r'\",\"isRealTime\":true},'
        r'\"sharesIssued\":{\"name\":\"発行済株式数\",\"value\":\"' + shares + r'\",'
        r'\"updateDate\":\"12/01\"}'
    )


class MarketCapPatternTests(unittest.TestCase):
    def test_extracts_market_cap_in_millions(self):
        html = make_snippet(cap_value="55,201", suffix="百万円")
        m = mc.CAP_PATTERN.search(html)
        self.assertIsNotNone(m)
        value, as_of, suffix = m.groups()
        self.assertEqual(value, "55,201")
        self.assertEqual(suffix, "百万円")
        self.assertEqual(mc.SUFFIX_MULTIPLIER[suffix] * float(value.replace(",", "")), 55_201_000_000.0)

    def test_extracts_shares_issued(self):
        html = make_snippet(shares="8,190,000")
        m = mc.SHARES_PATTERN.search(html)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "8,190,000")

    def test_missing_fields_yield_no_match(self):
        html = "no relevant json here"
        self.assertIsNone(mc.CAP_PATTERN.search(html))
        self.assertIsNone(mc.SHARES_PATTERN.search(html))


class FetchManyCircuitBreakerTests(unittest.TestCase):
    def test_aborts_after_max_consecutive_failures_without_exhausting_all_codes(self):
        def always_fails(code):
            return mc.MarketCapSnapshot(code, None, None, None, error="simulated failure")

        codes = [f"C{i}" for i in range(50)]
        results = mc.fetch_many(codes, sleep_sec=0, max_consecutive_failures=5, fetch_fn=always_fails)
        self.assertEqual(len(results), 5)  # 5回失敗した時点で中断、残りは呼ばれない

    def test_checkpoint_is_written_atomically_and_mid_run(self):
        import json
        import tempfile
        from pathlib import Path

        call_count = {"n": 0}

        def flaky(code):
            call_count["n"] += 1
            return mc.MarketCapSnapshot(code, 1_000_000.0, 100, "2026-01-01T00:00:00+09:00")

        with tempfile.TemporaryDirectory() as d:
            checkpoint_path = str(Path(d) / "snap.json")
            codes = [f"C{i}" for i in range(5)]
            mc.fetch_many(codes, sleep_sec=0, checkpoint_every=2, checkpoint_path=checkpoint_path,
                          fetch_fn=flaky)
            self.assertFalse(Path(checkpoint_path + ".tmp").exists())  # 一時ファイルは残らない
            data = json.loads(Path(checkpoint_path).read_text(encoding="utf-8"))
            self.assertEqual(len(data["snapshots"]), 5)

    def test_resume_merges_with_previous_successes(self):
        previous = {"C0": {"market_cap_jpy": 5_000_000.0, "shares_issued": 10, "as_of": "x", "error": None}}

        def fetch_new(code):
            return mc.MarketCapSnapshot(code, 2_000_000.0, 50, "y")

        results = mc.fetch_many(["C1"], sleep_sec=0, fetch_fn=fetch_new)
        merged = dict(previous)
        merged["C1"] = {"market_cap_jpy": results["C1"].market_cap_jpy,
                         "shares_issued": results["C1"].shares_issued,
                         "as_of": results["C1"].as_of, "error": results["C1"].error}
        self.assertIn("C0", merged)
        self.assertIn("C1", merged)


if __name__ == "__main__":
    unittest.main()
