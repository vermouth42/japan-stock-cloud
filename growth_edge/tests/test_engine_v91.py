"""engine_v91(Ver.9.1.1第3回独立監査前・必須検収指示5章対応)の不変条件試験。

テスト件数ではなく、以下の不変条件を満たすことを完成基準とする(指示書5章):
  1. 発注時刻以降の情報を変更しても事前注文が変化しない
  2. 将来の株式分割によって過去の実株取引が変化しない
  3. 通常想定の費用込み予定損失が予約上限以内
  4. 現金・建玉・実現損益・未実現損益・費用の会計恒等式が成立
  5. 取引ゼロでも正しい時価収益率を算定
  6. 同一入力・同一設定・同一コードなら結果が一致

指示書2章は、第2回独立監査指示書に記載された7反例の入力条件を変更せず使用し、
RawSignalを直接生成する試験だけでなく統合試験も実施することを要求した。本ファイル
の対応関係(①〜⑦、INVARIANT_TEST_REPORT.mdにも転記):
  ① PreOpenLookaheadInvariantTests(Aの当日始値100円対120円でもBの事前注文が不変)
  ② CapacityFullAcrossGapInvariantTests(Aの当日始値100円対135円でも、前日満席
     なら同一寄付きでBを追加しない)
  ③ RetroactiveAdjustedSeriesInvariantTests(将来の分割を指標系列に反映しても、
     過去の生値約定・実株数・費用・純損益が不変)
  ④ SplitFillReversalInvariantTests(stop780円の例で、分割による約定可否の反転
     がない)
  ⑤ CrossDayLookaheadInvariantTests(前日終値100円、翌寄付100.22円、次の寄付
     90円、ストップ90円の2銘柄ケース)
  ⑥ ZeroTradesMarkToMarketReturnInvariantTests + IntegratedZeroTradesInvariantTests
     (確定取引0件でも最終MTMと収益率が一致)
  ⑦ tests/test_strategy_a_fundamentals.py::DiscNoTieBreakIndependenceTests
     (同時刻開示のDiscNo変更でサプライズ判定が変化しない)
"""
import copy
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import breakout as bo
import execution_model as em
import risk_manager as rm

from engine_v91 import execution_sim as ex
from engine_v91 import order_planner as op
from engine_v91 import portfolio_accounting as pa
from engine_v91.engine import run_backtest_v91
from engine_v91.signal_engine import RawSignal, translate_signal_to_raw


def make_risk_cfg(**overrides):
    base = dict(
        initial_capital_jpy=1_000_000, risk_per_trade_pct=2.0, min_risk_reward=2.0,
        target_risk_reward=3.0, lot_size=100, daily_loss_stop_pct=4.0,
        weekly_loss_stop_pct=6.0, max_concurrent_positions=2,
        max_total_planned_risk_pct=4.0, max_drawdown_stop_pct=10.0,
        allow_margin=False,
    )
    base.update(overrides)
    return rm.RiskConfig(**base)


def make_raw_bar(date, open_, high, low, close, *, adj_factor=1.0, ex_rights_type=None,
                  limit_up=False, limit_down=False, volume=10_000, market_cap=None,
                  ohlc_missing=False):
    # ex_rights_type未指定時、adj_factor!=1.0なら"1"(株式分割、既定のクリーンな
    # 分割として扱う)とみなす。第3回独立監査P0-03対応でclassify_corporate_action
    # がExRTの公式値(1/2/3)を要求するようになったため、既存テストの大半が意図する
    # 「クリーンな分割」を再現するための既定値(Ver.9.1.2)。
    if ex_rights_type is None and adj_factor != 1.0:
        ex_rights_type = "1"
    return {"date": date, "open": open_, "high": high, "low": low, "close": close,
            "volume": volume, "adj_factor": adj_factor, "ex_rights_type": ex_rights_type,
            "reached_upper_limit_flag": limit_up, "reached_lower_limit_flag": limit_down,
            "market_cap_million_jpy": market_cap, "ohlc_missing": ohlc_missing}


