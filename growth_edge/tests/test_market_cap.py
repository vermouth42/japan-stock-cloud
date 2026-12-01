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


if __name__ == "__main__":
    unittest.main()
