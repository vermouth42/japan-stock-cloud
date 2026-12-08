# INVARIANT_TEST_REPORT.md — engine_v91不変条件試験(第2回独立監査対応指示5章)

対象: `growth_edge/tests/test_engine_v91.py`(9件、全件合格)。指示書5章
「テスト件数ではなく、監査上の不変条件を満たすことを完成基準とする」に対応し、
件数そのものではなく以下6つの不変条件を直接の検証対象とする。各不変条件は
第2回独立監査の実行時反例と1対1で対応する。

## 1. 発注時刻以降の情報を変更しても事前注文が変化しない

- **テスト**: `PreOpenLookaheadInvariantTests`(2件)・
  `RandomizedLookaheadPropertyTests`(1件、乱数20回)。
- **反例の再現**: 銘柄Aの当日始値を100円→120円(さらに乱数20パターン、91〜129円の
  範囲)に変えても、銘柄Bの発注株数・予定リスクが完全に一致することを確認した。
- **根拠**: `order_planner.compute_preopen_equity_snapshot`が、既存建玉の評価に
  `prior_date`(前営業日)のバーのみを参照する実装になっており、当日日付のバーを
  一切読まない(関数のコード自体が当日キーへのアクセスを持たない、構造的な保証)。
- **結果**: 合格。

## 2. 将来の株式分割によって過去の実株取引が変化しない

- **テスト**: `SplitInvariantTests`(1件)。
- **反例の再現**: 取引が決済済みになった後の日付に、公式AdjFactor=0.5(2分割)を
  置いても、決済済み取引の株数・確定損益・決済理由が完全に一致することを確認した。
- **根拠**: `execution_sim.apply_official_split_adjustment`は`open_positions`
  (現在保有中の建玉)のみに適用され、決済済み取引はこのループの対象外になる。
  約定・会計が生値系列のみに依存するため、調整済み系列(Adj*列)の遡及改訂は
  約定結果に一切伝播しない(data_provider.py・signal_engine.pyのdocstring参照)。
- **結果**: 合格。

## 3. 通常想定の費用込み予定損失が予約上限以内

- **テスト**: `CostInclusivePlannedRiskInvariantTests`(1件)。
- **反例の再現**: 100万円の口座で2銘柄、両方とも設定ストップと同じ価格で寄り付く
  ケースを再現し、各取引の実際の確定損失が台帳の`planned_risk_jpy`を超えないこと、
  合計確定損失が合計予定リスク予算(4%)を超えないことを確認した。
- **根拠**: `order_planner.plan_order`が、実際の約定(`execution_sim`)と同一の
  売りスリッページモデルを適用した想定ストップ約定価格と、最大保有期間分の
  金利見積もりを使って`planned_risk_jpy`を算出する。
- **結果**: 合格。

## 4. 現金・建玉・実現損益・未実現損益・費用の会計恒等式が成立

- **テスト**: `AccountingIdentityInvariantTests`(1件)。
- **検証内容**: 複数日・建玉保有ありの実行で、`portfolio_accounting.
  mark_to_market_equity`が返す時価評価equityが、確定済みequity+未実現損益
  (手数料込み)の合計と一致することを確認した。
- **結果**: 合格。(本検証関数`verify_accounting_identity`はtests/test_engine_v91.py
  に加え、将来の統合試験でも再利用できる。)

## 5. 取引ゼロでも正しい時価収益率を算定

- **テスト**: `ZeroTradesMarkToMarketReturnInvariantTests`(1件)。
- **反例の再現**: 確定取引0件、最終時価1,003,421.71円のケースで、
  `portfolio_accounting.compute_metrics_v91`が`total_return_pct`=+0.342171%
  (0.0%ではない)を返すことを確認した。
- **結果**: 合格。

## 6. 同一入力・同一設定・同一コードなら結果が一致する

- **テスト**: `DeterminismInvariantTests`(1件)。
- **検証内容**: 同一シグナル・同一生値バーで`run_backtest_v91`を2回実行し、
  取引の株数・確定損益・決済理由・equity_curve全体が完全に一致することを確認した。
- **結果**: 合格。

## 7. その他(境界値・複数銘柄同時発注)

- `MultiCodeSimultaneousOrderTests`: 同日3銘柄のシグナルに対し、
  `max_concurrent_positions=2`の枠を超えないこと(3番目の候補が正しく棄却される
  こと)を確認した。合格。

## 8. 総括

9件全てが合格した(既存216件+新規9件=225件、`tests/test_forward_observation_ledger.py`
2件を含めた合計227件も全件合格)。第2回独立監査が提示した4件の実行時反例は、
いずれも人工データによる直接の回帰試験としてtests/test_engine_v91.pyに固定した。
