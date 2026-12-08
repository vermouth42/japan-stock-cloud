import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import strategy_a_fundamentals as saf


def make_row(disc_date, disc_time, cur_per_type, cur_per_st, cur_fy_end, sales, op, np, fnp,
             *, cur_per_en=None, disc_no=None, doc_type=None, fnp2q=None,
             retro_rst=None, sig_chg_in_c=None, chg_by_as_rev=None, chg_ac_est=None,
             non_actual=False):
    if doc_type is None:
        doc_type = None if non_actual else f"{cur_per_type}FinancialStatements_Consolidated_JP"
    return {
        "DiscDate": disc_date, "DiscTime": disc_time, "DiscNo": disc_no,
        "DocType": doc_type, "CurPerType": cur_per_type,
        "CurPerSt": cur_per_st, "CurPerEn": cur_per_en or "", "CurFYEn": cur_fy_end,
        "Sales": "" if non_actual else str(sales),
        "OP": "" if non_actual else str(op),
        "NP": "" if non_actual else str(np),
        "EPS": "",
        "FNP": str(fnp) if fnp is not None else "",
        "FNP2Q": str(fnp2q) if fnp2q is not None else "",
        "RetroRst": "" if retro_rst is None else ("true" if retro_rst else "false"),
        "SigChgInC": "" if sig_chg_in_c is None else ("true" if sig_chg_in_c else "false"),
        "ChgByASRev": "" if chg_by_as_rev is None else ("true" if chg_by_as_rev else "false"),
        "ChgAcEst": "" if chg_ac_est is None else ("true" if chg_ac_est else "false"),
    }