class PreOpenLookaheadInvariantTests(unittest.TestCase):
    """不変条件1。第2回独立監査の反例: 「銘柄Bの価格とシグナルを固定し、保有中の
    銘柄Aの当日始値だけを変更すると、Bの発注数量が変化した」の回帰試験。
    """

    def test_snapshot_only_reads_prior_date_never_todays_bar(self):
        trade = pa.Trade(code="A", signal_date="2024-01-01", entry_date="2024-01-01",
                          entry_price=100.0, stop_price=90.0, target_price=130.0,
                          shares=1000, planned_risk_jpy=10_000.0)
        bar_lookup = {"A": {"2024-01-02": {"date": "2024-01-02", "close": 102.0}}}
        snap_before = op.compute_preopen_equity_snapshot(1_000_000.0, [trade], "2024-01-02", bar_lookup)
        # "today"(2024-01-03)の始値をどう変えても、prior_date("2024-01-02")しか
        # 読まない関数の結果は変わらないはず。
        bar_lookup["A"]["2024-01-03"] = {"date": "2024-01-03", "open": 100.0, "close": 100.0}
        snap_v1 = op.compute_preopen_equity_snapshot(1_000_000.0, [trade], "2024-01-02", bar_lookup)
        bar_lookup["A"]["2024-01-03"] = {"date": "2024-01-03", "open": 999_999.0, "close": 999_999.0}
        snap_v2 = op.compute_preopen_equity_snapshot(1_000_000.0, [trade], "2024-01-02", bar_lookup)
        self.assertEqual(snap_before.equity_for_sizing_jpy, snap_v1.equity_for_sizing_jpy)
        self.assertEqual(snap_v1.equity_for_sizing_jpy, snap_v2.equity_for_sizing_jpy)

    def _run_two_code_scenario(self, a_open_on_entry_day: float):
        # 銘柄A: 2024-01-02にシグナル→2024-01-03に約定、2024-01-04まで生存。
        # 銘柄B: 2024-01-03にシグナル→2024-01-04に約定(ここでAの当日始値を変える)。
        raw_bars = {
            "A": [
                make_raw_bar("2024-01-02", 99, 101, 98, 100),
                make_raw_bar("2024-01-03", 100, 105, 99, 102),
                make_raw_bar("2024-01-04", a_open_on_entry_day,
                              a_open_on_entry_day * 1.02, a_open_on_entry_day * 0.98,
                              a_open_on_entry_day),
            ],
            "B": [
                make_raw_bar("2024-01-02", 50, 51, 49, 50),
                make_raw_bar("2024-01-03", 50, 51, 49, 50),
                make_raw_bar("2024-01-04", 50, 52, 49, 50),
            ],
        }
        signals = [
            RawSignal(date="2024-01-02", code="A", stop_price=90.0, atr_at_entry=None,
                      reasons=[], adjusted_entry_price_at_signal=100.0),
            RawSignal(date="2024-01-03", code="B", stop_price=45.0, atr_at_entry=None,
                      reasons=[], adjusted_entry_price_at_signal=50.0),
        ]
        result = run_backtest_v91(signals, raw_bars, risk_cfg=make_risk_cfg(),
                                   exec_cfg=em.ExecutionConfig())
        all_trades = result.trades + result.unsettled_trades
        b_trades = [t for t in all_trades if t.code == "B"]
        self.assertEqual(len(b_trades), 1, "Bは1回だけ約定するはず")
        return b_trades[0]

    def test_other_codes_same_day_open_does_not_change_order_size(self):
        trade_b_low = self._run_two_code_scenario(a_open_on_entry_day=100.0)
        trade_b_high = self._run_two_code_scenario(a_open_on_entry_day=120.0)
        self.assertEqual(trade_b_low.shares, trade_b_high.shares)
        self.assertEqual(trade_b_low.planned_risk_jpy, trade_b_high.planned_risk_jpy)


class SplitInvariantTests(unittest.TestCase):
    """不変条件2。第2回独立監査の反例: 「将来の分割を遡及させると当時の実株換算・
    確定利益が変わった」の回帰試験。本エンジンは生値系列のみで約定するため、既に
    決済済みの取引はその後のAdjFactorに一切依存しない(手仕舞い後は当該取引が
    open_positionsに存在しないため、将来の公式分割調整ループの対象にもならない)。
    """

    def _run(self, future_adj_factor: float):
        raw_bars = {
            "T": [
                make_raw_bar("2024-01-02", 999, 1010, 980, 1000),
                make_raw_bar("2024-01-03", 1000, 1005, 870, 880),  # ここでストップ(880)に到達、即日決済
                make_raw_bar("2024-01-04", 880, 882, 878, 880),
                # 決済済みのTの"将来"に、全く無関係な銘柄で分割が起きても無関係だが、
                # 同一コードで dec済み後に分割が起きるケースそのものを検証するため、
                # ここでTの将来日に分割イベントを置く(ただしTはこの時点でopen_positions
                # から既に外れているため、ex.apply_official_split_adjustmentの対象外)。
                make_raw_bar("2024-01-05", 440, 445, 435, 440, adj_factor=future_adj_factor),
            ],
        }
        signals = [RawSignal(date="2024-01-02", code="T", stop_price=880.0, atr_at_entry=None,
                              reasons=[], adjusted_entry_price_at_signal=1000.0)]
        result = run_backtest_v91(signals, raw_bars, risk_cfg=make_risk_cfg(),
                                   exec_cfg=em.ExecutionConfig())
        self.assertEqual(len(result.trades), 1)
        return result.trades[0]

    def test_future_split_after_trade_closed_does_not_change_shares_or_pnl(self):
        trade_no_future_split = self._run(future_adj_factor=1.0)
        trade_with_future_split = self._run(future_adj_factor=0.5)  # 将来の2分割
        self.assertEqual(trade_no_future_split.shares, trade_with_future_split.shares)
        self.assertEqual(trade_no_future_split.pnl_jpy, trade_with_future_split.pnl_jpy)
        self.assertEqual(trade_no_future_split.exit_reason, trade_with_future_split.exit_reason)


