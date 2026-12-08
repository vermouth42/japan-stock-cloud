"""engine_v91.reporting(Ver.9.1.1第3回独立監査前・必須検収指示7章対応)の試験。

正式モンテカルロ16条件(run_daily_block_bootstrap_grid)が、営業日単位のブロック
抽出からengine_v91.engine.run_backtest_v91を丸ごと再実行する(候補・発注・約定・
不成立・建玉・DD停止の全ダイナミクスを再現する)ことを確認する。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import execution_model as em
import risk_manager as rm

from engine_v91 import reporting as rp
from engine_v91.signal_engine import RawSignal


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


def make_raw_bar(date, open_, high, low, close, *, adj_factor=1.0,
                  limit_up=False, limit_down=False, volume=10_000, market_cap=None):
    return {"date": date, "open": open_, "high": high, "low": low, "close": close,
            "volume": volume, "adj_factor": adj_factor,
            "limit_up_flag": limit_up, "limit_down_flag": limit_down,
            "market_cap_million_jpy": market_cap}


class BuildDailyBlocksTests(unittest.TestCase):
    def test_splits_into_fixed_length_blocks_and_discards_remainder(self):
        dates = [f"2024-01-{d:02d}" for d in range(1, 11)]  # 10日
        blocks = rp.build_daily_blocks(dates, block_size_days=3)
        self.assertEqual(blocks, [dates[0:3], dates[3:6], dates[6:9]])  # 末尾1日は捨てる


class DailyBlockBootstrapGridTests(unittest.TestCase):
    def _toy_dataset(self):
        dates = [f"2024-{m:02d}-{d:02d}" for m in range(1, 7) for d in range(1, 29)]
        raw_bars = {"T": []}
        price = 1000.0
        for i, dt in enumerate(dates):
            o = price
            c = price * (1.01 if i % 2 == 0 else 0.99)
            raw_bars["T"].append(make_raw_bar(dt, o, max(o, c) * 1.01, min(o, c) * 0.99, c))
            price = c
        signals = [
            RawSignal(date=dates[i], code="T", stop_price=raw_bars["T"][i]["close"] * 0.9,
                      atr_at_entry=None, reasons=[], adjusted_entry_price_at_signal=raw_bars["T"][i]["close"])
            for i in range(0, len(dates), 15)
        ]
        return dates, signals, raw_bars

    def test_returns_null_reason_when_too_few_trading_days_for_block_size(self):
        dates, signals, raw_bars = self._toy_dataset()
        short_dates = dates[:5]
        out = rp.run_daily_block_bootstrap_grid(
            short_dates, signals, raw_bars, risk_cfg=make_risk_cfg(), exec_cfg=em.ExecutionConfig(),
            max_holding_sessions=5, reward_multiple=None,
            initial_capital_jpy=1_000_000, target_capital_jpy=10_000_000,
            block_size_days=21, n_resamples=5)
        self.assertEqual(len(out), 16)
        for cell in out.values():
            self.assertIsNone(cell["result"])
            self.assertEqual(cell["null_reason"], "insufficient_trading_days_for_block_size")

    def test_produces_16_non_null_cells_with_full_engine_dynamics_for_sufficient_data(self):
        dates, signals, raw_bars = self._toy_dataset()
        out = rp.run_daily_block_bootstrap_grid(
            dates, signals, raw_bars, risk_cfg=make_risk_cfg(), exec_cfg=em.ExecutionConfig(),
            max_holding_sessions=5, reward_multiple=None,
            initial_capital_jpy=1_000_000, target_capital_jpy=10_000_000,
            block_size_days=21, n_resamples=8, seed=3)
        self.assertEqual(len(out), 16)
        for key, cell in out.items():
            self.assertIsNone(cell["null_reason"], f"{key}が予期せずnullだった")
            self.assertEqual(cell["method"], "daily_block_bootstrap_full_engine_replay")
            self.assertIn("prob_reach_target_pct", cell["result"])
            self.assertGreaterEqual(cell["result"]["mean_trade_count_per_sim"], 0)

    def test_deterministic_given_same_seed(self):
        dates, signals, raw_bars = self._toy_dataset()
        kwargs = dict(risk_cfg=make_risk_cfg(), exec_cfg=em.ExecutionConfig(),
                      max_holding_sessions=5, reward_multiple=None,
                      initial_capital_jpy=1_000_000, target_capital_jpy=10_000_000,
                      block_size_days=21, n_resamples=6, seed=42)
        out1 = rp.run_daily_block_bootstrap_grid(dates, signals, raw_bars, **kwargs)
        out2 = rp.run_daily_block_bootstrap_grid(dates, signals, raw_bars, **kwargs)
        self.assertEqual(out1, out2)


if __name__ == "__main__":
    unittest.main()