class GuidanceSurpriseTests(unittest.TestCase):
    def test_fy_actual_compared_against_fy_forecast_only(self):
        # 直前開示(FY予想=1000万円)に対して、今回のFY実績が1200万円だった場合の
        # サプライズは+20%(通期実績は通期予想とのみ比較する)。
        rows = [
            make_row("2025-05-10", "15:00:00", "1Q", "2025-01-01", "2025-12-31", 100, 10, 5, 10_000_000),
            make_row("2025-11-10", "15:00:00", "FY", "2025-01-01", "2025-12-31", 500, 80, 12_000_000, 11_000_000),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertAlmostEqual(events[1].guidance_surprise_pct, 20.0, places=4)
        self.assertEqual(events[1].guidance_surprise_basis, "FY_vs_FY")

    def test_no_surprise_when_fiscal_year_differs(self):
        # 直前開示が別のFYの予想だった場合は比較しない(異なる期間を混同しない)。
        rows = [
            make_row("2025-05-10", "15:00:00", "1Q", "2024-01-01", "2024-12-31", 100, 10, 5, 9_000_000),
            make_row("2025-11-10", "15:00:00", "FY", "2025-01-01", "2025-12-31", 500, 80, 12_000_000, 11_000_000),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[1].guidance_surprise_pct)

    def test_quarterly_actual_not_compared_against_fy_forecast(self):
        # 第2回独立監査準備指示3章の指摘への対応: 1Q実績(累計)を通期予想と
        # 比較してサプライズを捏造してはならない(同期間の予想が存在しないため
        # データ不足としてNoneのまま)。
        rows = [
            make_row("2025-02-10", "15:00:00", "FY", "2024-01-01", "2024-12-31", 1000, 100, 50, 11_000_000),
            make_row("2025-05-10", "15:00:00", "1Q", "2025-01-01", "2025-12-31", 200, 20, 10, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[1].guidance_surprise_pct)
        self.assertIsNone(events[1].guidance_surprise_basis)
        # ただし進捗率(「サプライズ」ではない独立指標)は計算できる(直前有効FY予想が
        # 同一CurFYEnに存在しないため、ここではNoneになる点に注意。別テストで確認)。

    def test_half_year_actual_compared_against_half_year_forecast_when_available(self):
        # FNP2Q(半期予想)が公表されている場合は、2Q累計実績とFNP2Qを比較する
        # (指示書「四半期累計実績と対応する同期間予想の比較」)。
        rows = [
            make_row("2025-05-10", "15:00:00", "1Q", "2025-01-01", "2025-12-31", 100, 10, 5, None,
                     fnp2q=8_000_000),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 300, 30, 10_000_000, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertAlmostEqual(events[1].guidance_surprise_pct, 25.0, places=4)  # (10M-8M)/8M*100
        self.assertEqual(events[1].guidance_surprise_basis, "2Q_vs_2Q")

    def test_fy_progress_ratio_is_independent_of_surprise(self):
        # 四半期進捗率はサプライズとは別の独立した指標として常に算出する
        # (期間の単位が異なるため「予想比較」ではない、指示書「四半期進捗率を
        # 独立した研究指標として管理」)。
        rows = [
            make_row("2025-02-10", "15:00:00", "FY", "2024-01-01", "2024-12-31", 1000, 100, 50, None),
            make_row("2025-03-01", "15:00:00", "FY", "2025-01-01", "2025-12-31", 0, 0, 0, 10_000_000),
            make_row("2025-05-10", "15:00:00", "1Q", "2025-01-01", "2025-12-31", 200, 20, 2_500_000, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[2].guidance_surprise_pct)  # 1Qは同期間予想が無くサプライズ不可
        self.assertAlmostEqual(events[2].fy_progress_ratio_pct, 25.0, places=4)  # 2.5M/10M*100

    def test_skips_blank_forecast_to_find_last_valid_one(self):
        # 第2回独立監査準備指示3章の指摘「欠損によって最後の有効な予想を失う」への
        # 対応: 直前の開示(業績予想のみの修正発表でFNPが空)をスキップし、さらに
        # 前の有効なFNPを使う。
        rows = [
            make_row("2025-02-10", "15:00:00", "FY", "2024-01-01", "2024-12-31", 900, 90, 45, 10_000_000),
            make_row("2025-06-01", "09:00:00", "FY", "2024-01-01", "2024-12-31", None, None, None, None,
                     non_actual=True, doc_type="DividendForecastRevision"),  # FNP欄が空の修正発表
            make_row("2025-11-10", "15:00:00", "FY", "2024-01-01", "2024-12-31", 1200, 150, 12_000_000, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertAlmostEqual(events[2].guidance_surprise_pct, 20.0, places=4)  # (12M-10M)/10M*100


class DiscNoTieBreakIndependenceTests(unittest.TestCase):
    """Ver.9.1.1第3回独立監査前・必須検収指示2章反例⑦の回帰試験: 「同時刻開示のDiscNo
    変更でサプライズ判定が変化しない」。FY予想とFY実績が全く同じ(DiscDate, DiscTime)
    で開示された場合(同一バッチ)、DiscNoの大小をどちらに振っても、予想は「以前に
    利用可能」とは扱わず、サプライズは常にNone(算定不能)でなければならない。
    """

    def test_same_timestamp_disclosures_never_produce_a_surprise_regardless_of_discno_order(self):
        forecast_row = make_row("2025-11-10", "15:00:00", "FY", "2025-01-01", "2025-12-31",
                                 None, None, None, 10_000_000, non_actual=True,
                                 doc_type="EarnForecastRevision")
        actual_row = make_row("2025-11-10", "15:00:00", "FY", "2025-01-01", "2025-12-31",
                               500, 80, 12_000_000, 11_000_000)

        forecast_row["DiscNo"] = "00000000000001"
        actual_row["DiscNo"] = "00000000000002"
        events_forecast_first = saf.build_earnings_events("TEST", [forecast_row, actual_row])
        actual_event_a = [e for e in events_forecast_first if e.is_actual_disclosure][0]
        self.assertIsNone(actual_event_a.guidance_surprise_pct)
        self.assertIsNone(actual_event_a.guidance_surprise_basis)

        forecast_row["DiscNo"] = "00000000000002"
        actual_row["DiscNo"] = "00000000000001"
        events_actual_first = saf.build_earnings_events("TEST", [forecast_row, actual_row])
        actual_event_b = [e for e in events_actual_first if e.is_actual_disclosure][0]
        self.assertIsNone(actual_event_b.guidance_surprise_pct)
        self.assertIsNone(actual_event_b.guidance_surprise_basis)

    def test_strictly_earlier_timestamp_forecast_still_produces_a_surprise(self):
        # 同一バッチ除外が過剰でないことの確認: タイムスタンプが厳密に先行する予想は、
        # DiscNoの値に関係なく通常どおり比較対象になる。
        forecast_row = make_row("2025-05-10", "09:00:00", "FY", "2025-01-01", "2025-12-31",
                                 None, None, None, 10_000_000, non_actual=True,
                                 doc_type="EarnForecastRevision", disc_no="00000000000099")
        actual_row = make_row("2025-11-10", "15:00:00", "FY", "2025-01-01", "2025-12-31",
                               500, 80, 12_000_000, 11_000_000, disc_no="00000000000001")
        events = saf.build_earnings_events("TEST", [forecast_row, actual_row])
        actual_event = [e for e in events if e.is_actual_disclosure][0]
        self.assertAlmostEqual(actual_event.guidance_surprise_pct, 20.0, places=4)


class UpwardRevisionTests(unittest.TestCase):
    def test_detects_upward_revision_within_same_fiscal_year(self):
        rows = [
            make_row("2025-05-10", "15:00:00", "1Q", "2025-01-01", "2025-12-31", 100, 10, 5, 10_000_000),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 250, 40, 20, 12_000_000),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertTrue(events[1].is_upward_revision)


class YoyGrowthTests(unittest.TestCase):
    def test_matches_same_period_type_exactly_one_fiscal_year_earlier(self):
        rows = [
            make_row("2023-08-10", "15:00:00", "2Q", "2023-01-01", "2023-12-31", 80, 8, 4, None),
            make_row("2024-08-10", "15:00:00", "2Q", "2024-01-01", "2024-12-31", 100, 10, 5, None),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        # 2025-08-10の前年同期は2024-08-10(CurPerSt年=2024)。2023-08-10
        # (2年前)を誤って使わない。
        self.assertAlmostEqual(events[2].yoy_sales_growth_pct, 50.0, places=4)  # (150-100)/100*100

    def test_returns_none_when_no_prior_year_same_period_exists(self):
        rows = [make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None)]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[0].yoy_sales_growth_pct)

    def test_excludes_yoy_when_current_disclosure_is_retrospectively_restated(self):
        # 第2回独立監査準備指示3章「対象年度、対象期間、会計基準、連結範囲の一致」
        # への対応: 当期がRetroRst=trueの場合、前年同期比は比較基盤が異なるため
        # 計算しない(捏造しない)。
        rows = [
            make_row("2024-08-10", "15:00:00", "2Q", "2024-01-01", "2024-12-31", 100, 10, 5, None),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None,
                     retro_rst=True),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[1].yoy_sales_growth_pct)
        self.assertEqual(events[1].yoy_excluded_reason, "retrospective_restatement")

    def test_excludes_yoy_when_prior_year_disclosure_had_consolidation_scope_change(self):
        rows = [
            make_row("2024-08-10", "15:00:00", "2Q", "2024-01-01", "2024-12-31", 100, 10, 5, None,
                     sig_chg_in_c=True),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNone(events[1].yoy_sales_growth_pct)
        self.assertEqual(events[1].yoy_excluded_reason, "significant_change_in_consolidation_scope")


class ActualDisclosureAndCorrectionTests(unittest.TestCase):
    """第2回独立監査準備指示3章「訂正開示と原開示の関係...の管理」の回帰テスト。"""

    def test_pure_forecast_revision_is_not_an_actual_disclosure(self):
        rows = [make_row("2025-06-01", "09:00:00", "FY", "2024-01-01", "2024-12-31", None, None, None,
                          11_000_000, non_actual=True, doc_type="EarnForecastRevision")]
        events = saf.build_earnings_events("TEST", rows)
        self.assertFalse(events[0].is_actual_disclosure)

    def test_second_disclosure_of_same_period_is_flagged_as_correction(self):
        # 実例(DECISION_LOG.md): 銘柄コード66350のFY2025実績が2026-02-16開示と
        # 2026-03-04開示の2回提出されている(NPが184百万円→208百万円に変化)。
        rows = [
            make_row("2026-02-16", "12:00:00", "FY", "2025-01-01", "2025-12-31", 36_954, 638, 184, None,
                      cur_per_en="2025-12-31", disc_no="A"),
            make_row("2026-03-04", "15:30:00", "FY", "2025-01-01", "2025-12-31", 36_954, 638, 208, None,
                      cur_per_en="2025-12-31", disc_no="B"),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertFalse(events[0].is_correction)
        self.assertTrue(events[1].is_correction)

    def test_op_accelerating_ignores_correction_as_the_prior_period(self):
        rows = [
            make_row("2024-08-10", "15:00:00", "2Q", "2024-01-01", "2024-12-31", 100, 10, 5, None,
                      cur_per_en="2024-06-30"),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None,
                      cur_per_en="2025-06-30"),
            # 2025年2Qの訂正(同一対象期間、OPを大きく変えた訂正発表)。
            make_row("2025-09-01", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 999, 10, None,
                      cur_per_en="2025-06-30"),
            make_row("2026-08-10", "15:00:00", "2Q", "2026-01-01", "2026-12-31", 300, 60, 30, None,
                      cur_per_en="2026-06-30"),
        ]
        events = saf.build_earnings_events("TEST", rows)
        self.assertTrue(events[2].is_correction)
        # events[3](2026年2Q)自身のyoy_op_growth_pctも、訂正(OP=999)ではなく
        # 原開示(events[1]、OP=20)を前年同期として使う: (60-20)/20*100=200%。
        # 訂正を使ってしまうと(60-999)/999*100の異常値(負)になる。
        self.assertAlmostEqual(events[3].yoy_op_growth_pct, 200.0, places=4)
        # events[1](2025年2Q、原開示)のyoy_op_growth_pctは前年(events[0]、OP=10)比で
        # 100%。2026年の200%はこれより高いため、訂正を経由せずに正しく「加速している」
        # と判定されるはず。
        result = saf.is_op_accelerating(events, 3)
        self.assertTrue(result)


class AfterMarketCloseTests(unittest.TestCase):
    def test_handles_hhmmss_time_format_without_crashing(self):
        # J-QuantsのDiscTimeは"HH:MM:SS"形式(例: "12:00:00")。
        rows = [make_row("2025-08-04", "16:00:00", "2Q", "2025-01-01", "2025-12-31", 100, 10, 5, None)]
        events = saf.build_earnings_events("TEST", rows)
        self.assertIsNotNone(events[0].is_after_market_close)
        self.assertTrue(events[0].is_after_market_close)  # 16:00は後場引け(15:30)後

    def test_unknown_disc_time_is_flagged(self):
        rows = [make_row("2025-08-04", "", "2Q", "2025-01-01", "2025-12-31", 100, 10, 5, None)]
        events = saf.build_earnings_events("TEST", rows)
        self.assertFalse(events[0].disc_time_known)
        self.assertIsNone(events[0].is_after_market_close)


class OpAcceleratingTests(unittest.TestCase):
    def test_detects_acceleration_vs_prior_same_period(self):
        rows = [
            make_row("2024-08-10", "15:00:00", "2Q", "2024-01-01", "2024-12-31", 100, 10, 5, None),
            make_row("2025-08-10", "15:00:00", "2Q", "2025-01-01", "2025-12-31", 150, 20, 10, None),
            make_row("2026-08-10", "15:00:00", "2Q", "2026-01-01", "2026-12-31", 300, 60, 30, None),
        ]
        events = saf.build_earnings_events("TEST", rows)
        # 2025: OP yoy = (20-10)/10=100%。2026: OP yoy = (60-20)/20=200%。加速している。
        self.assertTrue(saf.is_op_accelerating(events, 2))


if __name__ == "__main__":
    unittest.main()