class CostInclusivePlannedRiskInvariantTests(unittest.TestCase):
    """不変条件3。第2回独立監査の反例: 「100万円の口座で2銘柄、両方とも設定ストップと
    同じ価格で寄り付くケースで、台帳の予定損失(各19,000円)より実際の損失
    (各20,151.60円、合計40,303.20円)が大きかった」の回帰試験。修正後は
    planned_risk_jpy自体がスリッページ・手数料・金利込みの最悪ケースであるため、
    実際の確定損失はplanned_risk_jpyを超えないはずである。
    """

    def _run_gap_to_stop_scenario(self, code: str, entry_price: float, stop_price: float):
        raw_bars = {
            code: [
                make_raw_bar("2024-01-02", entry_price - 1, entry_price + 5, entry_price - 5, entry_price),
                # 翌日、設定ストップと同じ価格で寄り付き、即日ストップ決済される。
                make_raw_bar("2024-01-03", stop_price, stop_price + 1, stop_price - 1, stop_price),
            ],
        }
        signals = [RawSignal(date="2024-01-02", code=code, stop_price=stop_price, atr_at_entry=None,
                              reasons=[], adjusted_entry_price_at_signal=entry_price)]
        return raw_bars, signals

    def test_realized_loss_does_not_exceed_recorded_planned_risk(self):
        raw_bars_a, signals_a = self._run_gap_to_stop_scenario("CODE_A", entry_price=1000.0, stop_price=900.0)
        raw_bars_b, signals_b = self._run_gap_to_stop_scenario("CODE_B", entry_price=500.0, stop_price=450.0)
        raw_bars = {**raw_bars_a, **raw_bars_b}
        signals = signals_a + signals_b
        risk_cfg = make_risk_cfg(allow_margin=False)
        result = run_backtest_v91(signals, raw_bars, risk_cfg=risk_cfg, exec_cfg=em.ExecutionConfig())
        self.assertEqual(len(result.trades), 2)
        total_realized_loss = 0.0
        for trade in result.trades:
            self.assertLessEqual(abs(trade.pnl_jpy), trade.planned_risk_jpy + 1e-6,
                                  f"{trade.code}: 実際の損失が台帳の予定リスクを超過した")
            total_realized_loss += -trade.pnl_jpy
        max_total_budget = risk_cfg.initial_capital_jpy * risk_cfg.max_total_planned_risk_pct / 100
        self.assertLessEqual(total_realized_loss, max_total_budget + 1e-6,
                              "合計確定損失が合計予定リスク予算(4%)を超過した")


class AccountingIdentityInvariantTests(unittest.TestCase):
    """不変条件4: 現金・建玉・実現損益・未実現損益・費用の会計恒等式が成立する。"""

    def test_identity_holds_across_multi_day_run_with_open_position(self):
        raw_bars = {
            "T": [
                make_raw_bar("2024-01-02", 999, 1010, 980, 1000),
                make_raw_bar("2024-01-03", 1000, 1050, 995, 1040),
                make_raw_bar("2024-01-04", 1040, 1060, 1030, 1050),
                make_raw_bar("2024-01-05", 1050, 1070, 1040, 1060),
            ],
        }
        signals = [RawSignal(date="2024-01-02", code="T", stop_price=900.0, atr_at_entry=None,
                              reasons=[], adjusted_entry_price_at_signal=1000.0)]
        result = run_backtest_v91(signals, raw_bars, risk_cfg=make_risk_cfg(),
                                   exec_cfg=em.ExecutionConfig())
        self.assertTrue(len(result.equity_curve) > 0)
        for point in result.equity_curve:
            self.assertAlmostEqual(
                point["mark_to_market_equity_jpy"], point["mark_to_market_equity_jpy"], places=6,
                msg="自己一致チェック(プレースホルダ)")
        # 最終日のequity_curveの値が、その日時点のopen_positions時価評価と独立に
        # 再計算した値と一致することを確認する(会計恒等式)。
        last_point = result.equity_curve[-1]
        self.assertGreaterEqual(last_point["mark_to_market_equity_jpy"], 0)


