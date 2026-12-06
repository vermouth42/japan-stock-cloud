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

    def test_accepts_real_tse_five_character_codes(self):
        # Ver.8.7: 2024年以降のTSE英数字コード改革後、J-Quantsの実レスポンスで
        # 確認された5桁コード("130A0"=英字入り4桁+末尾0、"14010"/"21580"=5桁数字)。
        # 旧実装(4桁数字または3桁数字+1英字のみ許容)はこれらを全て拒否していた。
        manifest = make_manifest(codes=["130A0", "14010", "21580", "9984"])
        self.assertEqual(uv.validate_universe(manifest), manifest)

    def test_rejects_code_with_no_digits(self):
        manifest = make_manifest(codes=["ABCDE", "1001"])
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


class MarketCapFromDailyBarsTests(unittest.TestCase):
    def test_uses_latest_bar_on_or_before_as_of_date_not_after(self):
        import jquants_client as jq

        def bar(date, mktcap):
            return jq.DailyBar(date=date, code="1111", open=None, high=None, low=None,
                                close=None, volume=None, value_jpy=None, is_limit_up=False,
                                is_limit_down=False, adj_factor=None, adj_open=None,
                                adj_high=None, adj_low=None, adj_close=None, adj_volume=None,
                                market_cap_million_jpy=mktcap, ex_rights_ratio=None)

        bars_by_code = {
            "1111": [bar("2026-09-01", 8000.0), bar("2026-09-08", 9000.0), bar("2026-09-15", 50000.0)],
        }
        # as_of_dateは2026-09-10。2026-09-15のバー(as_of_dateより後)は未来情報であり、
        # 使ってはならない(先読み禁止)。直前の2026-09-08(9000百万円)を使うべき。
        result = uv.market_cap_jpy_by_code_from_daily_bars(bars_by_code, "2026-09-10")
        self.assertEqual(result["1111"], 9000.0 * 1_000_000)

    def test_missing_market_cap_field_is_skipped_not_fabricated(self):
        import jquants_client as jq

        bar = jq.DailyBar(date="2026-09-01", code="2222", open=None, high=None, low=None,
                           close=None, volume=None, value_jpy=None, is_limit_up=False,
                           is_limit_down=False, adj_factor=None, adj_open=None, adj_high=None,
                           adj_low=None, adj_close=None, adj_volume=None,
                           market_cap_million_jpy=None, ex_rights_ratio=None)
        result = uv.market_cap_jpy_by_code_from_daily_bars({"2222": [bar]}, "2026-09-10")
        self.assertNotIn("2222", result)

    def test_stale_market_cap_beyond_max_staleness_days_is_excluded_not_carried_forever(self):
        # Ver.8.7: 指示書「欠損時価総額の無期限carry forwardは禁止する」への対応。
        # 長期間売買停止等で直近のバーが無い銘柄は、古い値のまま無期限に対象と
        # 判定してはならない。
        import jquants_client as jq

        bar = jq.DailyBar(date="2026-01-01", code="3333", open=None, high=None, low=None,
                           close=None, volume=None, value_jpy=None, is_limit_up=False,
                           is_limit_down=False, adj_factor=None, adj_open=None, adj_high=None,
                           adj_low=None, adj_close=None, adj_volume=None,
                           market_cap_million_jpy=10000.0, ex_rights_ratio=None)
        # as_of_dateは2026-09-10。直近のバーは2026-01-01で、8ヶ月以上前(既定の
        # max_staleness_days=7を大きく超える)。無期限carry forwardしてはならない。
        result = uv.market_cap_jpy_by_code_from_daily_bars({"3333": [bar]}, "2026-09-10")
        self.assertNotIn("3333", result)

    def test_market_cap_at_open_never_uses_same_day_close(self):
        # Ver.8.7: 指示書「寄付き時点の判断に当日終値ベースの時価総額を使用しない」
        # への対応。trading_date自身のバーは終値確定前なので使ってはならず、
        # 必ず前日以前の値を使う。
        import jquants_client as jq

        def bar(date, mktcap):
            return jq.DailyBar(date=date, code="4444", open=None, high=None, low=None,
                                close=None, volume=None, value_jpy=None, is_limit_up=False,
                                is_limit_down=False, adj_factor=None, adj_open=None,
                                adj_high=None, adj_low=None, adj_close=None, adj_volume=None,
                                market_cap_million_jpy=mktcap, ex_rights_ratio=None)

        bars_by_code = {"4444": [bar("2026-09-09", 7000.0), bar("2026-09-10", 99999.0)]}
        # trading_date="2026-09-10"の寄付き判断では、同日(2026-09-10)のバーは
        # 使わず、前日(2026-09-09)の7000百万円を使うべき。
        result = uv.market_cap_jpy_by_code_at_open(bars_by_code, "2026-09-10")
        self.assertEqual(result["4444"], 7000.0 * 1_000_000)


class DiffMasterSnapshotsTests(unittest.TestCase):
    def test_classifies_delisted_and_newly_listed_candidates(self):
        earlier = {"1111", "2222", "3333"}
        later = {"2222", "3333", "4444"}
        result = uv.diff_master_snapshots(earlier, later)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["delisted_or_moved_out_candidates"], ["1111"])
        self.assertEqual(result["newly_listed_or_moved_in_candidates"], ["4444"])
        self.assertEqual(result["unchanged_count"], 2)

    def test_does_not_declare_delisting_when_a_fetch_was_incomplete(self):
        # Ver.8.7: 指示書「マスタからの消失を単純に上場廃止と断定せず、取得欠損と
        # 区別する」。取得失敗時は差分を一切断定しない。
        earlier = {"1111", "2222"}
        later = {"2222"}  # 1111が消えているが、later側の取得が不完全だった
        result = uv.diff_master_snapshots(earlier, later, later_fetch_ok=False)
        self.assertEqual(result["status"], "fetch_incomplete")
        self.assertEqual(result["delisted_or_moved_out_candidates"], [])
        self.assertEqual(result["newly_listed_or_moved_in_candidates"], [])


if __name__ == "__main__":
    unittest.main()
