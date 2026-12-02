import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import universe as uv


def make_manifest(**overrides):
    base = {
        "schema_version": 1,
        "version": "universe-test-01",
        "selection_asof": "2026-11-20",
        "effective_from": "2026-11-24",
        "codes": [f"{1000 + i}" for i in range(5)],
    }
    base.update(overrides)
    return base


class ValidateUniverseTests(unittest.TestCase):
    def test_accepts_valid_manifest(self):
        manifest = make_manifest()
        self.assertEqual(uv.validate_universe(manifest), manifest)

    def test_rejects_duplicate_codes(self):
        manifest = make_manifest(codes=["1000", "1000", "1001"])
        with self.assertRaises(ValueError):
            uv.validate_universe(manifest)

    def test_rejects_invalid_code_format(self):
        manifest = make_manifest(codes=["abcd", "1001"])
        with self.assertRaises(ValueError):
            uv.validate_universe(manifest)

    def test_rejects_selection_after_effective(self):
        manifest = make_manifest(selection_asof="2026-12-01", effective_from="2026-11-24")
        with self.assertRaises(ValueError):
            uv.validate_universe(manifest)

    def test_rejects_more_than_100_symbols(self):
        manifest = make_manifest(codes=[f"{1000 + i}" for i in range(101)])
        with self.assertRaises(ValueError):
            uv.validate_universe(manifest)


class SnapshotTests(unittest.TestCase):
    def test_refuses_changing_historical_version(self):
        with tempfile.TemporaryDirectory() as d:
            manifest = make_manifest()
            uv.save_snapshot(manifest, directory=d)
            changed = make_manifest(codes=["9999", "9998", "9997", "9996", "9995"])
            with self.assertRaises(ValueError):
                uv.save_snapshot(changed, directory=d)

    def test_allows_rewriting_identical_content(self):
        with tempfile.TemporaryDirectory() as d:
            manifest = make_manifest()
            uv.save_snapshot(manifest, directory=d)
            uv.save_snapshot(manifest, directory=d)  # should not raise


class LiquidityScoreTests(unittest.TestCase):
    def test_excludes_codes_with_insufficient_history(self):
        rows = [{"code": "1000", "date": f"2024-01-{i:02d}", "close": 100, "volume": 1000}
                for i in range(1, 4)]
        scores = uv.liquidity_scores(rows, lookback_sessions=20)
        self.assertNotIn("1000", scores)

    def test_ranks_higher_turnover_above_lower(self):
        high = [{"code": "HIGH", "date": f"2024-01-{i:02d}", "close": 1000, "volume": 100000}
                for i in range(1, 25)]
        low = [{"code": "LOW", "date": f"2024-01-{i:02d}", "close": 100, "volume": 1000}
               for i in range(1, 25)]
        scores = uv.liquidity_scores(high + low, lookback_sessions=20)
        self.assertGreater(scores["HIGH"], scores["LOW"])


class PointInTimeUniverseTests(unittest.TestCase):
    def test_excludes_delisted_and_wrong_segment(self):
        import jquants_client as jq

        listed_info_by_date = {
            "2024-06-28": [
                jq.ListedInfo(code="1111", company_name="A", market_code="G",
                               market_code_name="グロース", is_delisted=False),
                jq.ListedInfo(code="2222", company_name="B", market_code="P",
                               market_code_name="プライム", is_delisted=False),
                jq.ListedInfo(code="3333", company_name="C", market_code="9",
                               market_code_name="グロース", is_delisted=True),
            ],
        }
        result = uv.build_point_in_time_universe(listed_info_by_date)
        self.assertEqual(result["2024-06-28"], ["1111"])


if __name__ == "__main__":
    unittest.main()
