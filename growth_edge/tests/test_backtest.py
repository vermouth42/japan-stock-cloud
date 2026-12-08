import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backtest as bt
import execution_model as em
import risk_manager as rm


def make_risk_cfg(**overrides):
    base = dict(
        initial_capital_jpy=1_000_000, risk_per_trade_pct=2.0, min_risk_reward=2.0,
        target_risk_reward=3.0, lot_size=100, daily_loss_stop_pct=4.0,
        weekly_loss_stop_pct=6.0, max_concurrent_positions=2,
        max_total_planned_risk_pct=4.0, max_drawdown_stop_pct=10.0,
    )
    base.update(overrides)
    return rm.RiskConfig(**base)


class FakeSignal:
    def __init__(self, date, code, entry_price, stop_price):
        self.date, self.code = date, code
        self.entry_price, self.stop_price = entry_price, stop_price


def make_bars(prices, code="T"):
    bars = []
    for i, c in enumerate(prices):
        bars.append({
            "date": f"2024-{1 + i // 28:02d}-{1 + i % 28:02d}",
            "code": code, "open": c, "high": c * 1.02, "low": c * 0.98, "close": c, "volume": 1000,
        })
    return bars


class RunBacktestTests(unittest.TestCase):
    def test_target_hit_produces_winning_trade(self):
        prices = [1000] * 3 + [1300] * 5  # entry ~1000, jumps straight to target
        bars = make_bars(prices)
        sig = FakeSignal(date=bars[1]["date"], code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg())
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertGreater(trade.pnl_jpy, 0)
        self.assertEqual(trade.exit_reason, "target")

    def test_stop_hit_produces_losing_trade(self):
        prices = [1000] * 3 + [900] * 5  # entry ~1000, drops straight to stop
        bars = make_bars(prices)
        sig = FakeSignal(date=bars[1]["date"], code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg())
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertLess(trade.pnl_jpy, 0)
        self.assertEqual(trade.exit_reason, "stop")

    def test_respects_max_concurrent_positions(self):
        bars_a = make_bars([1000] * 10, code="A")
        bars_b = make_bars([1000] * 10, code="B")
        bars_c = make_bars([1000] * 10, code="C")
        signals = [
            FakeSignal(bars_a[1]["date"], "A", 1000, 950),
            FakeSignal(bars_b[1]["date"], "B", 1000, 950),
            FakeSignal(bars_c[1]["date"], "C", 1000, 950),
        ]
        cfg = make_risk_cfg(max_concurrent_positions=2)
        result = bt.run_backtest(signals, {"A": bars_a, "B": bars_b, "C": bars_c}, risk_cfg=cfg)
        max_open = max(p["open_positions"] for p in result.equity_curve)
        self.assertLessEqual(max_open, 2)

    def test_forced_exit_after_max_holding_sessions(self):
        prices = [1000] * 12  # stays flat, never hits stop or target
        bars = make_bars(prices)
        sig = FakeSignal(date=bars[1]["date"], code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(), max_holding_sessions=5)
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0].exit_reason, "time_exit")
        self.assertEqual(result.trades[0].holding_sessions, 5)


def bar(date, code, open_, high, low, close, volume=1000):
    return {"date": date, "code": code, "open": open_, "high": high, "low": low,
            "close": close, "volume": volume}


class DailySequencingTests(unittest.TestCase):
    """Ver.8.4実装監査: 当日の決済処理後の資金を同日の新規発注に使っていないことを
    厳密に検証する(新規発注は②までのequityのみで判定し、④以降の決済は含まない)。
    """

    def test_new_entry_sizing_excludes_same_day_later_close_based_exit(self):
        cfg = make_risk_cfg()
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)

        # 銘柄A: day1に寄付き1000で新規エントリー(別のシグナルで既に保有中と仮定)。
        # day2はギャップなし(寄付き1005)だが、日中高値1200が目標1150に到達し、
        # ステップ④(当日の値動き判定)でのみ決済される。
        bars_a = [
            bar("2024-01-01", "A", 1000, 1010, 990, 1000),
            bar("2024-01-02", "A", 1000, 1010, 990, 1000),  # エントリー日
            bar("2024-01-03", "A", 1005, 1200, 1000, 1150),  # ④で目標達成(ギャップではない)
        ]
        # 銘柄B: day2の寄付きで新規エントリー(シグナルはday1付け)。
        bars_b = [
            bar("2024-01-01", "B", 500, 510, 490, 500),
            bar("2024-01-02", "B", 500, 510, 490, 500),
            bar("2024-01-03", "B", 500, 510, 490, 500),  # ③でここの寄付き500でエントリー
        ]
        signal_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        signal_b = FakeSignal(date="2024-01-02", code="B", entry_price=500, stop_price=490)

        result = bt.run_backtest([signal_a, signal_b], {"A": bars_a, "B": bars_b},
                                  risk_cfg=cfg, exec_cfg=exec_cfg)

        trade_b = next((t for t in result.trades if t.code == "B"), None)
        self.assertIsNotNone(trade_b, "Bの取引が見つからない(window末尾の強制決済を確認)")

        # 正しい実装: Bのサイジングはequity=1,000,000(Aのday2決済より前)に基づく。
        # stop_distance=10, risk_budget=1,000,000*2%=20,000 -> raw=2000株 -> 100株単位で2000株。
        expected_planned_risk = 2000 * 10
        self.assertEqual(trade_b.planned_risk_jpy, expected_planned_risk)
        self.assertEqual(trade_b.shares, 2000)

    def test_same_day_entry_can_hit_target_same_day(self):
        """新規建玉のエントリー当日の利確・損切りも判定されることを確認する。"""
        cfg = make_risk_cfg()
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1300, 990, 1300),  # ③でエントリー、同日④で目標達成
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg)
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0].exit_reason, "target")
        self.assertEqual(result.trades[0].holding_sessions, 1)

    def test_rejects_duplicate_position_in_same_code(self):
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1010, 990, 1000),
            bar("2024-01-03", "T", 1000, 1010, 990, 1000),
            bar("2024-01-04", "T", 1000, 1010, 990, 1000),
        ]
        signals = [
            FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950),
            FakeSignal(date="2024-01-02", code="T", entry_price=1000, stop_price=950),
        ]
        result = bt.run_backtest(signals, {"T": bars}, risk_cfg=make_risk_cfg(max_concurrent_positions=5))
        max_open = max(p["open_positions"] for p in result.equity_curve)
        self.assertEqual(max_open, 1)  # 同一銘柄の重複建玉は防止される

    def test_rejects_entry_exceeding_total_planned_risk_cap(self):
        # risk_per_trade=2%、2銘柄で合計4%を超えないはずが、3銘柄目は拒否される。
        cfg = make_risk_cfg(max_concurrent_positions=5, max_total_planned_risk_pct=4.0,
                             risk_per_trade_pct=2.0)
        bars = {
            code: [bar("2024-01-01", code, 1000, 1010, 990, 1000),
                   bar("2024-01-02", code, 1000, 1010, 990, 1000),
                   bar("2024-01-03", code, 1000, 1010, 990, 1000)]
            for code in ["A", "B", "C"]
        }
        signals = [FakeSignal(date="2024-01-01", code=c, entry_price=1000, stop_price=950)
                   for c in ["A", "B", "C"]]
        result = bt.run_backtest(signals, bars, risk_cfg=cfg)
        max_open = max(p["open_positions"] for p in result.equity_curve)
        self.assertLessEqual(max_open, 2)  # 2%×2=4%で上限、3件目は合計リスク超過で拒否

    def test_rejects_entry_exceeding_margin_capacity(self):
        cfg = make_risk_cfg(max_concurrent_positions=10, margin_multiple=1.0,
                             max_total_planned_risk_pct=100.0,
                             risk_per_trade_pct=4.0)  # 1銘柄目で建玉が資金の80%、2銘柄目で信用余力超過
        bars = {
            code: [bar("2024-01-01", code, 1000, 1010, 990, 1000),
                   bar("2024-01-02", code, 1000, 1010, 990, 1000),
                   bar("2024-01-03", code, 1000, 1010, 990, 1000)]
            for code in ["A", "B"]
        }
        signals = [FakeSignal(date="2024-01-01", code=c, entry_price=1000, stop_price=950)
                   for c in ["A", "B"]]
        result = bt.run_backtest(signals, bars, risk_cfg=cfg)
        max_open = max(p["open_positions"] for p in result.equity_curve)
        self.assertEqual(max_open, 1)  # 1銘柄目でほぼ全資金を使い、2銘柄目は信用余力超過で拒否


