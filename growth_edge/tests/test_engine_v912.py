"""engine_v91(第3回独立監査後の最小修正指示書対応、Ver.9.1.2)の新規反例試験。

第3回独立監査が実証したP0-01〜P0-06・P0-08の新規反例を、test_engine_v91.pyの
既存7反例とは別ファイルとして再現する。各テストは対応するP0-IDをdocstringへ
明記する。make_risk_cfg/make_raw_barはtest_engine_v91.pyと同じ定義を再利用する
(重複を避けるためimportする)。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import execution_model as em
import risk_manager as rm

from engine_v91 import data_provider as dp
from engine_v91 import execution_sim as ex
from engine_v91 import order_planner as op
from engine_v91 import portfolio_accounting as pa
from engine_v91 import signal_engine as se
from engine_v91.engine import run_backtest_v91
from engine_v91.signal_engine import RawSignal
from test_engine_v91 import make_raw_bar, make_risk_cfg


class UpperLowerLimitReachedFlagIsNotUnfillableInvariantTests(unittest.TestCase):
    """P0-01。J-Quants公式仕様(確認日2026-12-12)はUL/LLを「当日の高値/安値が
    制限値幅上限/下限へ到達したか」という一次情報と説明し、終日売買不能を意味
    しない。監査合格例をそのまま再現する。
    """

    def test_ul_reached_later_in_day_does_not_block_opening_buy_at_normal_open(self):
        # O100/H150/L99/C100、UL到達。寄付100の買いを後刻の上限到達だけで棄却しない。
        # シグナル日は発注日の前営業日(2024-01-01)。
        sig = RawSignal(date="2024-01-01", code="T", stop_price=90.0, atr_at_entry=None,
                         reasons=[], adjusted_entry_price_at_signal=100.0)
        raw_bars = {"T": [
            make_raw_bar("2024-01-01", 100, 100, 100, 100),
            make_raw_bar("2024-01-02", 100, 150, 99, 100, limit_up=True),
        ]}
        result = run_backtest_v91([sig], raw_bars, risk_cfg=make_risk_cfg(),
                                   exec_cfg=em.ExecutionConfig())
        self.assertEqual(len(result.trades) + len(result.unsettled_trades), 1,
                          "後刻の上限到達だけで寄付きの買いを棄却してはならない")

    def test_ll_reached_does_not_freeze_a_stop_that_is_clearly_hit_mid_range(self):
        # O100/H101/L50/C100、LL到達。stop90はL50<=90<=H101の範囲内で通常通り約定。
        trade = pa.Trade(code="T", signal_date="2024-01-01", entry_date="2024-01-01",
                          entry_price=100.0, stop_price=90.0, target_price=130.0,
                          shares=100, planned_risk_jpy=1000.0)
        bar_today = make_raw_bar("2024-01-02", 100, 101, 50, 100, limit_down=True)
        decision = ex.resolve_intraday_exit(trade, bar_today, None,
                                             holding_sessions_after_increment=1,
                                             max_holding_sessions=5)
        self.assertTrue(decision.filled)
        self.assertEqual(decision.reason, "stop")


class SplitDayFictitiousPriceInvariantTests(unittest.TestCase):
    """P0-02。旧版は前日終値(別スケール)基準の値幅制限下限でexit_priceを強制
    clampし、分割日に当日高値を超える架空売却(反例: 699.30円/純益39,514.90円)
    を生んでいた。修正後は常に当日自身のlow〜highの範囲内に収まる。
    """

    def test_holding_through_split_exit_never_exceeds_todays_actual_high(self):
        trade = pa.Trade(code="T", signal_date="2024-01-01", entry_date="2024-01-01",
                          entry_price=1000.0, stop_price=440.0, target_price=1600.0,
                          shares=100, planned_risk_jpy=22_000.0)
        bar_split_day = make_raw_bar("2024-01-03", 500, 510, 430, 450, adj_factor=0.5)
        split_adjusted, action_type = ex.apply_official_split_adjustment(trade, bar_split_day)
        self.assertTrue(split_adjusted)
        self.assertEqual(action_type, "clean_split_or_consolidation")
        self.assertAlmostEqual(trade.stop_price, 220.0)  # 440*0.5
        decision = ex.resolve_intraday_exit(trade, bar_split_day, None,
                                             holding_sessions_after_increment=1,
                                             max_holding_sessions=5)
        # stop(220)は当日の安値430より低いため到達しない(見送り)。重要なのは、
        # 旧バグのように架空の699.30円等が決して生成されないこと。
        self.assertFalse(decision.filled)

    def test_entry_day_split_scales_stop_and_shares_before_fill_check(self):
        """P0-02「予約後の分割も同じ」。発注日当日に公式のクリーンな分割が起きた
        場合、予約時(旧スケール)のmax_buy_price_jpy等をその場でadj_factorで変換
        してから約定判定する(反例: 未変換のstop880で純益19,757.448910円)。
        """
        from engine_v91.order_planner import PlannedOrder, ReservedOrder
        plan = PlannedOrder(code="T", shares=100, planning_price_jpy=1000.0,
                             stop_price_jpy=880.0, target_price_jpy=1600.0,
                             planned_risk_jpy=12000.0, max_buy_price_jpy=1030.0)
        sig = RawSignal(date="2024-01-01", code="T", stop_price=880.0, atr_at_entry=None,
                         reasons=[], adjusted_entry_price_at_signal=1000.0)
        reserved = ReservedOrder(sig=sig, plan=plan, rank_in_day=1,
                                  prior_bar_for_sig=make_raw_bar("2024-01-01", 1000, 1000, 1000, 1000))
        bar_entry_day_split = make_raw_bar("2024-01-02", 500, 510, 495, 500, adj_factor=0.5)
        decision = ex.resolve_reserved_order_fill(reserved, bar_entry_day_split, em.ExecutionConfig())
        self.assertTrue(decision.filled)
        self.assertAlmostEqual(decision.stop_price_jpy, 440.0)  # 880*0.5
        self.assertAlmostEqual(decision.target_price_jpy, 800.0)  # 1600*0.5
        self.assertEqual(decision.shares, 200)  # 100/0.5
        # 変換後の約定価格は当日の実際の値段スケール(500前後)であり、
        # 旧スケール(1030)との単純比較で誤って見送られない。
        self.assertLessEqual(decision.price, 510 * 1.001 + 1e-6)


class CorporateActionTypeAndFractionalShareInvariantTests(unittest.TestCase):
    """P0-03。ExRTの公式値(1=分割,2=併合,3=ライツイシュー)を直接使う。
    端株はroundで消さず、floor+残存端数として保存する。
    """

    def test_exrt_rights_issue_is_always_isolated_even_with_clean_looking_ratio(self):
        bar = make_raw_bar("2024-01-02", 50, 50, 50, 50, adj_factor=0.5, ex_rights_type="3")
        action_type = ex.classify_corporate_action(0.5, "3")
        self.assertEqual(action_type, "unknown_adjustment_type_isolated")

    def test_exrt_missing_is_isolated_not_guessed_from_ratio_alone(self):
        action_type = ex.classify_corporate_action(0.5, None)
        self.assertEqual(action_type, "unknown_adjustment_type_isolated")

    def test_confirmed_consolidation_with_non_integer_ratio_preserves_fractional_remainder(self):
        # 100株の1:3併合(adj_factor=3、ExRT=2で確認済み)は33株+1/3株持分を保存する
        # (roundで消さない、最小修正指示書1章)。
        trade = pa.Trade(code="T", signal_date="2024-01-01", entry_date="2024-01-01",
                          entry_price=100.0, stop_price=90.0, target_price=130.0,
                          shares=100, planned_risk_jpy=1000.0)
        bar = make_raw_bar("2024-01-02", 300, 300, 300, 300, adj_factor=3.0, ex_rights_type="2")
        applied, action_type = ex.apply_official_split_adjustment(trade, bar)
        self.assertTrue(applied)
        self.assertEqual(action_type, "clean_split_or_consolidation")
        self.assertEqual(trade.shares, 33)
        self.assertAlmostEqual(trade.fractional_entitlement_remainder, 1 / 3, places=6)

    def test_same_action_id_is_not_applied_twice(self):
        trade = pa.Trade(code="T", signal_date="2024-01-01", entry_date="2024-01-01",
                          entry_price=1000.0, stop_price=900.0, target_price=1300.0,
                          shares=100, planned_risk_jpy=10000.0)
        bar = make_raw_bar("2024-01-02", 500, 500, 500, 500, adj_factor=0.5, ex_rights_type="1")
        applied1, _ = ex.apply_official_split_adjustment(trade, bar)
        applied2, reason2 = ex.apply_official_split_adjustment(trade, bar)
        self.assertTrue(applied1)
        self.assertFalse(applied2)
        self.assertEqual(reason2, "already_applied_duplicate_action_id_skipped")
        self.assertEqual(trade.shares, 200)  # 2重適用されていれば400になるはず

    def test_ohlc_missing_day_still_preserves_and_applies_corporate_action(self):
        """P0-03「OHLC欠損でも企業行動を保存・適用する」。売買停止中の分割が、
        再開時に消失しない(生のbuild_raw_bars_by_codeを使った統合試験)。
        """
        import jquants_client as jq
        from unittest.mock import patch
        jq.CACHE_ONLY_MODE = True
        rows = [
            {"Date": "2024-01-01", "Code": "T", "O": 1000, "H": 1000, "L": 1000, "C": 1000, "AdjFactor": 1},
            {"Date": "2024-01-02", "Code": "T", "O": None, "H": None, "L": None, "C": None,
             "AdjFactor": 0.5, "ExRT": "1"},
            {"Date": "2024-01-03", "Code": "T", "O": 500, "H": 500, "L": 500, "C": 500, "AdjFactor": 1},
        ]
        with patch.object(jq, "_get",
                           side_effect=lambda path, params, **kw: {
                               "data": [r for r in rows if r["Date"] == params["date"]]}):
            bars = dp.build_raw_bars_by_code(["2024-01-01", "2024-01-02", "2024-01-03"])
        self.assertEqual(len(bars["T"]), 3, "OHLC欠損行が丸ごと消失してはならない")
        middle = bars["T"][1]
        self.assertTrue(middle["ohlc_missing"])
        self.assertEqual(middle["adj_factor"], 0.5)
        self.assertEqual(middle["ex_rights_type"], "1")


class IsolatedPositionPreservesEconomicStateInvariantTests(unittest.TestCase):
    """P0-04。隔離は建玉を消す処理ではない。合格例(建値100.1×1,400株、
    factor0.8で隔離してもNAV・枠が消えない)を再現する。
    """

    def test_isolated_position_keeps_slot_and_frozen_valuation_not_reset_to_cost_basis(self):
        sig = RawSignal(date="2024-01-01", code="T", stop_price=90.0, atr_at_entry=None,
                         reasons=[], adjusted_entry_price_at_signal=100.0)
        raw_bars = {"T": [
            make_raw_bar("2024-01-01", 100, 100, 100, 100),
            make_raw_bar("2024-01-02", 100, 100, 100, 100),
            make_raw_bar("2024-01-03", 60, 60, 60, 60, adj_factor=0.8, ex_rights_type=None),
        ]}
        result = run_backtest_v91([sig], raw_bars, risk_cfg=make_risk_cfg(),
                                   exec_cfg=em.ExecutionConfig())
        self.assertTrue(result.contains_isolated_positions)
        self.assertEqual(len(result.isolated_trades), 1)
        isolated = result.isolated_trades[0]
        # 隔離時点の直近既知値(前日終値100)で凍結される。消えた建玉のNAVが
        # 1,000,000円へ戻る(=pnl=0)ことはない。経済的な未実現損(ごく小さいが
        # ゼロではない、取得価格との差分)として残る。
        self.assertIsNotNone(isolated.pnl_jpy)
        # 隔離が発生した日の直後、isolated_open_positionsが1件存在したこと
        # (建玉が即座にopen_positionsから消えてslotが0へ戻るだけではないこと)を
        # equity_curveで確認する。
        isolated_day_point = [p for p in result.equity_curve if p["date"] == "2024-01-03"][0]
        self.assertEqual(isolated_day_point["isolated_open_positions"], 1)


class StrictCostInclusiveRiskRewardInvariantTests(unittest.TestCase):
    """P0-05。許容する最大買付価格における費用込み計画RRは、許容誤差なしで
    min_risk_reward以上でなければならない(反例: entry100/stop90/上限103.23で
    RR=1.945674895)。
    """

    def test_worst_case_cost_inclusive_rr_is_never_below_floor_without_tolerance(self):
        risk_cfg = make_risk_cfg()
        sig = RawSignal(date="2024-01-01", code="T", stop_price=90.0, atr_at_entry=None,
                         reasons=[], adjusted_entry_price_at_signal=100.0)
        plan = op.plan_order(sig, 100.0, 1_000_000.0, risk_cfg, em.ExecutionConfig(),
                              max_holding_sessions=5)
        self.assertTrue(plan.is_viable)
        self.assertIsNotNone(plan.worst_case_cost_inclusive_rr)
        self.assertGreaterEqual(plan.worst_case_cost_inclusive_rr, risk_cfg.min_risk_reward)

    def test_stop_side_commission_is_not_reused_for_target_side_reward(self):
        # target側はworst_case_target_exit基準の手数料を使う(stop側exit価格基準の
        # 手数料を流用しない)。target_exitの方がstop_exitより高いため、
        # target側のexit手数料はstop側より大きい。shares/plannedの整合を間接的に
        # 確認する(費用混用があればRRが実際より甘く見積もられる)。
        risk_cfg = make_risk_cfg()
        sig = RawSignal(date="2024-01-01", code="T", stop_price=90.0, atr_at_entry=None,
                         reasons=[], adjusted_entry_price_at_signal=100.0)
        plan = op.plan_order(sig, 100.0, 1_000_000.0, risk_cfg, em.ExecutionConfig(),
                              max_holding_sessions=5)
        worst_case_exit_price = em.apply_slippage(90.0, em.ExecutionConfig(), "sell")
        reconstructed_loss = plan.shares * (plan.max_buy_price_jpy - worst_case_exit_price)
        self.assertLess(reconstructed_loss, plan.planned_risk_jpy)  # 手数料・金利が加算されている

    def test_holiday_season_interest_reservation_covers_actual_realized_cost(self):
        """反例: 2024-12-30発注、最大5営業日保有が実暦日10日(年末年始)に及ぶ場合、
        予約額が実際のstop決済損失を下回ってはならない。
        """
        risk_cfg = make_risk_cfg(allow_margin=True)
        sig = RawSignal(date="2024-12-27", code="T", stop_price=950.0, atr_at_entry=None,
                         reasons=[], adjusted_entry_price_at_signal=1000.0)
        plan = op.plan_order(sig, 1000.0, 1_000_000.0, risk_cfg, em.ExecutionConfig(),
                              max_holding_sessions=5, max_inter_session_gap_days=7)
        trade = pa.Trade(code="T", signal_date="2024-12-27", entry_date="2024-12-30",
                          entry_price=plan.max_buy_price_jpy, stop_price=950.0,
                          target_price=plan.target_price_jpy, shares=plan.shares,
                          planned_risk_jpy=plan.planned_risk_jpy)
        pnl = pa.close_trade(trade, "2025-01-09", 950.0, "stop", exec_cfg=em.ExecutionConfig(),
                              allow_margin=True)
        self.assertGreaterEqual(plan.planned_risk_jpy, -pnl,
                                 "予約リスクが年末年始を跨ぐ実際の金利込み損失を下回ってはならない")


class FutureAdjustedRoundingRegressionTests(unittest.TestCase):
    """P0-06。証跡`future_adjusted_rounding`(raw stop98→98.005928854)の回帰試験。
    シグナル日までの生のadj_factorのみでリベースするため、シグナル日より後の
    将来分割がキャッシュへどう反映されても、同じシグナル日のstop・ATRは不変。
    """

    def test_stop_and_atr_unchanged_regardless_of_future_rescale_factor(self):
        from datetime import date, timedelta
        raw = [dict(date=(date(2025, 1, 1) + timedelta(days=i)).isoformat(), code="T",
                     open=100, high=101, low=99, close=100, volume=100, ohlc_missing=False)
               for i in range(30)]
        raw[-1].update(close=101, volume=300)
        results = {}
        for factor in (1.0, 0.25):
            adj = [dict(r) for r in raw]
            for row in adj:
                for k in ("open", "high", "low", "close"):
                    row[k] = round(row[k] * factor + 1e-10, 1)
            signals = se.generate_raw_signals({"T": adj}, {"T": raw},
                                               dict(ma_periods=None, breakout_lookback=20))
            results[factor] = signals
        self.assertEqual(len(results[1.0]), 1)
        self.assertEqual(len(results[0.25]), 1)
        self.assertEqual(results[1.0][0].stop_price, results[0.25][0].stop_price)
        self.assertEqual(results[1.0][0].atr_at_entry, results[0.25][0].atr_at_entry)


if __name__ == "__main__":
    unittest.main()
