import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import execution_model as em


class ExecutionModelTests(unittest.TestCase):
    def test_commission_is_proportional(self):
        cfg = em.ExecutionConfig(commission_rate=0.001)
        self.assertAlmostEqual(em.commission(1_000_000, cfg), 1_000)

    def test_slippage_hurts_buyer_and_seller(self):
        cfg = em.ExecutionConfig(slippage_bps=10)
        buy = em.apply_slippage(1000, cfg, "buy")
        sell = em.apply_slippage(1000, cfg, "sell")
        self.assertGreater(buy, 1000)
        self.assertLess(sell, 1000)

    def test_same_bar_conservative_resolution_prefers_stop(self):
        bar = {"open": 100, "high": 120, "low": 80, "close": 110}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=115)
        self.assertEqual(result.exit_reason, "stop")
        self.assertEqual(result.exit_price, 90)

    def test_same_bar_target_only(self):
        bar = {"open": 100, "high": 120, "low": 95, "close": 110}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=115)
        self.assertEqual(result.exit_reason, "target")

    def test_same_bar_neither_hit_returns_close(self):
        bar = {"open": 100, "high": 105, "low": 98, "close": 102}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=115)
        self.assertEqual(result.exit_reason, "none")
        self.assertEqual(result.exit_price, 102)

    def test_margin_interest_scales_with_holding_days(self):
        cfg = em.ExecutionConfig(margin_annual_rate=0.0365)  # 1%/day for easy math
        interest_1d = em.margin_interest(1_000_000, 1, cfg)
        interest_5d = em.margin_interest(1_000_000, 5, cfg)
        self.assertAlmostEqual(interest_5d, interest_1d * 5)

    def test_gap_down_through_stop_fills_at_open_not_stop(self):
        # 前日終値100、ストップ90。当日は80で寄り付き(ギャップダウンでストップを飛び越え)。
        bar = {"open": 80, "high": 85, "low": 78, "close": 79}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=120)
        self.assertEqual(result.exit_reason, "stop")
        self.assertEqual(result.exit_price, 80)  # ストップ価格(90)ではなく始値(80)で約定

    def test_normal_stop_hit_without_gap_fills_at_stop_price(self):
        bar = {"open": 98, "high": 99, "low": 85, "close": 88}
        result = em.resolve_same_bar_exit(bar, stop_price=90, target_price=120)
        self.assertEqual(result.exit_price, 90)  # 始値(98)はストップより上なのでストップ価格で約定

    def test_suspected_limit_lock_detects_lock_at_official_limit_down_price(self):
        prior_close = 100.0
        limit_down = em.limit_down_price(prior_close)  # 公式テーブルに基づく値
        bar = {"open": limit_down, "high": limit_down, "low": limit_down, "close": limit_down}
        self.assertTrue(em.is_suspected_limit_lock(bar, prior_close=prior_close))

    def test_suspected_limit_lock_not_triggered_on_normal_day(self):
        bar = {"open": 98, "high": 102, "low": 95, "close": 99}
        self.assertFalse(em.is_suspected_limit_lock(bar, prior_close=100))

    def test_price_limit_band_matches_known_tier(self):
        # JPX公式ページ(2026-12-03確認、jpx.co.jp/equities/trading/domestic/06.html)の
        # 全30段のテーブルから抜粋して検証する。
        self.assertEqual(em.price_limit_band(80), 30)      # [0,100): 30円
        self.assertEqual(em.price_limit_band(450), 80)     # [200,500): 80円
        self.assertEqual(em.price_limit_band(600), 100)    # [500,700): 100円
        self.assertEqual(em.price_limit_band(800), 150)    # [700,1000): 150円
        self.assertEqual(em.price_limit_band(2500), 500)   # [2000,3000): 500円
        self.assertEqual(em.price_limit_band(8000), 1500)   # [7000,10000): 1500円
        self.assertEqual(em.price_limit_band(12000), 3000)  # [10000,15000): 3000円

    def test_price_limit_band_top_tier_is_flat_not_percentage(self):
        self.assertEqual(em.price_limit_band(60_000_000), 10_000_000)
        self.assertEqual(em.price_limit_band(600_000_000), 10_000_000)  # 上限を超えても一律

    def test_limit_up_and_down_are_symmetric_around_prior_close(self):
        prior_close = 1000.0
        band = em.price_limit_band(prior_close)
        self.assertEqual(em.limit_up_price(prior_close) - prior_close, band)
        self.assertEqual(prior_close - em.limit_down_price(prior_close), band)

    def test_detect_price_reset_ratio_flags_stock_split(self):
        # 前日終値1000円、当日始値480円(値幅制限150円の範囲を大きく超える)
        # -> 2分割(比率0.5付近)を示唆。
        ratio = em.detect_price_reset_ratio(1000.0, 480.0)
        self.assertIsNotNone(ratio)
        self.assertAlmostEqual(ratio, 0.48)

    def test_detect_price_reset_ratio_none_for_normal_gap(self):
        # 前日終値1000円、値幅制限150円の範囲内(当日始値900円)は通常の値動き。
        self.assertIsNone(em.detect_price_reset_ratio(1000.0, 900.0))

    def test_expanded_price_limit_band_quadruples_after_two_consecutive_locks(self):
        prior_close = 1000.0
        limit_up = em.limit_up_price(prior_close)
        bars = [
            {"high": prior_close, "low": prior_close, "close": prior_close, "open": prior_close},
            {"high": limit_up, "low": limit_up, "close": limit_up, "open": limit_up},  # day1: 連日ストップ高
            {"high": em.limit_up_price(limit_up), "low": em.limit_up_price(limit_up),
             "close": em.limit_up_price(limit_up), "open": em.limit_up_price(limit_up)},  # day2: 連日ストップ高
            {"high": 0, "low": 0, "close": 0, "open": 0},  # day3: 判定対象(値のみダミー)
        ]
        band = em.expanded_price_limit_band(bars, 3)
        normal_band = em.price_limit_band(float(bars[2]["close"]))
        self.assertEqual(band, normal_band * 4)


if __name__ == "__main__":
    unittest.main()
