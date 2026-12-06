import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tdnet


SAMPLE_ROW = '''
<tr>
<td class="oddnew-L kjTime" noWrap>15:30</td>
<td class="oddnew-M kjCode" noWrap>36920</td>
<td class="oddnew-M kjName" noWrap>テスト商事                  </td>
<td class="oddnew-M kjTitle" align="left"><a href="x.pdf" target="_blank">2027年3月期第2四半期決算短信〔日本基準〕(連結)</a></td>
<td class="oddnew-M kjXbrl" noWrap align="center"> </td>
</tr>
'''


class TdnetCodeConversionTests(unittest.TestCase):
    def test_converts_5digit_trailing_zero_code(self):
        self.assertEqual(tdnet._tdnet_code_to_security_code("36920"), "3692")

    def test_returns_none_for_non_trailing_zero(self):
        self.assertIsNone(tdnet._tdnet_code_to_security_code("36921"))

    def test_converts_alphanumeric_issue_code_to_four_character_form(self):
        # Ver.8.8訂正: "130A"(4桁)は実在する正式なコードであり、"130A0"は
        # J-Quants等が使う5桁の局所コード(末尾0=普通株式)にすぎない。両者は
        # 同一銘柄を指すため、数字コードと同じ規則で4桁へ変換してよい
        # (security_codes.py、Ver.8.7時点の「英字を含む場合は変換しない」は誤り)。
        self.assertEqual(tdnet._tdnet_code_to_security_code("130A0"), "130A")

    def test_preferred_share_class_is_not_converted(self):
        # 末尾が0以外(種類株式等)は別の銘柄のため変換しない
        # (実データで確認済み、security_codes.py参照: 伊藤園の優先株式"25935")。
        self.assertIsNone(tdnet._tdnet_code_to_security_code("25935"))


class TdnetRowParsingTests(unittest.TestCase):
    def test_parses_time_code_name_title(self):
        rows = tdnet.ROW_PATTERN.findall(SAMPLE_ROW)
        self.assertEqual(len(rows), 1)
        disclosed_time, code, name, title = rows[0]
        self.assertEqual(disclosed_time, "15:30")
        self.assertEqual(code, "36920")
        self.assertEqual(name.strip(), "テスト商事")
        self.assertIn("決算短信", title)

    def test_earnings_keyword_detection(self):
        self.assertTrue(any(k in "2027年3月期決算短信" for k in tdnet.EARNINGS_KEYWORDS))
        self.assertFalse(any(k in "株式分割に関するお知らせ" for k in tdnet.EARNINGS_KEYWORDS))


if __name__ == "__main__":
    unittest.main()
