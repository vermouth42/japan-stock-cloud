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

    def test_valuation_by_date_log_lines_excluded_from_daily_dates(self):
        # Ver.9.0開発続行指示で発見: valuation一括取得(kind="valuation_by_date")の
        # ログ行が除外リストに無く、bars/dailyが未取得の日付までdaily_datesに
        # 混入し、build_bars_by_codeがCacheOnlyMissを送出していた。
        lines = [
            {"date": "2024-09-13", "status": "ok", "rows": 100},
            {"date": "2026-09-15", "status": "ok", "rows": 4446, "kind": "valuation_by_date"},
        ]
        with tempfile.TemporaryDirectory() as d:
            progress_path = Path(d) / "cache" / "jquants_bulk_fetch_progress.jsonl"
            progress_path.parent.mkdir(parents=True, exist_ok=True)
            progress_path.write_text("\n".join(json.dumps(l) for l in lines), encoding="utf-8")

            with mock.patch.object(jb, "ROOT", Path(d)):
                master_dates, daily_dates = jb.load_progress_dates()

        self.assertEqual(daily_dates, ["2024-09-13"],
                         "valuation_by_dateのみ取得済みの日付はdaily_datesに含めないはず")


class BuildBarsByCodeAdjustedPriceTests(unittest.TestCase):
    """Ver.9.0追加監査指示書「株式分割・併合の公式調整係数への移行」の回帰テスト。"""

    def test_uses_officially_adjusted_price_not_raw_jump_counterexample(self):
        # 反例: 生値では2:1分割の当日に終値が3160→1629と急落するが、公式調整済み値
        # (AdjC)は分割前から継続的に調整されているため、連続した値になるはず。
        rows_by_date = {
            "2026-01-28": [{"Date": "2026-01-28", "Code": "29830", "O": 3205.0, "H": 3210.0,
                             "L": 3150.0, "C": 3160.0, "Vo": 1000.0,
                             "AdjO": 1602.5, "AdjH": 1605.0, "AdjL": 1575.0, "AdjC": 1580.0,
                             "AdjVo": 2000.0, "AdjFactor": 1.0, "MktCap": 50000.0}],
            "2026-01-29": [{"Date": "2026-01-29", "Code": "29830", "O": 1569.0, "H": 1641.0,
                             "L": 1538.0, "C": 1629.0, "Vo": 2050.0,
                             "AdjO": 1569.0, "AdjH": 1641.0, "AdjL": 1538.0, "AdjC": 1629.0,
                             "AdjVo": 2050.0, "AdjFactor": 0.5, "MktCap": 51000.0}],
        }

        def fake_get(path, params, use_cache=True):
            return {"data": rows_by_date[params["date"]]}

        with mock.patch.object(jb.jq, "_get", side_effect=fake_get):
            bars_by_code = jb.build_bars_by_code(["2026-01-28", "2026-01-29"])

        bars = bars_by_code["29830"]
        self.assertEqual(bars[0]["close"], 1580.0, "生値3160ではなく公式調整済み値AdjCを使うはず")
        self.assertEqual(bars[1]["close"], 1629.0)
        # 生値なら急落(3160→1629、約-48%)に見えるが、調整済みでは連続(1580→1629、約+3%)。
        pct_change = (bars[1]["close"] - bars[0]["close"]) / bars[0]["close"] * 100
        self.assertGreater(pct_change, -10, "調整済み値では分割による見かけ上の急落が発生しないはず")

    def test_falls_back_to_raw_price_when_adjusted_missing(self):
        # 調整済み値が欠損している(未確認の想定外ケース)場合は、捏造せず生値に
        # フォールバックする。
        def fake_get(path, params, use_cache=True):
            return {"data": [{"Date": "2026-01-28", "Code": "12340", "O": 1000.0, "H": 1010.0,
                               "L": 990.0, "C": 1005.0, "Vo": 500.0,
                               "AdjO": None, "AdjH": None, "AdjL": None, "AdjC": None,
                               "AdjVo": None, "AdjFactor": 1.0, "MktCap": 10000.0}]}

        with mock.patch.object(jb.jq, "_get", side_effect=fake_get):
            bars_by_code = jb.build_bars_by_code(["2026-01-28"])

        self.assertEqual(bars_by_code["12340"][0]["close"], 1005.0)


