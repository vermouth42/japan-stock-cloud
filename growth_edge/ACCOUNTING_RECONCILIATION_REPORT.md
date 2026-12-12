# ACCOUNTING_RECONCILIATION_REPORT.md — 会計恒等式の検証(Ver.9.1.1、第3回監査前)

**Ver.9.1.2追記(2026-12-12)**: 第3回独立監査は、本報告書の`verify_accounting_
identity`が「同じ関数が返すMTMと未実現額を再加算して比較するだけであり、架空
価格で利益を作っても、隔離建玉を全計算から落としても一致する」回帰防止検査に
過ぎず、独立した仕訳表(現金・資産・負債・費用を別々に計算するoracle)による
会計検収ではないと指摘した。この指摘への**完全な対応(独立した仕訳表oracleの
新設)は本ラウンドでは未実施**であり、正直に未解決として記録する。本ラウンドで
実施したのは、隔離建玉を計算から落とす不具合(P0-04)の個別修正であり
(`tests/test_engine_v912.py::IsolatedPositionPreservesEconomicStateInvariantTests`
で、隔離建玉のNAV・保有枠が消えないことを確認)、これによって本報告書が
批判対象とした経済的誤り(隔離建玉の消失)自体は解消されたが、「verify_
accounting_identity自体が独立oracleではない」という構造的な指摘は未解消の
まま引き継ぐ(NEXT_ACTIONS.md参照)。

対象: 現金・建玉・実現損益・未実現損益・費用の会計恒等式(指示書4章)。

## 1. 恒等式の定義

```
mark_to_market_equity = realized_equity(確定済みequity、全決済のpnl・費用を反映済み)
                       + Σ(保有中建玉の未実現損益 - エントリー時手数料)
```

`portfolio_accounting.mark_to_market_equity()`は、この右辺をそのまま計算して返す
関数であり、`verify_accounting_identity()`はこの計算をもう一度独立に行って
一致することを確認する回帰防止用の検査である(INVARIANT_TEST_REPORT.md
不変条件4、`AccountingIdentityInvariantTests`で合格)。

## 2. 実データ(engine_v91、Ver.9.1.1、8変種再計算)での検証

全8変種で期末未決済建玉数が0件(unsettled_trade_count=0、B8は取引0件)の
ため、「初期資金(100万円)+全確定取引の損益合計」と「`compute_metrics_v91`が
返す`final_mark_to_market_equity_jpy`」を独立に計算し、一致を確認した。

| 変種 | 初期資金+全確定損益(円) | final_mark_to_market_equity_jpy | 差分 |
|---|---|---|---|
| B1 | 935,566.637642 | 935,566.637642 | 約-1.16e-10(浮動小数点誤差のみ) |
| B2 | 900,121.682851 | 900,121.682851 | 約-2.33e-10 |
| B3 | 907,840.628637 | 907,840.628637 | 0.0 |
| B4 | 1,033,934.719722 | 1,033,934.719722 | 0.0 |
| B4c | 1,064,725.716793 | 1,064,725.716793 | 約-4.66e-10 |
| B6 | 892,631.602422 | 892,631.602422 | 約-2.33e-10 |
| B7 | 895,887.203459 | 895,887.203459 | 約-2.33e-10 |
| B8 | 1,000,000.000000 | 1,000,000.000000 | 0.0 |

**全変種で差分は倍精度浮動小数点演算の丸め誤差の範囲内(最大4.66×10⁻¹⁰円)
であり、会計上の不整合は検出されなかった。**

## 3. 日次ブロックブートストラップ(指示書7章)での恒等式維持の確認

`reporting.run_daily_block_bootstrap_grid`は`run_backtest_v91`をブロック単位で
再構成した日付列に対して丸ごと再実行するため、各リサンプリングの戻り値
(`EngineResult.equity_curve`)自体が、通常の単一実行と全く同じ会計処理経路
(`portfolio_accounting.mark_to_market_equity`)を通る。したがって、正式モンテカルロ
16条件のいずれのセルでも、個別の恒等式検査を別途行う必要はない(計算経路が
同一であるため、2節の確認がそのまま適用される)。

## 4. 第2回独立監査の反例⑥(期末未決済・確定取引0件でのリターン誤算定)との関係

本データセットでは全変種で期末未決済建玉数が0件のため、反例⑥の発生条件自体に
該当しない(BACKTEST_V91_REPORT.md 4節)。反例⑥そのものの修正確認は、人工
データによる直接の回帰試験(`ZeroTradesMarkToMarketReturnInvariantTests`・
`IntegratedZeroTradesInvariantTests`、INVARIANT_TEST_REPORT.md)で行った。