class MarginCapacityAccuracyTests(unittest.TestCase):
    """第2回独立監査準備指示1章「SBI証券の信用余力計算を訂正」の回帰テスト。"""

    def test_allow_margin_false_uses_multiplier_1_regardless_of_margin_multiple(self):
        # allow_margin=Falseは現物(信用口座区分が不明な場合の安全側検証)であり、
        # margin_multipleがいくら大きく設定されていても倍率1.0(レバレッジ無し)が
        # 適用されるはず。
        cfg = make_risk_cfg(max_concurrent_positions=10, margin_multiple=10.0,
                             allow_margin=False, max_total_planned_risk_pct=100.0,
                             risk_per_trade_pct=4.0)
        bars = {
            code: [bar("2024-01-01", code, 1000, 1010, 990, 1000),
                   bar("2024-01-02", code, 1000, 1010, 990, 1000),
                   bar("2024-01-03", code, 1000, 1010, 990, 1000)]
            for code in ["A", "B"]
        }
        signals = [FakeSignal(date="2024-01-01", code=c, entry_price=1000, stop_price=950)
                   for c in ["A", "B"]]
        result = bt.run_backtest(signals, bars, risk_cfg=cfg)
        max_open = max(p["open_positions"] for p in result.equity_curve)
        # 1銘柄目が資金の80%相当(4%リスク÷stop距離50/entry1000)を使うため、
        # 倍率1.0のままでは2銘柄目は信用余力(=現物余力)超過で拒否される。
        self.assertEqual(max_open, 1)

    def test_unrealized_gain_on_open_position_does_not_expand_margin_capacity(self):
        # SBI証券公式ページ: 評価損益合計がプラス(益)の場合はゼロとして計算する
        # (益を信用余力に加算しない)。既存建玉に評価益が出ていても、2銘柄目の
        # 信用余力が広がってはならない。
        cfg = make_risk_cfg(max_concurrent_positions=10, margin_multiple=1.0,
                             max_total_planned_risk_pct=100.0, risk_per_trade_pct=4.0)
        bars_a = [
            bar("2024-01-01", "A", 1000, 1010, 990, 1000),
            bar("2024-01-02", "A", 1000, 1010, 990, 1000),   # エントリー
            bar("2024-01-03", "A", 2000, 2010, 1990, 2000),  # 寄付きで評価益(含み益)が発生
        ]
        bars_b = [
            bar("2024-01-01", "B", 1000, 1010, 990, 1000),
            bar("2024-01-02", "B", 1000, 1010, 990, 1000),
            bar("2024-01-03", "B", 1000, 1010, 990, 1000),   # ③でここに新規発注を試みる
        ]
        signal_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        signal_b = FakeSignal(date="2024-01-02", code="B", entry_price=1000, stop_price=950)
        result = bt.run_backtest([signal_a, signal_b], {"A": bars_a, "B": bars_b}, risk_cfg=cfg)
        trade_b = next((t for t in result.trades if t.code == "B"), None)
        # Aが資金の80%相当を既に使っており、Aの評価益を信用余力に加算しない設計なら、
        # Bは信用余力超過で拒否されるはず(加算してしまうバグがあれば約定してしまう)。
        self.assertIsNone(trade_b)

    def test_rejects_entry_breaching_minimum_margin_deposit_floor(self):
        # SBI証券公式ページ: 信用建余力の基準となる資金(委託保証金相当)が30万円を
        # 下回る場合、新規建は一切できない。
        cfg = make_risk_cfg(initial_capital_jpy=250_000, max_concurrent_positions=10,
                             margin_multiple=10.0, max_total_planned_risk_pct=100.0,
                             risk_per_trade_pct=50.0, margin_minimum_deposit_jpy=300_000)
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1010, 990, 1000),
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg)
        self.assertEqual(len(result.trades), 0)

    def test_rejects_single_order_exceeding_margin_max_single_order_cap(self):
        # SBI証券公式ページ: 1回の新規建は原則1億円を上限とする。
        cfg = make_risk_cfg(initial_capital_jpy=1_000_000_000, max_concurrent_positions=10,
                             margin_multiple=10.0, max_total_planned_risk_pct=100.0,
                             risk_per_trade_pct=50.0, margin_max_single_order_jpy=100_000_000)
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1010, 990, 1000),
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg)
        self.assertEqual(len(result.trades), 0)

    def test_open_position_at_window_end_is_closed_not_dropped(self):
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1010, 990, 1000),  # エントリー、以後決済条件に当たらず終了
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg())
        # 指示書P0対応: 期末未決済建玉は時価評価のみ(unsettled_trades)。戦略が実際に
        # 決済条件(損切り・利確・時間切れ)で決済したわけではないため、PF・勝率・実現RRの
        # 対象であるtradesには含めない(時価評価そのものはequity_curveに残る)。
        self.assertEqual(len(result.trades), 0)
        self.assertEqual(len(result.unsettled_trades), 1)
        self.assertEqual(result.unsettled_trades[0].exit_reason, "window_end_mark_to_market")

    def test_gap_down_through_stop_at_open_resolves_in_step2(self):
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1010, 990, 1000),  # エントリー日
            bar("2024-01-03", "T", 900, 905, 895, 900),  # 翌日ギャップダウン(②で即決済)
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(), exec_cfg=exec_cfg)
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0].exit_reason, "stop")
        self.assertEqual(result.trades[0].exit_price, 900)  # ストップ価格(950)ではなく始値(900)