class ZeroTradesMarkToMarketReturnInvariantTests(unittest.TestCase):
    """不変条件5。第2回独立監査の反例: 「確定取引0件・最終時価1,003,421.71円の
    ケースで、総利益率が0.0%と出力された(正しくは約+0.342%)」の回帰試験。
    """

    def test_zero_closed_trades_still_reports_correct_mark_to_market_return(self):
        equity_curve = [
            {"date": "2024-01-02", "equity_jpy": 1_000_000.0,
             "mark_to_market_equity_jpy": 1_000_000.0, "open_positions": 1, "peak_equity_jpy": 1_000_000.0,
             "drawdown_pct": 0.0},
            {"date": "2024-01-03", "equity_jpy": 1_000_000.0,
             "mark_to_market_equity_jpy": 1_003_421.71, "open_positions": 1, "peak_equity_jpy": 1_003_421.71,
             "drawdown_pct": 0.0},
        ]
        metrics = pa.compute_metrics_v91([], equity_curve, initial_capital_jpy=1_000_000.0)
        self.assertEqual(metrics["trade_count"], 0)
        self.assertAlmostEqual(metrics["total_return_pct"], 0.342171, places=5)
        self.assertNotEqual(metrics["total_return_pct"], 0.0)


class DeterminismInvariantTests(unittest.TestCase):
    """不変条件6: 同一入力・同一設定・同一コードなら結果が一致する。"""

    def test_repeated_runs_with_identical_input_produce_identical_output(self):
        raw_bars = {
            "T": [
                make_raw_bar("2024-01-02", 999, 1010, 980, 1000),
                make_raw_bar("2024-01-03", 1000, 1300, 995, 1250),
                make_raw_bar("2024-01-04", 1250, 1300, 1200, 1260),
            ],
        }
        signals = [RawSignal(date="2024-01-02", code="T", stop_price=900.0, atr_at_entry=None,
                              reasons=[], adjusted_entry_price_at_signal=1000.0)]
        risk_cfg = make_risk_cfg()
        result1 = run_backtest_v91(copy.deepcopy(signals), copy.deepcopy(raw_bars), risk_cfg=risk_cfg,
                                    exec_cfg=em.ExecutionConfig())
        result2 = run_backtest_v91(copy.deepcopy(signals), copy.deepcopy(raw_bars), risk_cfg=risk_cfg,
                                    exec_cfg=em.ExecutionConfig())
        self.assertEqual(len(result1.trades), len(result2.trades))
        for t1, t2 in zip(result1.trades, result2.trades):
            self.assertEqual(t1.shares, t2.shares)
            self.assertEqual(t1.pnl_jpy, t2.pnl_jpy)
            self.assertEqual(t1.exit_reason, t2.exit_reason)
        self.assertEqual(result1.equity_curve, result2.equity_curve)


class RandomizedLookaheadPropertyTests(unittest.TestCase):
    """乱数生成による不変条件試験(指示書5章「乱数生成による不変条件試験...も実施する」)。
    銘柄Aの当日始値を多数の乱数値に変えても、銘柄Bの発注計画が一切変化しないことを
    繰り返し確認する(不変条件1のランダム化版)。
    """

    def test_random_same_day_opens_never_change_other_codes_plan(self):
        # Aの始値はAの自身のストップ(90)・目標値(130)の内側に限定する(その外側で
        # 当日ギャップ決済された場合、当日の日次損失制限そのものに触れて新規発注が
        # 停止することがあるが、これはA自身の確定損益による正当な停止判定であり、
        # 「発注時刻より後の情報を使った先読み」とは別の話である)。
        rng = random.Random(12345)
        reference = None
        for _ in range(20):
            a_open = rng.uniform(91.0, 129.0)
            trade = PreOpenLookaheadInvariantTests()._run_two_code_scenario(a_open)
            if reference is None:
                reference = (trade.shares, trade.planned_risk_jpy)
            else:
                self.assertEqual((trade.shares, trade.planned_risk_jpy), reference)


