import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import security_codes as sc


class ToIssuerCodeTests(unittest.TestCase):
    def test_four_character_code_returned_as_is(self):
        self.assertEqual(sc.to_issuer_code("1301"), "1301")
        self.assertEqual(sc.to_issuer_code("130A"), "130A")

    def test_five_character_common_stock_code_strips_to_issuer_code(self):
        self.assertEqual(sc.to_issuer_code("13010"), "1301")
        self.assertEqual(sc.to_issuer_code("130A0"), "130A")

    def test_five_character_non_common_stock_code_is_not_converted(self):
        # Ver.8.8: 末尾が0以外(種類株式等)は、普通株式と統合してはならない。
        self.assertIsNone(sc.to_issuer_code("25935"))

    def test_invalid_code_returns_none(self):
        self.assertIsNone(sc.to_issuer_code("ABCDE"))  # 数字を含まない
        self.assertIsNone(sc.to_issuer_code("123"))    # 短すぎる
        self.assertIsNone(sc.to_issuer_code("1234567"))  # 長すぎる


class RoundTripTests(unittest.TestCase):
    def test_jquants_form_round_trip_numeric(self):
        self.assertEqual(sc.to_jquants_form(sc.to_issuer_code("14010")), "14010")

    def test_jquants_form_round_trip_alphanumeric(self):
        self.assertEqual(sc.to_jquants_form(sc.to_issuer_code("130A0")), "130A0")

    def test_yahoo_ticker_format(self):
        self.assertEqual(sc.to_yahoo_ticker("1301"), "1301.T")

    def test_tradingview_symbol_format(self):
        self.assertEqual(sc.to_tradingview_symbol("1301"), "TSE:1301")


class SameSecurityMatchingTests(unittest.TestCase):
    def test_130a_and_130a0_match(self):
        # 指示書で明示された具体例: 130A(4桁)と130A0(J-Quants等の5桁形式)は
        # 同一銘柄として正しく照合されること。
        self.assertTrue(sc.codes_refer_to_same_security("130A", "130A0"))

    def test_1401_and_14010_match(self):
        self.assertTrue(sc.codes_refer_to_same_security("1401", "14010"))

    def test_preferred_share_class_does_not_match_common_stock(self):
        # 実データ(J-Quants, 2026-09-11時点のmaster)で確認済み: 2593(伊藤園、
        # 普通株式)と25935(伊藤園、優先株式)は発行体が同じでも別の銘柄。
        self.assertFalse(sc.codes_refer_to_same_security("2593", "25935"))
        self.assertFalse(sc.codes_refer_to_same_security("25930", "25935"))

    def test_unrelated_codes_do_not_match(self):
        self.assertFalse(sc.codes_refer_to_same_security("1301", "7203"))


if __name__ == "__main__":
    unittest.main()