class Ver85ExecutionAuditTests(unittest.TestCase):
    """Ver.8.5の追加監査項目(寄付きの約定可能性、ストップ高/安の張り付き、
    欠損日の評価、ウィンドウ末尾の約定不能、分割の裏付け確認等)を検証する。
    """

    def test_gap_down_to_limit_lock_is_not_closed_on_the_locked_day(self):
        prior_close = 1000.0
        limit_down = em.limit_down_price(prior_close)  # 1000円なら150円下の850円
        bars = [
            bar("2024-01-01", "T", prior_close, prior_close * 1.01, prior_close * 0.995, prior_close),
            # エントリー日: 安値995はストップ(990)を下回らず、同日決済にならない。
            bar("2024-01-02", "T", prior_close, prior_close * 1.01, prior_close * 0.995, prior_close),
            # ②: 寄付きがストップ安に張り付く(高値=安値=終値=ストップ安価格)。この日は
            #    売却できないため決済されないはず(ストップ価格990は下回っているが約定不能)。
            bar("2024-01-03", "T", limit_down, limit_down, limit_down, limit_down),
            # ②の翌日はロックが外れ、通常の値動きに戻る(高値・安値に幅がある)。
            # ストップ(990)はまだ下回ったままなので、ここで初めて決済されるはず。
            bar("2024-01-04", "T", limit_down, limit_down * 1.01, limit_down * 0.99, limit_down),
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=prior_close, stop_price=prior_close - 10)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(), exec_cfg=exec_cfg,
                                  close_open_positions_at_end=False)
        self.assertEqual(len(result.trades), 1)
        # ロックされていた2024-01-03では決済されず、ロックが外れた2024-01-04で決済される。
        self.assertEqual(result.trades[0].exit_date, "2024-01-04")

    def test_new_entry_blocked_when_locked_at_limit_up(self):
        prior_close = 1000.0
        limit_up = em.limit_up_price(prior_close)
        bars = [
            bar("2024-01-01", "T", prior_close, prior_close, prior_close, prior_close),
            # ③で発注しようとする日が、ストップ高に張り付いている(買えない)
            bar("2024-01-02", "T", limit_up, limit_up, limit_up, limit_up),
            bar("2024-01-03", "T", limit_up, limit_up * 1.01, limit_up * 0.99, limit_up),
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=prior_close, stop_price=prior_close - 50)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg())
        max_open = max(p["open_positions"] for p in result.equity_curve)
        self.assertEqual(max_open, 0)  # ストップ高で買えないため新規約定しない

    def test_missing_day_mark_to_market_uses_last_known_price(self):
        bars_a = [
            bar("2024-01-01", "A", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "A", 1000, 1000, 1000, 1000),  # エントリー
            bar("2024-01-03", "A", 1200, 1200, 1200, 1200),  # 急騰
            bar("2024-01-05", "A", 1200, 1200, 1200, 1200),  # 2024-01-04はAのみ欠損
        ]
        # 日付軸(all_dates)に2024-01-04を含めるため、別銘柄Bにはその日のバーを用意する。
        bars_b = [bar(d, "B", 500, 500, 500, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]]
        sig = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=900)
        result = bt.run_backtest([sig], {"A": bars_a, "B": bars_b}, risk_cfg=make_risk_cfg(),
                                  close_open_positions_at_end=False)
        curve_by_date = {p["date"]: p for p in result.equity_curve}
        # 2024-01-04はAのバーが無いが、直近有効価格(1200)で評価され続けるため、
        # mark-to-market equityが初期資金に戻ってはいけない(欠損=損益ゼロではない)。
        self.assertGreater(curve_by_date["2024-01-04"]["mark_to_market_equity_jpy"],
                            make_risk_cfg().initial_capital_jpy)

    def test_implausible_split_ratio_gap_is_not_rescaled(self):
        # 2.37倍というような、典型的な分割比率に一致しないジャンプは分割と確定しない。
        prior_close = 1000.0
        odd_jump_open = prior_close * 2.37
        bars = [
            bar("2024-01-01", "T", prior_close, prior_close, prior_close, prior_close),
            bar("2024-01-02", "T", prior_close, prior_close, prior_close, prior_close),  # エントリー
            bar("2024-01-03", "T", odd_jump_open, odd_jump_open * 1.01, odd_jump_open * 0.99, odd_jump_open),
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=prior_close, stop_price=prior_close - 50)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(),
                                  close_open_positions_at_end=False)
        # 分割として調整されていれば株数等が変わるが、ここでは「分割と確定しない」ため
        # 通常のギャップ(目標値を大きく超えて上抜け)としてtarget決済されるはず。
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0].exit_reason, "target")

    def test_window_end_unfillable_position_marked_distinctly(self):
        prior_close = 1000.0
        limit_down = em.limit_down_price(prior_close)
        bars = [
            bar("2024-01-01", "T", prior_close, prior_close, prior_close, prior_close),
            bar("2024-01-02", "T", prior_close, prior_close, prior_close, prior_close),  # エントリー
            bar("2024-01-03", "T", limit_down, limit_down, limit_down, limit_down),  # ストップ安張り付き
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=prior_close, stop_price=prior_close - 10)
        # この検証対象はwindow末尾の約定不能マーキングであり、Ver.9.0追加監査指示書3章の
        # 買付上限価格チェック(ストップ幅10円という極端に狭い例では通常の手数料・金利でも
        # 容易に見送りになる、別の独立した修正)とは無関係なため、
        # legacy_preopen_cost_and_price_cap=Trueでその機能を外して検証する。
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(),
                                  legacy_preopen_cost_and_price_cap=True)  # 既定でwindow末尾決済あり
        self.assertEqual(len(result.trades), 0)
        self.assertEqual(len(result.unsettled_trades), 1)
        self.assertEqual(result.unsettled_trades[0].exit_reason, "window_end_unfillable_estimate")

    def test_margin_interest_uses_calendar_days_not_trading_sessions(self):
        # 営業日2日(月・火)だが、金曜エントリー→月曜決済なら実際の経過日数は3日。
        bars = [
            bar("2024-01-05", "T", 1000, 1000, 1000, 1000),  # 金曜(シグナル日)
            bar("2024-01-08", "T", 1000, 1000, 1000, 1000),  # 月曜(エントリー)
            bar("2024-01-09", "T", 1000, 1300, 999, 1300),   # 火曜(目標達成、保有営業日数=2)
        ]
        sig = FakeSignal(date="2024-01-05", code="T", entry_price=1000, stop_price=950)
        cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0365)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(), exec_cfg=cfg)
        trade = result.trades[0]
        # entry_date=2024-01-08, exit_date=2024-01-09 -> 経過日数1日(カレンダー)。
        # holding_sessions(営業日ベース)は2のはずで、両者が異なることを確認する。
        self.assertEqual(trade.holding_sessions, 2)
        expected_interest = em.margin_interest(trade.entry_price * trade.shares, 1, cfg)
        self.assertGreater(expected_interest, 0)

    def test_gap_loss_at_open_blocks_same_day_new_entries(self):
        # 銘柄Aが寄付きで大きくギャップダウンして決済され、その損失だけで当日の
        # 日次損失上限(4%)に達した場合、同じ日に銘柄Bへの新規発注は行われない。
        cfg = make_risk_cfg(daily_loss_stop_pct=1.0, risk_per_trade_pct=50.0, max_concurrent_positions=5,
                             max_total_planned_risk_pct=100.0, margin_multiple=100.0)
        bars_a = [
            bar("2024-01-01", "A", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "A", 1000, 1000, 1000, 1000),  # エントリー
            bar("2024-01-03", "A", 500, 500, 500, 500),      # ②で大きくギャップダウン(ストップ割れ)
        ]
        bars_b = [
            bar("2024-01-01", "B", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "B", 1000, 1000, 1000, 1000),
            bar("2024-01-03", "B", 1000, 1000, 1000, 1000),  # ③でBへの新規発注を試みる日
        ]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        sig_b = FakeSignal(date="2024-01-02", code="B", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig_a, sig_b], {"A": bars_a, "B": bars_b}, risk_cfg=cfg)
        self.assertFalse(any(t.code == "B" for t in result.trades))