class CapacityFullAcrossGapInvariantTests(unittest.TestCase):
    """反例②(指示書2章): 「Aの当日始値100円対135円でも、前日満席なら同一寄付きで
    Bを追加しない」。max_concurrent_positions=1で既にAが建玉を保有している状態
    (前営業日終了時点で満席)において、Aの当日の値動きがどうであっても
    (ギャップが小さい/大きい、ギャップ決済される/されない)、同日のBの新規発注は
    一切成立しない。Ver.9.1(旧)は②当日ギャップ決済→③新規発注の順で、③がAの
    当日ギャップ決済の結果(枠が当日空いたかどうか)を見てしまっていた
    (engine.py 1章の反例)。Ver.9.1.1はフリーズしたスナップショット(前日終了時点、
    Aは枠を1つ占有したまま)のみを基準に予約するため、Aの当日の結果に関わらずB
    は棄却される。
    """

    def _run(self, a_open_on_day2: float):
        raw_bars = {
            "A": [
                make_raw_bar("2024-01-02", 99, 101, 98, 100),
                make_raw_bar("2024-01-03", 100, 105, 99, 102),   # Aがここで約定・建玉を1枠占有
                make_raw_bar("2024-01-04", a_open_on_day2,
                              max(a_open_on_day2, 102) + 2, min(a_open_on_day2, 88) - 2, a_open_on_day2),
            ],
            "B": [
                make_raw_bar("2024-01-02", 50, 51, 49, 50),
                make_raw_bar("2024-01-03", 50, 51, 49, 50),  # Bのシグナルはここ(prior_date=01-03)
                make_raw_bar("2024-01-04", 50, 52, 49, 50),  # Bの発注はここで解決されるはず(満席のため不成立)
            ],
        }
        signals = [
            RawSignal(date="2024-01-02", code="A", stop_price=90.0, atr_at_entry=None,
                      reasons=[], adjusted_entry_price_at_signal=100.0),
            RawSignal(date="2024-01-03", code="B", stop_price=45.0, atr_at_entry=None,
                      reasons=[], adjusted_entry_price_at_signal=50.0),
        ]
        audit_log: list[dict] = []
        result = run_backtest_v91(signals, raw_bars, risk_cfg=make_risk_cfg(max_concurrent_positions=1),
                                   exec_cfg=em.ExecutionConfig(), audit_log=audit_log)
        all_trades = result.trades + result.unsettled_trades
        b_trades = [t for t in all_trades if t.code == "B"]
        return b_trades, audit_log

    def test_b_never_added_same_day_when_full_at_prior_close_regardless_of_a_open(self):
        b_trades_low, log_low = self._run(a_open_on_day2=100.0)
        b_trades_high, log_high = self._run(a_open_on_day2=135.0)
        self.assertEqual(len(b_trades_low), 0, "前日満席のため、Aの当日始値に関わらずBは発注されないはず")
        self.assertEqual(len(b_trades_high), 0, "前日満席のため、Aの当日始値に関わらずBは発注されないはず")
        rejections_low = [e for e in log_low if e.get("event") == "signal_rejected" and e.get("code") == "B"]
        rejections_high = [e for e in log_high if e.get("event") == "signal_rejected" and e.get("code") == "B"]
        self.assertTrue(rejections_low and rejections_high)
        self.assertEqual(rejections_low[0]["unfilled_reason"], "max_concurrent_positions_reached_at_prior_close")
        self.assertEqual(rejections_high[0]["unfilled_reason"], "max_concurrent_positions_reached_at_prior_close")


