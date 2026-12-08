# ACCOUNTING_RECONCILIATION_REPORT.md — 会計恒等式の検証(Ver.9.1エンジン再設計)

対象: 現金・建玉・実現損益・未実現損益・費用の会計恒等式(GROWTH EDGE Ver.9.1
エンジン再設計・第2回独立監査対応指示5章)。

## 1. 恒等式の定義

```
mark_to_market_equity = realized_equity(確定済みequity、全決済のpnl・費用を反映済み)
                       + Σ(保有中建玉の未実現損益 - エントリー時手数料)
```

`portfolio_accounting.mark_to_market_equity()`は、この右辺をそのまま計算して返す
関数であり、`verify_accounting_identity()`はこの計算をもう一度独立に行って
一致することを確認する回帰防止用の検査である(INVARIANT_TEST_REPORT.md
不変条件4、`AccountingIdentityInvariantTests`で合格)。

## 2. 実データ(engine_v91、8変種再計算)での検証

期末に未決済建玉が残らなかった7変種(unsettled_trade_count=0、B8は取引0件)
について、「初期資金+全確定取引の損益合計」と「`compute_metrics_v91`が返す
`final_mark_to_market_equity_jpy`」を独立に計算し、一致を確認した。

| 変種 | 初期資金+全確定損益(円) | final_mark_to_market_equity_jpy | 差分 |
|---|---|---|---|
| B1 | 896,799.359123 | 896,799.359123 | 約-1.16e-10(浮動小数点誤差のみ) |
| B2 | 890,405.025411 | 890,405.025411 | 0.0 |
| B3 | 900,644.580769 | 900,644.580769 | 0.0 |
| B4 | 997,003.232932 | 997,003.232932 | 0.0 |
| B4c | 1,025,414.220679 | 1,025,414.220679 | 約-1.16e-10 |
| B6 | 890,657.051257 | 890,657.051257 | 約+1.16e-10 |
| B7 | 890,657.051257 | 890,657.051257 | 約+1.16e-10 |

**全変種で差分は倍精度浮動小数点演算の丸め誤差の範囲内(1.16×10⁻¹⁰円)であり、
会計上の不整合は検出されなかった。**

## 3. 第2回独立監査の反例4(期末未決済・確定取引0件でのリターン誤算定)との関係

本データセットでは全変種で期末未決済建玉数が0件のため、反例4の発生条件自体に
該当しない(BACKTEST_V91_REPORT.md 4節)。反例4そのものの修正確認は、
人工データによる直接の回帰試験(`ZeroTradesMarkToMarketReturnInvariantTests`、
INVARIANT_TEST_REPORT.md)で行った。
