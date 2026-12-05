import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import edinet_client
import jquants_client


class EdinetTemplateTests(unittest.TestCase):
    def test_raises_clear_error_without_api_key_no_network_call(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(edinet_client.EdinetApiKeyMissing):
                edinet_client.list_documents_for_date("2026-11-20")

    def test_error_message_names_the_registration_url(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            try:
                edinet_client.list_documents_for_date("2026-11-20")
            except edinet_client.EdinetApiKeyMissing as error:
                self.assertIn("edinet-fsa.go.jp", str(error))


class JQuantsTemplateTests(unittest.TestCase):
    def test_raises_clear_error_without_token_no_network_call(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(jquants_client.JQuantsAuthMissing):
                jquants_client.get_listed_info(as_of_date="2024-06-28")

    def test_v2_base_url_and_no_token_exchange_endpoints(self):
        # Ver.8.5: v1のtoken交換方式からv2のx-api-key方式へ移行したことを確認する。
        self.assertEqual(jquants_client.BASE_URL, "https://api.jquants.com/v2")
        self.assertFalse(hasattr(jquants_client, "AUTH_USER_URL"))
        self.assertFalse(hasattr(jquants_client, "AUTH_REFRESH_URL"))

    def test_listed_info_parses_real_v2_short_column_names(self):
        # Ver.8.6: 実キーでの実通信で確認した本物のレスポンス形式
        # (Code/CoName/CoNameEn/Mkt/MktNm/S33/S33Nm)を正しくパースできることを
        # モックで確認する(ネットワーク不要)。
        fake_response = json.dumps({"data": [
            {"Date": "2026-09-11", "Code": "130A0", "CoName": "テスト株式会社",
             "CoNameEn": "Test Inc.", "S17": "5", "S17Nm": "製品", "S33": "3250",
             "S33Nm": "製品", "ScaleCat": "-", "Mkt": "0113", "MktNm": "グロース",
             "Mrgn": "1", "MrgnNm": "信用", "ProdCat": "011"},
        ]}).encode("utf-8")

        class _FakeResponse:
            def __init__(self, body):
                self._body = body
                self.status = 200
            def read(self):
                return self._body
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
             mock.patch("jquants_client.urllib.request.urlopen", return_value=_FakeResponse(fake_response)):
            result = jquants_client.get_listed_info(as_of_date="2026-09-11", use_cache=False)

        self.assertEqual(len(result), 1)
        row = result[0]
        self.assertEqual(row.code, "130A0")
        self.assertEqual(row.company_name, "テスト株式会社")
        self.assertEqual(row.market_code_name, "グロース")
        # Ver.8.6: v2のmasterに明示的な上場廃止フラグは無いため、スナップショットに
        # 含まれる銘柄は常にis_delisted=Falseになる(上場廃止は別日付との差分で判定)。
        self.assertFalse(row.is_delisted)

    def test_rate_limiter_waits_when_window_is_full(self):
        limiter = jquants_client.RateLimiter(max_calls_per_minute=2, window_seconds=60.0)
        fake_time = [1000.0]
        sleeps: list[float] = []

        def fake_now():
            return fake_time[0]

        def fake_sleep(seconds):
            sleeps.append(seconds)
            fake_time[0] += seconds

        limiter.wait_if_needed(sleep=fake_sleep, now=fake_now)
        limiter.wait_if_needed(sleep=fake_sleep, now=fake_now)
        self.assertEqual(sleeps, [])  # 枠内(2回まで)なので待たない

        limiter.wait_if_needed(sleep=fake_sleep, now=fake_now)
        self.assertEqual(len(sleeps), 1)  # 3回目は枠を超えるので待つ

    def test_get_subscription_date_range_parses_error_message(self):
        with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
             mock.patch.object(jquants_client, "_get",
                                side_effect=RuntimeError(
                                    "J-Quants request failed: HTTP 400 for /equities/master: "
                                    '{"message": "Your subscription covers the following dates: '
                                    '2024-09-12 ~ 2026-09-12. If you want more data..."}')):
            result = jquants_client.get_subscription_date_range()
        self.assertEqual(result, ("2024-09-12", "2026-09-12"))


if __name__ == "__main__":
    unittest.main()
