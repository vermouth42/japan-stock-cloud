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
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0)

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

    def test_open_position_at_window_end_is_closed_not_dropped(self):
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1010, 990, 1000),  # エントリー、以後決済条件に当たらず終了
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg())
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0].exit_reason, "window_end_mark_to_market")

    def test_gap_down_through_stop_at_open_resolves_in_step2(self):
        bars = [
            bar("2024-01-01", "T", 1000, 1010, 990, 1000),
            bar("2024-01-02", "T", 1000, 1010, 990, 1000),  # エントリー日
            bar("2024-01-03", "T", 900, 905, 895, 900),  # 翌日ギャップダウン(②で即決済)
        ]
        sig = FakeSignal(date="2024-01-01", code="T", entry_price=1000, stop_price=950)
        exec_cfg = em.ExecutionConfig(commission_rate=0.0, slippage_bps=0.0)
        result = bt.run_backtest([sig], {"T": bars}, risk_cfg=make_risk_cfg(), exec_cfg=exec_cfg)
        self.assertEqual(len(result.trades), 1)
        self.assertEqual(result.trades[0].exit_reason, "stop")
        self.assertEqual(result.trades[0].exit_price, 900)  # ストップ価格(950)ではなく始値(900)


class MetricsTests(unittest.TestCase):
    def test_compute_metrics_on_empty_trades(self):
        metrics = bt.compute_metrics([], [{"date": "2024-01-01", "equity_jpy": 1_000_000}],
                                      initial_capital_jpy=1_000_000)
        self.assertEqual(metrics["trade_count"], 0)
        self.assertIsNone(metrics["profit_factor"])


if __name__ == "__main__":
    unittest.main()