class ValuationMarketCapMigrationTests(unittest.TestCase):
    """Ver.9.0追加監査指示書「valuationへのMktCap移行」の回帰テスト。"""

    def test_build_market_cap_by_code_from_valuation_indexes_by_code_and_date(self):
        def fake_get(path, params, use_cache=True):
            return {"data": [{"Date": "2026-01-28", "Code": "29830", "MktCap": 49000.0},
                              {"Date": "2026-01-28", "Code": "99990", "MktCap": None}]}

        with mock.patch.object(jb.jq, "_get", side_effect=fake_get):
            result = jb.build_market_cap_by_code_from_valuation(["2026-01-28"])

        self.assertEqual(result["29830"]["2026-01-28"], 49000.0)
        self.assertNotIn("99990", result, "MktCapがNullの行は登録しない")

    def test_valuation_market_cap_overrides_bars_daily_and_falls_back_when_missing(self):
        # 反例: valuationに値がある銘柄はそちらを優先し、無い銘柄(新規上場直後等)は
        # bars/dailyのMktCapにフォールバックするはず。
        def fake_get(path, params, use_cache=True):
            return {"data": [
                {"Date": "2026-01-28", "Code": "29830", "O": 3000.0, "H": 3010.0, "L": 2990.0,
                 "C": 3005.0, "Vo": 1000.0, "AdjO": 3000.0, "AdjH": 3010.0, "AdjL": 2990.0,
                 "AdjC": 3005.0, "AdjVo": 1000.0, "MktCap": 60000.0},  # bars/daily側の値(古い定義)
                {"Date": "2026-01-28", "Code": "77770", "O": 500.0, "H": 505.0, "L": 495.0,
                 "C": 500.0, "Vo": 200.0, "AdjO": 500.0, "AdjH": 505.0, "AdjL": 495.0,
                 "AdjC": 500.0, "AdjVo": 200.0, "MktCap": 8000.0},
            ]}

        valuation_map = {"29830": {"2026-01-28": 59500.0}}  # 77770はvaluation側に無い

        with mock.patch.object(jb.jq, "_get", side_effect=fake_get):
            bars_by_code = jb.build_bars_by_code(
                ["2026-01-28"], market_cap_by_code_from_valuation=valuation_map)

        self.assertEqual(bars_by_code["29830"][0]["market_cap_million_jpy"], 59500.0,
                         "valuation側の値を優先するはず")
        self.assertEqual(bars_by_code["77770"][0]["market_cap_million_jpy"], 8000.0,
                         "valuation側に無い銘柄はbars/dailyのMktCapにフォールバックするはず")

    def test_build_market_cap_by_code_from_valuation_skips_dates_missing_from_cache(self):
        # 反例: bars/dailyとvaluationを別時点で一括取得したため、ローリング
        # ウィンドウの前進でbars/daily側がvaluationより古い日付を含む場合がある。
        # その日付はCacheOnlyMissを無視してスキップし、他の日付は正常に処理する。
        def fake_get(path, params, use_cache=True):
            if params["date"] == "2024-09-13":
                raise jb.jq.CacheOnlyMiss("no cache for 2024-09-13")
            return {"data": [{"Date": "2026-01-28", "Code": "29830", "MktCap": 49000.0}]}

        with mock.patch.object(jb.jq, "_get", side_effect=fake_get):
            result = jb.build_market_cap_by_code_from_valuation(["2024-09-13", "2026-01-28"])

        self.assertEqual(result["29830"]["2026-01-28"], 49000.0,
                         "キャッシュ欠落日をスキップしても他の日付は正常に処理されるはず")

    def test_default_behavior_unchanged_when_valuation_map_not_passed(self):
        # market_cap_by_code_from_valuationを渡さない既存呼び出し元の挙動は不変。
        def fake_get(path, params, use_cache=True):
            return {"data": [{"Date": "2026-01-28", "Code": "29830", "O": 3000.0, "H": 3010.0,
                               "L": 2990.0, "C": 3005.0, "Vo": 1000.0, "AdjO": 3000.0,
                               "AdjH": 3010.0, "AdjL": 2990.0, "AdjC": 3005.0, "AdjVo": 1000.0,
                               "MktCap": 60000.0}]}

        with mock.patch.object(jb.jq, "_get", side_effect=fake_get):
            bars_by_code = jb.build_bars_by_code(["2026-01-28"])

        self.assertEqual(bars_by_code["29830"][0]["market_cap_million_jpy"], 60000.0)


if __name__ == "__main__":
    unittest.main()
