import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import edinet_client
import jquants_client


class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body
        self.status = 200

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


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
    def setUp(self):
        # Ver.8.8: jquants_client._rate_limiterはモジュール読み込み時に1回だけ
        # 作られるプロセス全体の共有状態のため、本クラスの複数のテストが実際に
        # _get()の呼び出し経路を通ると(urlopen自体はモックしていても)、
        # 蓄積された呼び出し回数が毎分5回の上限に達し、実際のtime.sleep()が
        # 発生してテストスイート全体が遅くなる(発見済み、実測で約60秒)。
        # テストごとにリセットして、他のテストの影響を受けないようにする。
        jquants_client._rate_limiter = jquants_client.RateLimiter(max_calls_per_minute=5)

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

    def test_query_params_are_percent_encoded(self):
        # Ver.8.7: 手動の "&".join では値が未エンコードのままURLに入っていた。
        # urllib.parse.urlencodeで"&"や空白を含む値も安全にエンコードできることを
        # 確認する(指示書「URLパラメータを適切にエンコードする」)。
        captured_urls = []

        def fake_urlopen(request, timeout=None):
            captured_urls.append(request.full_url)
            return _FakeResponse(b'{"data": []}')

        with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
             mock.patch("jquants_client.urllib.request.urlopen", side_effect=fake_urlopen):
            jquants_client._get("/equities/master", {"code": "A&B C"}, use_cache=False)

        self.assertIn("code=A%26B+C", captured_urls[0])
        self.assertNotIn("A&B C", captured_urls[0])

    def test_corrupted_cache_file_is_recovered_not_fatal(self):
        # Ver.8.7: キャッシュファイルが壊れていても(途中書き込み中断等)、
        # 例外を出さずにネットワークから再取得できることを確認する
        # (指示書「キャッシュ破損対策」)。
        with tempfile.TemporaryDirectory() as d:
            cache_dir = Path(d)
            cache_file = jquants_client._cache_path("/equities/master", {"code": "9999"})
            with mock.patch.object(jquants_client, "CACHE_DIR", cache_dir):
                real_cache_file = jquants_client._cache_path("/equities/master", {"code": "9999"})
                real_cache_file.parent.mkdir(parents=True, exist_ok=True)
                real_cache_file.write_text("{not valid json", encoding="utf-8")

                def fake_urlopen(request, timeout=None):
                    return _FakeResponse(b'{"data": [{"Code": "9999"}]}')

                with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
                     mock.patch("jquants_client.urllib.request.urlopen", side_effect=fake_urlopen):
                    before = jquants_client.stats.cache_corruption_recovered
                    result = jquants_client._get("/equities/master", {"code": "9999"}, use_cache=True)
                    after = jquants_client.stats.cache_corruption_recovered

        self.assertEqual(result["data"][0]["Code"], "9999")
        self.assertEqual(after, before + 1)

    def test_latest_data_query_ignores_stale_cache_past_ttl(self):
        # Ver.8.7: date/from/toを指定しない「最新データ」の問い合わせは、
        # 古いキャッシュ(TTL超過)を無期限に使い続けてはならない
        # (指示書「日付未指定の最新データと過去確定データのキャッシュ有効期限を
        # 区別する」)。確定済みの過去日付クエリはTTLの対象外(無期限キャッシュ)。
        with tempfile.TemporaryDirectory() as d:
            cache_dir = Path(d)
            with mock.patch.object(jquants_client, "CACHE_DIR", cache_dir):
                stale_cache_file = jquants_client._cache_path("/equities/master", None)
                stale_cache_file.parent.mkdir(parents=True, exist_ok=True)
                stale_payload = {
                    "url": "x", "fetched_at": time.time() - 999999, "data": {"data": [{"Code": "OLD"}]}
                }
                stale_cache_file.write_text(json.dumps(stale_payload), encoding="utf-8")

                def fake_urlopen(request, timeout=None):
                    return _FakeResponse(b'{"data": [{"Code": "FRESH"}]}')

                with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
                     mock.patch("jquants_client.urllib.request.urlopen", side_effect=fake_urlopen):
                    result = jquants_client._get("/equities/master", None, use_cache=True)

        self.assertEqual(result["data"][0]["Code"], "FRESH")  # 古いキャッシュは使わず再取得

    def test_confirmed_past_date_query_cache_has_no_ttl(self):
        # 確定済みの過去日付指定クエリ(例: date="2024-09-12")は不変データなので、
        # どれだけ古いキャッシュでも再取得せずそのまま使う。
        with tempfile.TemporaryDirectory() as d:
            cache_dir = Path(d)
            with mock.patch.object(jquants_client, "CACHE_DIR", cache_dir):
                params = {"date": "2024-09-12"}
                cache_file = jquants_client._cache_path("/equities/master", params)
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                payload = {"url": "x", "fetched_at": time.time() - 999999, "data": {"data": [{"Code": "OLD"}]}}
                cache_file.write_text(json.dumps(payload), encoding="utf-8")

                def fake_urlopen(request, timeout=None):
                    raise AssertionError("should not hit network for a cached confirmed-past-date query")

                with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
                     mock.patch("jquants_client.urllib.request.urlopen", side_effect=fake_urlopen):
                    result = jquants_client._get("/equities/master", params, use_cache=True)

        self.assertEqual(result["data"][0]["Code"], "OLD")

    def test_todays_date_query_is_not_treated_as_confirmed(self):
        # Ver.8.8: 日付を指定していても、その日付が「当日」ならまだ確定していない
        # (指示書「当日...を適切に扱う」「日付指定の有無だけで確定データと
        # 判断しない」)。短いTTLでキャッシュを無効化し、再取得させる。
        import datetime as dt
        today_str = dt.date.today().isoformat()
        with tempfile.TemporaryDirectory() as d:
            cache_dir = Path(d)
            with mock.patch.object(jquants_client, "CACHE_DIR", cache_dir):
                params = {"date": today_str}
                cache_file = jquants_client._cache_path("/equities/master", params)
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                stale_payload = {"url": "x", "fetched_at": time.time() - 999999,
                                  "data": {"data": [{"Code": "STALE_TODAY"}]}}
                cache_file.write_text(json.dumps(stale_payload), encoding="utf-8")

                def fake_urlopen(request, timeout=None):
                    return _FakeResponse(b'{"data": [{"Code": "FRESH_TODAY"}]}')

                with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
                     mock.patch("jquants_client.urllib.request.urlopen", side_effect=fake_urlopen):
                    result = jquants_client._get("/equities/master", params, use_cache=True)

        self.assertEqual(result["data"][0]["Code"], "FRESH_TODAY")

    def test_recent_past_date_within_revision_window_uses_medium_ttl(self):
        # Ver.8.8: 直近(_RECENT_REVISION_WINDOW_DAYS以内)の過去日付は、訂正が
        # 入る可能性があるため無期限キャッシュにはしない(中間TTL=1日)。
        # 1日より古いキャッシュなら再取得するはず。
        import datetime as dt
        recent_date = (dt.date.today() - dt.timedelta(days=5)).isoformat()
        with tempfile.TemporaryDirectory() as d:
            cache_dir = Path(d)
            with mock.patch.object(jquants_client, "CACHE_DIR", cache_dir):
                params = {"date": recent_date}
                cache_file = jquants_client._cache_path("/equities/master", params)
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                # 2日前に取得したことにする(中間TTL=1日を超えている)
                stale_payload = {"url": "x", "fetched_at": time.time() - 172800,
                                  "data": {"data": [{"Code": "STALE_RECENT"}]}}
                cache_file.write_text(json.dumps(stale_payload), encoding="utf-8")

                def fake_urlopen(request, timeout=None):
                    return _FakeResponse(b'{"data": [{"Code": "REVISED_RECENT"}]}')

                with mock.patch.dict(os.environ, {"JQUANTS_API_KEY": "dummy"}, clear=True), \
                     mock.patch("jquants_client.urllib.request.urlopen", side_effect=fake_urlopen):
                    result = jquants_client._get("/equities/master", params, use_cache=True)

        self.assertEqual(result["data"][0]["Code"], "REVISED_RECENT")

    def test_cache_key_ignores_none_valued_params(self):
        # Ver.8.7で発見: {"date": d}と{"date": d, "code": None}は実際には同じ
        # APIリクエストになるが、キャッシュキーがNone値を含めたまま計算されていた
        # ため別々のキャッシュファイルになっていた。get_listed_info()のように
        # 常にcode引数を渡す関数が、date単位で既に取得済みのキャッシュを再利用
        # できなくなる(無駄な再取得)不具合があった。
        path1 = jquants_client._cache_path("/equities/master", {"date": "2024-09-13"})
        path2 = jquants_client._cache_path("/equities/master", {"date": "2024-09-13", "code": None})
        self.assertEqual(path1, path2)


if __name__ == "__main__":
    unittest.main()