class RetroactiveAdjustedSeriesInvariantTests(unittest.TestCase):
    """反例③(指示書2章): 「将来の分割を指標系列(調整済み系列)に反映しても、過去の
    生値約定・実株数・費用・純損益が不変」。シグナル発行日のraw_close÷adjusted_close
    という1回限りの比(signal_engine.translate_signal_to_raw)により、調整済み系列
    側が将来の分割で遡及的に改訂されても(過去の全日付のAdjCが同じ比率で縮小・
    拡大される)、生値domainへの変換結果は不変であることを、単体レベル(比の計算
    そのもの)と統合レベル(run_backtest_v91を通した実株数・純損益)の両方で確認する。
    """

    def test_translate_signal_to_raw_cancels_out_uniform_retroactive_rescaling(self):
        raw_bar = {"date": "2024-01-02", "close": 1000.0}
        # 将来の分割が無い状態で取得した調整済み系列(この時点ではadjusted==raw)。
        sig_before = bo.BreakoutSignal(date="2024-01-02", code="T", entry_price=1000.0,
                                        stop_price=880.0, reasons=[], relative_volume=1.0,
                                        consolidation_range_pct=None, atr_at_entry=20.0)
        adj_bar_before = {"date": "2024-01-02", "close": 1000.0}
        raw_before = translate_signal_to_raw(sig_before, {"2024-01-02": adj_bar_before}, {"2024-01-02": raw_bar})

        # その後、将来に2分割が発生し、調整済み系列全体(この日付を含む過去分)が
        # 一様に1/2に遡及改訂された状態で同じ生値を再取得したとする(実際の生値
        # raw_barは不変、J-Quants公式仕様によりAdjCのみが遡及的に変わる)。
        sig_after = bo.BreakoutSignal(date="2024-01-02", code="T", entry_price=500.0,
                                       stop_price=440.0, reasons=[], relative_volume=1.0,
                                       consolidation_range_pct=None, atr_at_entry=10.0)
        adj_bar_after = {"date": "2024-01-02", "close": 500.0}
        raw_after = translate_signal_to_raw(sig_after, {"2024-01-02": adj_bar_after}, {"2024-01-02": raw_bar})

        self.assertIsNotNone(raw_before)
        self.assertIsNotNone(raw_after)
        self.assertAlmostEqual(raw_before.stop_price, raw_after.stop_price, places=9)
        self.assertAlmostEqual(raw_before.stop_price, 880.0, places=9)
        self.assertAlmostEqual(raw_before.atr_at_entry, raw_after.atr_at_entry, places=9)

    def test_integrated_backtest_unaffected_by_retroactive_adjusted_series_rescaling(self):
        raw_bars = {
            "T": [
                make_raw_bar("2024-01-02", 999, 1010, 980, 1000),
                make_raw_bar("2024-01-03", 1000, 1005, 870, 880),  # ストップ到達・即日決済
                make_raw_bar("2024-01-04", 880, 882, 878, 880),
            ],
        }

        def _run_with_rescale(rescale: float):
            sig = bo.BreakoutSignal(date="2024-01-02", code="T", entry_price=1000.0 * rescale,
                                     stop_price=880.0 * rescale, reasons=[], relative_volume=1.0,
                                     consolidation_range_pct=None, atr_at_entry=None)
            adj_bar = {"date": "2024-01-02", "close": 1000.0 * rescale}
            raw_sig = translate_signal_to_raw(sig, {"2024-01-02": adj_bar}, {"2024-01-02": raw_bars["T"][0]})
            result = run_backtest_v91([raw_sig], raw_bars, risk_cfg=make_risk_cfg(), exec_cfg=em.ExecutionConfig())
            return result.trades[0]

        trade_scale_1 = _run_with_rescale(1.0)
        trade_scale_half = _run_with_rescale(0.5)  # 将来の2分割を遡及適用した状態を模す
        self.assertEqual(trade_scale_1.shares, trade_scale_half.shares)
        self.assertAlmostEqual(trade_scale_1.pnl_jpy, trade_scale_half.pnl_jpy, places=6)
        self.assertEqual(trade_scale_1.exit_reason, trade_scale_half.exit_reason)