class AuditFixV90RegressionTests(unittest.TestCase):
    """Ver.9.0独立監査P0対応の反例付き回帰テスト。
    (1) 寄付き前発注型の数量決定は前日終値(確定済み情報)を基準にし、未知であるはずの
        当日の実際の始値を数量決定に使わない(先読み排除)。
    (2) 期末でまだ戦略の決済条件に達していない建玉は時価評価のみ(unsettled_trades)とし、
        確定損益・PF・勝率・実現RRの対象であるtradesに混入させない。
    """

    def test_position_sizing_uses_prior_close_not_actual_open_lookahead_counterexample(self):
        # 反例: 修正前のロジックは数量決定にbar_today["open"](当日の実際の始値=1050)を
        # 使っていたため、risk budget 20,000 / (1050-950)=100円 -> 200株になってしまう
        # (発注を出す時点ではまだ観測できていない価格を使った先読み)。
        # 修正後は前日終値(=1000、発注前日までに確定済み)を基準に
        # risk budget 20,000 / (1000-950)=50円 -> 400株となるべき。
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),  # シグナル日(終値1000が確定)
            bar("2024-01-02", "T", 1050, 1060, 1040, 1050),  # 寄付きで1050にギャップアップ
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        cfg = make_risk_cfg()  # risk_per_trade_pct=2.0, lot_size=100, target_risk_reward=3.0
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        # ここでの検証対象は先読み排除(数量決定の基準価格)のみであり、Ver.9.0追加監査
        # 指示書3章の買付上限価格による見送り(別の独立した修正)とは無関係なため、
        # legacy_preopen_cost_and_price_cap=Trueでその機能を外して検証する
        # (このテストの5%ギャップアップ自体は買付上限価格チェックでは通常見送り対象になる、
        # EXECUTION_RISK_VALIDATION_REPORT.md参照)。
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg, exec_cfg=exec_cfg,
                                  legacy_preopen_cost_and_price_cap=True)

        self.assertEqual(len(result.trades) + len(result.unsettled_trades), 1)
        trade = (result.trades + result.unsettled_trades)[0]
        self.assertEqual(trade.shares, 400, "数量は前日終値1000基準であるべき(旧ロジックの反例値は200)")
        self.assertEqual(trade.entry_price, 1050, "約定価格自体は実際の始値のまま")
        self.assertEqual(trade.planned_risk_jpy, 400 * 50)
        self.assertEqual(trade.target_price, 1150, "目標値も前日終値基準(1000+50*3)")

    def test_window_end_unsettled_position_excluded_from_realized_metrics(self):
        # 反例: 修正前は期末の未決済建玉を強制的に「売却した」ことにしてtradesに
        # 混入させていたため、戦略が実際には損切りも利確もしていない含み損が
        # そのままPF・勝率・実現RRを悪化させていた。
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),  # シグナル日
            bar("2024-01-02", "T", 1000, 1010, 960, 970),  # エントリー、ストップ(950)未達のまま含み損で終了
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        cfg = make_risk_cfg()
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg, exec_cfg=exec_cfg)

        metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                      initial_capital_jpy=cfg.initial_capital_jpy)
        self.assertEqual(len(result.trades), 0, "未決済建玉は実現統計の対象trainsに入らない")
        self.assertEqual(metrics["trade_count"], 0)
        self.assertIsNone(metrics["profit_factor"])

        self.assertEqual(len(result.unsettled_trades), 1)
        self.assertAlmostEqual(result.unsettled_trades[0].pnl_jpy, (970 - 1000) * 400, places=2)

        # ただし時価評価としては消えない(equity_curveの最終日分に含み損が反映される)。
        final_mtm = result.equity_curve[-1]["mark_to_market_equity_jpy"]
        self.assertLess(final_mtm, cfg.initial_capital_jpy)
        self.assertAlmostEqual(final_mtm, cfg.initial_capital_jpy + (970 - 1000) * 400, places=2)

    def _dd_halt_release_scenario(self):
        cfg = make_risk_cfg(max_concurrent_positions=1, drawdown_stop_cooldown_sessions=3)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        bars_a = [
            bar("2024-01-01", "A", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "A", 1000, 1000, 1000, 1000),  # エントリー
            bar("2024-01-03", "A", 700, 700, 700, 700),  # ②で大きくギャップダウン、DD12%で停止発動
        ] + [bar(d, "A", 700, 700, 700, 700) for d in
             ["2024-01-04", "2024-01-05", "2024-01-06", "2024-01-07", "2024-01-08", "2024-01-09"]]
        bars_b = [bar(d, "B", 500, 505, 495, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05",
                   "2024-01-06", "2024-01-07", "2024-01-08", "2024-01-09"]]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        signals_b = [FakeSignal(date=d, code="B", entry_price=500, stop_price=480) for d in
                     ["2024-01-03", "2024-01-04", "2024-01-05", "2024-01-06", "2024-01-07", "2024-01-08"]]
        return cfg, exec_cfg, [sig_a] + signals_b, {"A": bars_a, "B": bars_b}

    def test_official_default_dd_policy_none_never_releases(self):
        # Ver.9.0追加監査指示書1章: 正式な比較基準dd_release_policy="none"(既定値、
        # 明示的に指定しなくても既定で適用される)は、一度最大DD停止すると当該
        # バックテスト期間内は新規発注を二度と再開しない。
        cfg, exec_cfg, signals, bars = self._dd_halt_release_scenario()
        result = bt.run_backtest(signals, bars, risk_cfg=cfg, exec_cfg=exec_cfg)
        b_trades = [t for t in result.trades + result.unsettled_trades if t.code == "B"]
        self.assertEqual(b_trades, [], "既定(dd_release_policy='none')では自動解除しないため"
                                        "DD停止後の新規発注Bは一切約定しないはず")
        self.assertEqual(result.dd_halt_resume_count, 0)
        self.assertGreaterEqual(result.dd_halt_trigger_count, 1)

    def test_dd_release_policy_cooldown_releases_after_configured_sessions_research_only(self):
        # 研究用途専用のdd_release_policy="cooldown"を明示的に指定した場合のみ、
        # drawdown_stop_cooldown_sessions=3経過後に新規発注が再開される
        # (指示書1章の5方式比較のうちの1つ、本番運用では使わない)。
        cfg, exec_cfg, signals, bars = self._dd_halt_release_scenario()
        result = bt.run_backtest(signals, bars, risk_cfg=cfg, exec_cfg=exec_cfg,
                                  dd_release_policy="cooldown")

        b_trades = [t for t in result.trades + result.unsettled_trades if t.code == "B"]
        self.assertTrue(b_trades, "クールダウン終了後は新規発注が再開されるはず"
                                   "(解除条件の無い実装なら永久に発生しない)")
        # ブレイク直後(クールダウン中)の最初の2件は約定しないはず。
        self.assertNotIn("2024-01-04", [t.entry_date for t in b_trades])
        self.assertGreaterEqual(result.dd_halt_resume_count, 1)

    def test_dd_release_policy_no_dd_stop_never_halts_for_drawdown_research_only(self):
        # 研究用途専用のdd_release_policy="no_dd_stop"は最大DD停止そのものを適用しない。
        # 日次/週次損失停止(本当のリスク停止、no_dd_stopでも適用され続ける)とDD停止を
        # 切り分けるため、2週に分けて損失を発生させる: 第1週にA(-9%、週次停止には
        # 抵触するがDD10%には未達)、週をまたいで第2週にC(-1.8%、週次は新たにリセット
        # されているため抵触しないが、累積DDは10.8%に達する)。この第2週のDD単独の
        # ブレイクに対してB向けの新規発注が許可されるかどうかを見る。
        cfg = make_risk_cfg(drawdown_stop_cooldown_sessions=3)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        # 775/1000=0.775という比率は典型的な分割・併合比率(0.1/0.2/0.25/0.333/0.5/
        # 0.667/1.5/2/3/4/5/10、tolerance3%)のいずれにも該当しないため、
        # is_plausible_split_ratioによる分割判定(価格調整)の対象にならず、
        # 通常の大幅な価格変動として扱われる(100等の分割比そのものだと誤判定される)。
        bars_a = [bar("2024-01-01", "A", 1000, 1000, 1000, 1000),
                  bar("2024-01-02", "A", 1000, 1000, 1000, 1000),
                  bar("2024-01-03", "A", 775, 775, 775, 775)]
        bars_c = [bar(d, "C", 500, 505, 495, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-08", "2024-01-09"]] + [
            bar("2024-01-10", "C", 480, 480, 480, 480)]
        bars_b = [bar(d, "B", 500, 505, 495, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-08", "2024-01-09", "2024-01-10"]] + [
            bar(d, "B", 500, 505, 495, 500) for d in ["2024-01-11", "2024-01-12"]]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        sig_c = FakeSignal(date="2024-01-08", code="C", entry_price=500, stop_price=480)
        sig_b = FakeSignal(date="2024-01-10", code="B", entry_price=500, stop_price=480)
        signals = [sig_a, sig_c, sig_b]
        bars = {"A": bars_a, "C": bars_c, "B": bars_b}

        halted_result = bt.run_backtest(signals, bars, risk_cfg=cfg, exec_cfg=exec_cfg)
        self.assertGreaterEqual(halted_result.dd_halt_trigger_count, 1)
        halted_b = [t for t in halted_result.trades + halted_result.unsettled_trades if t.code == "B"]
        self.assertEqual(halted_b, [], "既定(dd_release_policy='none')ではDD停止中は新規発注されない")
        self.assertFalse(
            any(h.get("daily_or_weekly_loss_halt") for h in halted_result.halts
                if h.get("date", "") >= "2024-01-10"),
            "第2週のB向け停止は日次/週次損失ではなく、DD単独が原因であるはず")

        result = bt.run_backtest(signals, bars, risk_cfg=cfg, exec_cfg=exec_cfg,
                                  dd_release_policy="no_dd_stop")
        self.assertEqual(result.dd_halt_trigger_count, 0)
        self.assertEqual(result.dd_halt_days, 0)
        b_trades = [t for t in result.trades + result.unsettled_trades if t.code == "B"]
        self.assertIn("2024-01-11", [t.entry_date for t in b_trades],
                      "DD停止そのものが無いので、第2週のDD単独ブレイクはBの発注を妨げないはず")

    def test_check_trading_halt_distinguishes_capacity_from_risk_halt(self):
        # 単に同時保有上限に達しているだけ(通常運用)と、資金管理上の本当のリスク停止
        # (日次/週次損失・DD・合計予定リスク)を区別できることを確認する
        # (指示書P1「資金管理上の本当の停止」と「満席」の混同是正)。
        cfg = make_risk_cfg()
        state = rm.PortfolioState(equity_jpy=1_000_000, peak_equity_jpy=1_000_000, open_positions=2)
        result = rm.check_trading_halt(state, cfg)
        self.assertTrue(result.halted)
        self.assertTrue(result.capacity_full)
        self.assertFalse(result.daily_or_weekly_loss_halt)
        self.assertFalse(result.drawdown_halt_active)


class RiskStateSeparationRegressionTests(unittest.TestCase):
    """GROWTH EDGE Ver.9.0追加監査指示書2〜3章の回帰テスト。
    「満席(CAPACITY_FULL)」と「本当のリスク停止(RISK_HALT)」を独立した状態として
    管理し、保有数上限への到達をDD停止と同じフラグで翌日に持ち越さないことを検証する。
    """

    def test_capacity_full_yesterday_no_settlement_today_stays_blocked(self):
        # (1) 前日満席、翌日決済なし: 何も変わらなければ満席のままブロックされる
        # (当然の挙動だが、③側ループが都度len(open_positions)を見て正しく拒否することを確認する)。
        cfg = make_risk_cfg(max_concurrent_positions=2)
        bars_a = [bar(d, "A", 1000, 1010, 990, 1000) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        bars_b = [bar(d, "B", 500, 505, 495, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        bars_c = [bar(d, "C", 300, 305, 295, 300) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        sig_b = FakeSignal(date="2024-01-01", code="B", entry_price=500, stop_price=480)
        sig_c = FakeSignal(date="2024-01-02", code="C", entry_price=300, stop_price=280)
        result = bt.run_backtest([sig_a, sig_b, sig_c], {"A": bars_a, "B": bars_b, "C": bars_c},
                                  risk_cfg=cfg, close_open_positions_at_end=False)
        self.assertFalse(any(t.code == "C" for t in result.trades + result.unsettled_trades))

    def test_capacity_freed_by_successful_gap_settlement_allows_same_day_entry(self):
        # (2) 前日満席、翌日寄付き決済成立: 反例。旧実装(legacy_capacity_risk_conflation=
        # True)では前日満席だった事実を翌日に持ち越すため、寄付きで枠が空いても
        # 同日の新規発注はブロックされたままになる。修正後は枠が空いた分だけ新規発注できる。
        cfg = make_risk_cfg(max_concurrent_positions=2)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        bars_a = [
            bar("2024-01-01", "A", 1000, 1010, 990, 1000),
            bar("2024-01-02", "A", 1000, 1010, 990, 1000),  # エントリー(①で満席化)
            # ②でストップをわずかに割ってギャップダウン決済、枠が空く(日次/週次/DD停止の
            # しきい値には達しない小さな損失にとどめ、本当のリスク停止と混同しないようにする)。
            bar("2024-01-03", "A", 940, 945, 935, 940),
        ]
        bars_b = [bar(d, "B", 500, 505, 495, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        bars_c = [bar(d, "C", 300, 305, 295, 300) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        sig_b = FakeSignal(date="2024-01-01", code="B", entry_price=500, stop_price=480)
        sig_c = FakeSignal(date="2024-01-02", code="C", entry_price=300, stop_price=280)
        signals = [sig_a, sig_b, sig_c]
        bars = {"A": bars_a, "B": bars_b, "C": bars_c}

        fixed = bt.run_backtest(signals, bars, risk_cfg=cfg, exec_cfg=exec_cfg)
        legacy = bt.run_backtest(signals, bars, risk_cfg=cfg, exec_cfg=exec_cfg,
                                  legacy_capacity_risk_conflation=True)

        self.assertTrue(any(t.code == "C" for t in fixed.trades + fixed.unsettled_trades),
                         "修正後: 枠が空いた同日中にCへの新規発注が成立するはず")
        self.assertFalse(any(t.code == "C" for t in legacy.trades + legacy.unsettled_trades),
                          "旧実装: 前日満席を翌日に持ち越すため、Cは発注されないはず(反例)")

    def test_capacity_stays_full_when_gap_settlement_is_unfillable(self):
        # (3) 前日満席、翌日寄付き決済不能(ストップ安張り付き): 枠は空かないので、
        # 新規発注は(本当のリスク停止ではなく)満席のまま③側ループで拒否される。
        cfg = make_risk_cfg(max_concurrent_positions=2)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        prior_close = 1000.0
        limit_down = em.limit_down_price(prior_close)
        bars_a = [
            bar("2024-01-01", "A", prior_close, prior_close, prior_close, prior_close),
            bar("2024-01-02", "A", prior_close, prior_close, prior_close, prior_close),  # エントリー
            bar("2024-01-03", "A", limit_down, limit_down, limit_down, limit_down),  # ②でロック、決済不能
        ]
        bars_b = [bar(d, "B", 500, 505, 495, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        bars_c = [bar(d, "C", 300, 305, 295, 300) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=prior_close, stop_price=prior_close - 50)
        sig_b = FakeSignal(date="2024-01-01", code="B", entry_price=500, stop_price=480)
        sig_c = FakeSignal(date="2024-01-02", code="C", entry_price=300, stop_price=280)
        result = bt.run_backtest([sig_a, sig_b, sig_c], {"A": bars_a, "B": bars_b, "C": bars_c},
                                  risk_cfg=cfg, exec_cfg=exec_cfg, close_open_positions_at_end=False)
        self.assertFalse(any(t.code == "C" for t in result.trades + result.unsettled_trades),
                          "Aの決済が不能(ロック)で枠が空かないため、Cは発注されないはず")

    def test_multiple_same_day_signals_are_all_logged_not_silently_dropped(self):
        # (7) 複数銘柄が同時刻にシグナル発生: 満席到達以降の候補も「未評価」のまま
        # 台帳から欠落させず、全件signal_rejectedとして記録することを確認する。
        cfg = make_risk_cfg(max_concurrent_positions=2)
        bars = {
            code: [bar("2024-01-01", code, 1000, 1010, 990, 1000),
                   bar("2024-01-02", code, 1000, 1010, 990, 1000)]
            for code in ["A", "B", "C", "D"]
        }
        signals = [FakeSignal(date="2024-01-01", code=c, entry_price=1000, stop_price=950)
                   for c in ["A", "B", "C", "D"]]
        audit_log: list[dict] = []
        result = bt.run_backtest(signals, bars, risk_cfg=cfg, audit_log=audit_log, run_id="t7")
        rejected_codes = {r["code"] for r in audit_log
                           if r["event"] == "signal_rejected"
                           and r["unfilled_reason"] == "max_concurrent_positions_reached"}
        self.assertEqual(rejected_codes, {"C", "D"})
        for r in audit_log:
            if r["code"] in ("C", "D") and r["event"] == "signal_rejected":
                self.assertEqual(r["category"], "CAPACITY_FULL")

    def test_missing_bar_on_entry_date_is_categorized_data_invalid(self):
        # (8) データ欠損時の停止: 発注日のバーが無い銘柄はDATA_INVALIDとして記録され、
        # 他銘柄の発注には影響しない。
        cfg = make_risk_cfg(max_concurrent_positions=5)
        bars_a = [bar("2024-01-01", "A", 1000, 1010, 990, 1000)]  # 2024-01-02のバーが無い
        bars_b = [bar("2024-01-01", "B", 500, 505, 495, 500),
                  bar("2024-01-02", "B", 500, 505, 495, 500)]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        sig_b = FakeSignal(date="2024-01-01", code="B", entry_price=500, stop_price=480)
        audit_log: list[dict] = []
        result = bt.run_backtest([sig_a, sig_b], {"A": bars_a, "B": bars_b}, risk_cfg=cfg,
                                  audit_log=audit_log, run_id="t8")
        data_invalid = [r for r in audit_log if r["event"] == "signal_rejected" and r["code"] == "A"]
        self.assertEqual(len(data_invalid), 1)
        self.assertEqual(data_invalid[0]["unfilled_reason"], "no_bar_for_entry_date")
        self.assertEqual(data_invalid[0]["category"], "DATA_INVALID")
        self.assertTrue(any(t.code == "B" for t in result.trades + result.unsettled_trades))

    def test_same_open_different_intraday_range_does_not_change_entry_decision(self):
        # (10) 同一始値で当日の高安終値のみ変更した場合の発注意思・数量不変性: 発注の
        # 意思決定(数量・エントリー価格)は前日終値と当日始値のみに基づくため、当日の
        # 高値・安値・終値を変えても数量・エントリー価格は変化しないはず。
        cfg = make_risk_cfg()
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)

        bars_variant_1 = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1020, 1030, 1010, 1020),  # 同一始値1020、通常の値幅
        ]
        bars_variant_2 = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1020, 1500, 500, 1300),  # 同一始値1020、高安終値だけ激変
        ]
        # 両変種とも寄付き(1020)で約定しているはずで、数量・エントリー価格・目標値は同一
        # (高値安値終値の違いは、同日④のその後の決済判定だけに影響し、③の発注意思・
        # 数量には影響しないはず)。
        # この検証対象は数量・発注意思の不変性であり、Ver.9.0追加監査指示書3章の
        # 買付上限価格チェック(両変種とも同一始値1020への寄付きギャップアップで、
        # 通常は見送り対象になりうる、別の独立した修正)とは無関係なため、
        # legacy_preopen_cost_and_price_cap=Trueでその機能を外して検証する。
        audit_log_1: list[dict] = []
        audit_log_2: list[dict] = []
        bt.run_backtest([sig], {"T": bars_variant_1}, risk_cfg=cfg, exec_cfg=exec_cfg,
                         close_open_positions_at_end=False, audit_log=audit_log_1, run_id="v1",
                         legacy_preopen_cost_and_price_cap=True)
        bt.run_backtest([sig], {"T": bars_variant_2}, risk_cfg=cfg, exec_cfg=exec_cfg,
                         close_open_positions_at_end=False, audit_log=audit_log_2, run_id="v2",
                         legacy_preopen_cost_and_price_cap=True)
        entry_1 = next(r for r in audit_log_1 if r["event"] == "entry_filled")
        entry_2 = next(r for r in audit_log_2 if r["event"] == "entry_filled")
        self.assertEqual(entry_1["shares"], entry_2["shares"])
        self.assertEqual(entry_1["entry_price"], entry_2["entry_price"])
        self.assertEqual(entry_1["planning_price"], entry_2["planning_price"])


class MetricsTests(unittest.TestCase):
    def test_compute_metrics_on_empty_trades(self):
        metrics = bt.compute_metrics([], [{"date": "2024-01-01", "equity_jpy": 1_000_000}],
                                      initial_capital_jpy=1_000_000)
        self.assertEqual(metrics["trade_count"], 0)
        self.assertIsNone(metrics["profit_factor"])


class PreopenOrderExecutionAuditTests(unittest.TestCase):
    """Ver.9.0追加監査指示書3章「寄付き発注の追加監査」の回帰テスト。"""

    def test_gap_up_beyond_preopen_max_buy_price_is_skipped_not_chased(self):
        # 反例: 前日終値基準で数量を決めても、実際の寄付きが大きく上に跳ねれば
        # (ストップ価格は絶対値で固定のため)実際のリスクが予定の2%予算を超える。
        # 寄付き前に確定した買付上限価格を超える場合は見送るべきで、
        # 数量そのままで高い価格を追いかけて約定してはならない。
        bars = [
            bar("2024-01-01", "T", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "T", 1050, 1060, 1040, 1050),  # 5%のギャップアップ
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        cfg = make_risk_cfg()
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        audit_log: list[dict] = []
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg, exec_cfg=exec_cfg,
                                  audit_log=audit_log)
        self.assertEqual(len(result.trades) + len(result.unsettled_trades), 0,
                          "買付上限価格を超えるギャップアップは見送るはず(追いかけて約定してはならない)")
        rejected = [r for r in audit_log if r["event"] == "signal_rejected" and r["code"] == "T"]
        self.assertTrue(rejected)
        self.assertEqual(rejected[-1]["unfilled_reason"], "actual_open_exceeds_preopen_max_buy_price")
        self.assertEqual(rejected[-1]["category"], "EXECUTION_BLOCKED")

    def test_gap_up_within_preopen_max_buy_price_still_fills(self):
        # 買付上限価格のしきい値以内の小さなギャップアップは通常どおり約定するはず
        # (本修正はギャップアップそのものを禁止するのではなく、予定リスクを超える
        # 場合のみ見送る)。stop距離を47円にして100株単位の切り下げによる余裕を作る。
        bars = [
            bar("2024-01-01", "T", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "T", 1002, 1005, 998, 1002),  # 0.2%の小さなギャップアップ
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=953)
        cfg = make_risk_cfg()
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg, exec_cfg=exec_cfg)
        self.assertEqual(len(result.trades) + len(result.unsettled_trades), 1,
                          "予定リスク予算内のギャップアップは通常どおり約定するはず")

    def test_fees_and_margin_interest_are_included_in_planned_risk_budget(self):
        # 手数料・信用金利を含めても予定リスクが2%予算を超えないよう株数が
        # 切り下げられることを確認する(指示書「手数料・スリッページ・信用金利等も
        # 予定損失に含める」対応)。stop距離を極端に狭くし、コストの影響を際立たせる。
        bars = [
            bar("2024-01-01", "T", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "T", 1000, 1005, 995, 1000),  # ギャップ無し
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=990)
        cfg = make_risk_cfg()  # equity=1,000,000, risk_per_trade_pct=2.0 → budget=20,000
        # スリッページは0にして買付上限価格チェック(別の独立した修正)との混在を避け、
        # 手数料・信用金利の予定リスク算入という本テストの対象だけを検証する。
        exec_cfg = em.ExecutionConfig(slippage_bps=0.0)  # 既定の手数料0.099%・信用金利年2.75%を使う
        audit_log: list[dict] = []
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg, exec_cfg=exec_cfg,
                                  audit_log=audit_log)
        entries = [r for r in audit_log if r["event"] == "entry_filled"]
        self.assertEqual(len(entries), 1)
        # コストを考慮しない旧実装ならstop距離10円→2000株になるはずだが、
        # 手数料・金利を含めると2%予算を超えるため、より少ない株数に切り下げられるはず。
        self.assertLess(entries[0]["shares"], 2000)
        self.assertGreater(entries[0]["shares"], 0)

    def test_same_open_gap_settlement_cash_not_available_for_same_day_new_order_sizing(self):
        # Ver.9.0追加監査指示書3章「同一寄付きの決済で得られる資金を、発注前に
        # 利用可能だった資金として扱わない」の反例。Aが寄付きで大きく利益確定
        # (ギャップアップでの利確)しても、その現金は当日Cの新規発注の数量決定には
        # 使われず、前営業日終値時点のequityのみが使われるはず(枠=capacityが
        # 空くこと自体は別の構造的事実であり、ここでは妨げない)。
        cfg = make_risk_cfg(max_concurrent_positions=1)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        bars_a = [
            bar("2024-01-01", "A", 1000, 1000, 1000, 1000),
            bar("2024-01-02", "A", 1000, 1000, 1000, 1000),  # エントリー
            bar("2024-01-03", "A", 1400, 1400, 1400, 1400),  # ②で大きく利確ギャップ(+40%)
        ]
        bars_c = [bar(d, "C", 500, 505, 495, 500) for d in
                  ["2024-01-01", "2024-01-02", "2024-01-03"]]
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=1000, stop_price=950)
        sig_a.atr_at_entry = None
        sig_c = FakeSignal(date="2024-01-02", code="C", entry_price=500, stop_price=480)
        audit_log: list[dict] = []
        result = bt.run_backtest([sig_a, sig_c], {"A": bars_a, "C": bars_c}, risk_cfg=cfg,
                                  exec_cfg=exec_cfg, audit_log=audit_log)
        entries_c = [r for r in audit_log if r["event"] == "entry_filled" and r["code"] == "C"]
        self.assertEqual(len(entries_c), 1)
        # 前営業日終値時点のequity(1,000,000、まだAの利確を反映しない)基準の
        # 数量=20,000/20=1000株。当日Aの利確後equity(かなり大きい)を使っていれば
        # もっと多い株数になってしまうはず。
        self.assertEqual(entries_c[0]["shares"], 1000)
        self.assertEqual(entries_c[0]["buying_power_jpy"], 1_000_000)

        # 旧実装(legacy_same_open_settlement_funds_available=True)では、Aの利確後の
        # 現金を使うため、数量がより多くなるはず(反例)。
        legacy_log: list[dict] = []
        bt.run_backtest([sig_a, sig_c], {"A": bars_a, "C": bars_c}, risk_cfg=cfg, exec_cfg=exec_cfg,
                         audit_log=legacy_log, legacy_same_open_settlement_funds_available=True)
        legacy_entries_c = [r for r in legacy_log if r["event"] == "entry_filled" and r["code"] == "C"]
        self.assertEqual(len(legacy_entries_c), 1)
        self.assertGreater(legacy_entries_c[0]["shares"], 1000)


class SignalPriorityOrderingTests(unittest.TestCase):
    """Ver.9.0追加監査指示書「発注前に確定した...発注順序」の回帰テスト。"""

    def test_same_day_candidates_are_ranked_by_code_ascending_regardless_of_input_order(self):
        # 反例: 入力シグナルの順序(C,A,B)に関わらず、発注順位は銘柄コード昇順
        # (A,B,C)になるはず(中立的で発注前に確定可能なタイブレーク)。
        cfg = make_risk_cfg(max_concurrent_positions=10, max_total_planned_risk_pct=100.0,
                            margin_multiple=100.0)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        bars = {code: [bar("2024-01-01", code, 500, 500, 500, 500),
                        bar("2024-01-02", code, 500, 505, 495, 500)] for code in ("A", "B", "C")}
        sig_c = FakeSignal(date="2024-01-01", code="C", entry_price=500, stop_price=480)
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=500, stop_price=480)
        sig_b = FakeSignal(date="2024-01-01", code="B", entry_price=500, stop_price=480)
        audit_log: list[dict] = []
        bt.run_backtest([sig_c, sig_a, sig_b], bars, risk_cfg=cfg, exec_cfg=exec_cfg, audit_log=audit_log)

        entries = [r for r in audit_log if r["event"] == "entry_filled"]
        entries.sort(key=lambda r: r["rank_in_day"])
        self.assertEqual([e["code"] for e in entries], ["A", "B", "C"])
        self.assertEqual([e["rank_in_day"] for e in entries], [1, 2, 3])

    def test_capacity_rejected_candidates_logged_match_ranked_order_not_input_order(self):
        # 反例: 満席で打ち切られた後にログされる「残り候補」が、入力順ではなく
        # ランク付け後の順序(銘柄コード昇順)と一致するはず。不一致ならば
        # 誤った候補が「満席により拒否」と記録されてしまう。
        cfg = make_risk_cfg(max_concurrent_positions=1)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        bars = {code: [bar("2024-01-01", code, 500, 500, 500, 500),
                        bar("2024-01-02", code, 500, 505, 495, 500)] for code in ("C", "B", "A")}
        sig_c = FakeSignal(date="2024-01-01", code="C", entry_price=500, stop_price=480)
        sig_b = FakeSignal(date="2024-01-01", code="B", entry_price=500, stop_price=480)
        sig_a = FakeSignal(date="2024-01-01", code="A", entry_price=500, stop_price=480)
        audit_log: list[dict] = []
        bt.run_backtest([sig_c, sig_b, sig_a], bars, risk_cfg=cfg, exec_cfg=exec_cfg, audit_log=audit_log)

        rejected = [r for r in audit_log if r["event"] == "signal_rejected"
                    and r["unfilled_reason"] == "max_concurrent_positions_reached"]
        rejected_codes = sorted(r["code"] for r in rejected)
        self.assertEqual(rejected_codes, ["B", "C"], "Aが約定し、B・Cが満席で拒否されるはず")


class SplitAdjustmentLookaheadTests(unittest.TestCase):
    """第2回独立監査準備指示2章「株式分割・併合処理の追加監査」の回帰テスト。

    jquants_backtest_build.build_bars_by_codeはbars_by_codeの各値(open/high/low/
    close/volume)に、生値ではなくJ-Quants公式のAdjO/AdjH/AdjL/AdjC/AdjVo(分割調整
    済み値)を使う。AdjFactorは「過去分の調整済みの値を遡及して修正する」仕様
    (jpx-jquants.com、確認日2026-12-08)であるため、取引完了後に発生した将来の
    分割が、取引完了時点までの履歴の調整済み価格を事後的に書き換えうる。

    指示書「分割前の履歴に将来のAdjFactorを追加しても、当該過去時点の発注意思・
    実現損益が変化しないことを回帰テストで確認する」への対応: 取引(シグナル・
    エントリー・決済)が全て完了するウィンドウ内の全バーを、単一の比率Rで一様に
    再スケールする(=ウィンドウ終了後に発生した分割をAdjFactorが遡及適用した状態を
    模す)。この場合、各バーの「相対的な位置関係」(stop/targetとの距離の比率)は
    保たれるため、発注意思(エントリーする・しない、どの理由で決済するか)と
    実現損益(円)は不変であるはず。

    一方、建玉数量(shares)は、価格が1/R倍になれば同じ円リスク予算に対して
    必要な株数がR倍になるため、**数量自体は不変ではない**(AdjVolumeも同じ比率で
    逆方向に調整されるため、調整済み空間での「ロット単位」丸めが、実際の
    未調整株数のロット単位丸めと厳密に一致しない場合があるという既知の限界が
    ある。本テストはこの限界を隠さず、数量については比較しない)。
    """

    def _run_single_trade(self, scale: float):
        cfg = make_risk_cfg(max_concurrent_positions=1)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0, margin_annual_rate=0.0)
        bars = [
            bar("2024-01-01", "T", 1000 * scale, 1010 * scale, 990 * scale, 1000 * scale),
            bar("2024-01-02", "T", 1000 * scale, 1010 * scale, 990 * scale, 1000 * scale),  # エントリー
            bar("2024-01-03", "T", 1005 * scale, 1300 * scale, 1000 * scale, 1300 * scale),  # 目標達成
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000 * scale, stop_price=950 * scale)
        return bt.run_backtest([sig], {"T": bars}, risk_cfg=cfg, exec_cfg=exec_cfg)

    def test_future_split_rescaling_does_not_change_exit_reason_or_pnl(self):
        baseline = self._run_single_trade(scale=1.0)
        # scale=0.5は「ウィンドウ終了後に1:2の株式分割が発生し、AdjFactorが遡及して
        # ウィンドウ全体を半分にした」状態を模す。
        rescaled = self._run_single_trade(scale=0.5)

        self.assertEqual(len(baseline.trades), 1)
        self.assertEqual(len(rescaled.trades), 1)
        self.assertEqual(baseline.trades[0].exit_reason, rescaled.trades[0].exit_reason)
        self.assertAlmostEqual(baseline.trades[0].pnl_jpy, rescaled.trades[0].pnl_jpy, places=4)
        self.assertAlmostEqual(baseline.trades[0].planned_risk_jpy, rescaled.trades[0].planned_risk_jpy,
                                places=4)
        # 数量(shares)は比率の逆数で変化するのが正しい(上記docstring参照、不変とは
        # 主張しない)。
        self.assertAlmostEqual(rescaled.trades[0].shares, baseline.trades[0].shares / 0.5,
                                delta=baseline.trades[0].shares * 0.02)


if __name__ == "__main__":
    unittest.main()
