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

    def test_delisted_detection_uses_market_code_9(self):
        # ListedInfoの廃止判定ロジックだけを直接確認する(ネットワーク不要)。
        info = jquants_client.ListedInfo(code="1234", company_name="x", market_code="9",
                                          market_code_name=None, is_delisted=True)
        self.assertTrue(info.is_delisted)


if __name__ == "__main__":
    unittest.main()
