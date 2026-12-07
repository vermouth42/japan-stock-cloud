"""Ver.9.0追加監査指示書「ページネーション対策」の回帰テスト。

J-Quants APIはレスポンスが約5,000,000バイトを超えると`pagination_key`を返し、
1回のレスポンスには一部のデータしか含まれない(公式仕様)。`jquants_client._get()`
がこれを無視して1ページ目だけを返していた場合、データが無警告で欠落する
(反例として確認)。
"""
import json
import os
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jquants_client as jq


class _FakeResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PaginationRegressionTests(unittest.TestCase):
    def setUp(self):
        os.environ["JQUANTS_API_KEY"] = "test-key-not-real"
        jq.CACHE_ONLY_MODE = False

    def test_get_follows_pagination_key_until_exhausted_counterexample(self):
        # 反例: pagination_keyを無視すると1ページ目の2件しか返らないが、
        # 正しく追従すれば2ページ合計5件が返るはず。
        pages = [
            {"data": [{"Code": "1"}, {"Code": "2"}], "pagination_key": "pk1"},
            {"data": [{"Code": "3"}, {"Code": "4"}, {"Code": "5"}]},
        ]
        call_log = []

        def fake_urlopen(request, timeout=None):
            call_log.append(request.full_url)
            return _FakeResponse(pages[len(call_log) - 1])

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = jq._get("/equities/valuation", {"code": "9999"}, use_cache=False)

        self.assertEqual(len(call_log), 2, "2ページとも取得されるはず")
        self.assertIn("pagination_key=pk1", call_log[1], "2回目の要求にpagination_keyが付与されるはず")
        self.assertEqual(len(result["data"]), 5, "ページネーションを無視すると2件しか得られない反例")
        self.assertNotIn("pagination_key", result, "最終結果にpagination_keyが残ってはならない")

    def test_get_single_page_response_unaffected(self):
        # pagination_keyが無い通常のレスポンスは1回の呼び出しのみで完結するはず。
        def fake_urlopen(request, timeout=None):
            return _FakeResponse({"data": [{"Code": "1"}]})

        with patch("urllib.request.urlopen", side_effect=fake_urlopen) as mock_open:
            result = jq._get("/equities/bars/daily", {"code": "1234"}, use_cache=False)

        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(len(result["data"]), 1)


if __name__ == "__main__":
    unittest.main()