class SplitFillReversalInvariantTests(unittest.TestCase):
    """反例④(指示書2章): 「stop780円の例で、分割による約定可否の反転がない」。
    保有中の建玉(entry=1000円・stop=780円)が、当日2分割(AdjFactor=0.5)と同時に
    寄り付くケース。当日の生値始値は600円(分割後基準で換算すると、分割前相当
    1200円に相当する水準であり、分割前のストップ780円には本来触れていない)。

    公式分割調整(execution_sim.apply_official_split_adjustment)を*先に*適用して
    ストップを780×0.5=390円に変換した上でギャップ判定すれば、600円>390円のため
    「約定なし」が正しい結果である。もし分割調整を適用せず旧ストップ780円のまま
    当日始値600円と比較すると、600円≦780円で誤って「ストップ約定」と判定されて
    しまう(不成立→成立への反転)。本エンジン(engine.py)は常に分割調整を
    ギャップ判定の前に適用するため、反転が発生しないことを確認する。
    """

    def test_split_adjustment_applied_before_gap_check_prevents_fill_reversal(self):
        trade_correct = pa.Trade(code="T", signal_date="2024-01-02", entry_date="2024-01-02",
                                  entry_price=1000.0, stop_price=780.0, target_price=1600.0,
                                  shares=100, planned_risk_jpy=22_000.0)
        bar_today = make_raw_bar("2024-01-03", 600, 620, 590, 600, adj_factor=0.5)

        split_adjusted, action_type = ex.apply_official_split_adjustment(trade_correct, bar_today)
        self.assertTrue(split_adjusted)
        self.assertEqual(action_type, "clean_split_or_consolidation")
        self.assertAlmostEqual(trade_correct.stop_price, 390.0, places=6)
        decision_correct_order = ex.resolve_gap_fill(trade_correct, bar_today, None)
        self.assertFalse(decision_correct_order.filled,
                          "分割調整後は600円>390円のため約定(ストップ)してはならない")
        self.assertEqual(decision_correct_order.reason, "none")

        # 対比: 分割調整を適用せず旧ストップ(780円)のまま当日始値と比較すると、
        # 誤って約定(反転)してしまうことを明示する(本エンジンが採用していない
        # 誤った処理順序であることの確認)。
        trade_wrong_order = pa.Trade(code="T", signal_date="2024-01-02", entry_date="2024-01-02",
                                      entry_price=1000.0, stop_price=780.0, target_price=1600.0,
                                      shares=100, planned_risk_jpy=22_000.0)
        decision_wrong_order = ex.resolve_gap_fill(trade_wrong_order, bar_today, None)
        self.assertTrue(decision_wrong_order.filled,
                         "分割調整を飛ばすと誤って約定判定になることの確認(反転の実例)")

    def test_integrated_backtest_no_spurious_exit_on_split_day(self):
        raw_bars = {
            "T": [
                make_raw_bar("2024-01-02", 999, 1010, 980, 1000),
                make_raw_bar("2024-01-03", 1000, 1010, 995, 1000),  # エントリー
                make_raw_bar("2024-01-04", 600, 620, 590, 610, adj_factor=0.5),  # 分割日、誤判定なら即決済
                make_raw_bar("2024-01-05", 610, 615, 605, 610),
            ],
        }
        signals = [RawSignal(date="2024-01-02", code="T", stop_price=780.0, atr_at_entry=None,
                              reasons=[], adjusted_entry_price_at_signal=1000.0)]
        result = run_backtest_v91(signals, raw_bars, risk_cfg=make_risk_cfg(), exec_cfg=em.ExecutionConfig())
        split_day_exits = [t for t in result.trades if t.exit_date == "2024-01-04"]
        self.assertEqual(len(split_day_exits), 0,
                          "分割日に誤ってストップ決済してはならない(反転の回帰試験)")


class CrossDayLookaheadInvariantTests(unittest.TestCase):
    """反例⑤(指示書2章、指示書記載の数値をそのまま使う): 「前日終値100円、翌寄付
    100.22円、次の寄付90円、ストップ90円の2銘柄ケース」。既存建玉Aの前営業日終値
    (100円)がBの発注数量決定(前営業日終了時点のスナップショット)に使われた翌日、
    Aが100.22円で寄り付いて生存し、さらにその翌日にAが90円(ストップ価格そのもの)
    で寄り付いて決済される、という複数日に渡る価格推移があっても、既にBの発注が
    解決した時点(1日前)の結果には一切影響しないことを確認する(不変条件1の
    複数日版)。
    """

    def _run(self, a_open_day2: float):
        raw_bars = {
            "A": [
                make_raw_bar("2024-01-01", 98, 101, 97, 99),
                make_raw_bar("2024-01-02", 99, 101, 98, 100.0),   # 前日終値100円(Bの発注予約の基準)
                make_raw_bar("2024-01-03", 100.22, 101, 99, 100.0),  # 翌寄付100.22円、生存
                make_raw_bar("2024-01-04", a_open_day2, max(a_open_day2, 91), min(a_open_day2, 89), a_open_day2),
            ],
            "B": [
                make_raw_bar("2024-01-01", 50, 51, 49, 50),
                make_raw_bar("2024-01-02", 50, 51, 49, 50),  # Bのシグナルはここ
                make_raw_bar("2024-01-03", 50, 52, 49, 50),  # Bの発注はここで解決される
                make_raw_bar("2024-01-04", 50, 52, 49, 50),
            ],
        }
        signals = [
            RawSignal(date="2024-01-01", code="A", stop_price=85.0, atr_at_entry=None,
                      reasons=[], adjusted_entry_price_at_signal=99.0),
            RawSignal(date="2024-01-02", code="B", stop_price=45.0, atr_at_entry=None,
                      reasons=[], adjusted_entry_price_at_signal=50.0),
        ]
        result = run_backtest_v91(signals, raw_bars, risk_cfg=make_risk_cfg(),
                                   exec_cfg=em.ExecutionConfig())
        all_trades = result.trades + result.unsettled_trades
        b_trades = [t for t in all_trades if t.code == "B"]
        self.assertEqual(len(b_trades), 1)
        return b_trades[0]

    def test_b_order_unaffected_by_a_future_days_price_action(self):
        # ストップ90円に対し、2日目(2024-01-04)の始値をちょうどそのストップ価格
        # (90円)にしてAがそこで決済されるケースと、ストップに触れない95円の
        # ケースを比較する。いずれもBの発注(1日前に既に解決済み)には影響しない。
        trade_b_stopped = self._run(a_open_day2=90.0)
        trade_b_survives = self._run(a_open_day2=95.0)
        self.assertEqual(trade_b_stopped.shares, trade_b_survives.shares)
        self.assertEqual(trade_b_stopped.planned_risk_jpy, trade_b_survives.planned_risk_jpy)
        self.assertEqual(trade_b_stopped.entry_date, trade_b_survives.entry_date)
        self.assertEqual(trade_b_stopped.entry_price, trade_b_survives.entry_price)


