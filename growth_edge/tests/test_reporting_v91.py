"""engine_v91.reporting(Ver.9.1.1第3回独立監査前・必須検収指示7章、
第3回独立監査後の最小修正指示書4章対応)の試験。

第3回独立監査P0-07「現行MCの時系列破壊」の指摘を受け、正式な
run_daily_block_bootstrap_grid()は16条件の枠を維持したまま常にnull+
invalid_chronology_and_price_path_modelを返す(DailyBlockBootstrapGridTests、
Ver.9.1.2で変更。旧oracleは「営業日ブロックを復元抽出してengine_v91.engine.
run_backtest_v91を丸ごと再実行し、十分なデータがあれば16セル全て非null」
だったが、ブロック境界の人工的な日付遷移が偽の価格ギャップ・企業行動の二重適用・
暦日逆行を生むと監査が実証したため、この旧oracle自体を正式仮説として採用しない
よう変更した。旧実装はInvalidReferenceOnlyBootstrapTestsで
_run_daily_block_bootstrap_grid_invalid_reference_only()として証跡保全のみ
引き続き検証する)。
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

    def test_always_returns_16_null_cells_with_invalid_chronology_reason_regardless_of_data(self):
        """第3回独立監査P0-07対応(Ver.9.1.2、変更理由は本ファイル冒頭docstring)。
        旧oracle(データが十分なら16セル非null)を置き換え、データの十分性に
        かかわらず常に16セル全てnull+invalid_chronology_and_price_path_modelと
        する新oracleへ変更した。
        """
        dates, signals, raw_bars = self._toy_dataset()
        for test_dates in (dates[:5], dates):
            out = rp.run_daily_block_bootstrap_grid(
                test_dates, signals, raw_bars, risk_cfg=make_risk_cfg(), exec_cfg=em.ExecutionConfig(),
                max_holding_sessions=5, reward_multiple=None,
                initial_capital_jpy=1_000_000, target_capital_jpy=10_000_000,
                block_size_days=21, n_resamples=5)
            self.assertEqual(len(out), 16)
            for cell in out.values():
                self.assertIsNone(cell["result"])
                self.assertEqual(cell["null_reason"], "invalid_chronology_and_price_path_model")


class InvalidReferenceOnlyBootstrapTests(unittest.TestCase):
    """Ver.9.1.1の旧実装(_run_daily_block_bootstrap_grid_invalid_reference_only)。
    証跡保全専用であり、ここでの合格は正式なMC承認を意味しない(P0-07、本ファイル
    冒頭docstring参照)。旧DailyBlockBootstrapGridTestsの2試験をそのまま移設した。
    """
    def _toy_dataset(self):
        return DailyBlockBootstrapGridTests._toy_dataset(self)

    def test_returns_null_reason_when_too_few_trading_days_for_block_size(self):
        dates, signals, raw_bars = self._toy_dataset()
        short_dates = dates[:5]
        out = rp._run_daily_block_bootstrap_grid_invalid_reference_only(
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
        out = rp._run_daily_block_bootstrap_grid_invalid_reference_only(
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


if __name__ == "__main__":
    unittest.main()