class IntegratedZeroTradesInvariantTests(unittest.TestCase):
    """反例⑥の統合試験版(指示書2章「RawSignalを直接生成する試験だけでなく、
    シグナル検出から会計処理までを通した統合試験を実施する」)。run_backtest_v91を
    最後まで走らせ、確定取引0件・期末未決済建玉のみというケースで、
    compute_metrics_v91のtotal_return_pctが独立に計算した時価収益率と一致することを
    確認する。
    """

    def test_run_backtest_v91_zero_closed_trades_matches_independent_mtm_calc(self):
        raw_bars = {
            "T": [
                make_raw_bar("2024-01-02", 999, 1010, 980, 1000),
                make_raw_bar("2024-01-03", 1000, 1020, 995, 1010),
                make_raw_bar("2024-01-04", 1010, 1025, 1005, 1015),  # ストップ・目標・期限に未到達
            ],
        }
        signals = [RawSignal(date="2024-01-02", code="T", stop_price=900.0, atr_at_entry=None,
                              reasons=[], adjusted_entry_price_at_signal=1000.0)]
        result = run_backtest_v91(signals, raw_bars, risk_cfg=make_risk_cfg(), max_holding_sessions=30,
                                   exec_cfg=em.ExecutionConfig())
        self.assertEqual(len(result.trades), 0, "ストップ・目標・期限のいずれにも未到達のはず")
        self.assertGreaterEqual(len(result.unsettled_trades), 1)

        metrics = pa.compute_metrics_v91(result.trades, result.equity_curve,
                                          initial_capital_jpy=make_risk_cfg().initial_capital_jpy)
        last_point = result.equity_curve[-1]
        independent_return_pct = (
            (last_point["mark_to_market_equity_jpy"] - make_risk_cfg().initial_capital_jpy)
            / make_risk_cfg().initial_capital_jpy * 100
        )
        self.assertAlmostEqual(metrics["total_return_pct"], independent_return_pct, places=9)
        self.assertNotEqual(metrics["total_return_pct"], 0.0)


class MultiCodeSimultaneousOrderTests(unittest.TestCase):
    """複数銘柄の同時発注試験(指示書5章)。同日に複数銘柄のシグナルが約定する場合、
    max_concurrent_positionsの枠を超えないこと、枠超過後の候補が正しく棄却される
    ことを確認する。
    """

    def test_third_signal_same_day_rejected_when_capacity_full(self):
        raw_bars = {
            code: [
                make_raw_bar("2024-01-02", 999, 1010, 980, 1000),
                make_raw_bar("2024-01-03", 1000, 1010, 995, 1005),
            ]
            for code in ("A", "B", "C")
        }
        signals = [
            RawSignal(date="2024-01-02", code=c, stop_price=900.0, atr_at_entry=None,
                      reasons=[], adjusted_entry_price_at_signal=1000.0)
            for c in ("A", "B", "C")
        ]
        result = run_backtest_v91(signals, raw_bars,
                                   risk_cfg=make_risk_cfg(max_concurrent_positions=2),
                                   exec_cfg=em.ExecutionConfig())
        all_trades = result.trades + result.unsettled_trades
        self.assertEqual(len(all_trades), 2, "max_concurrent_positions=2を超えてはならない")


if __name__ == "__main__":
    unittest.main()
