# AUDIT_FIX_REPORT.md — Ver.9.0独立監査対応・P0/P1修正報告(2026-12-07)

## これは何か
「Claude Code用実装指示書 GROWTH EDGE Ver.8.8再監査」(監査基準コミット
f4d927e22850b156cb7bd32f4a902c6d086883db)の1〜2章(厳格な再現・監査台帳)と、
P0(致命的不具合)の一部を実施した結果の報告。専用の検証ブランチ`audit-fix-v9`
(隔離作業ツリー`../growth-edge-v8-audit-fix/`)で作業した。`growth-edge-v8`・
`main`・Ver.7.5・監査基準コミットf4d927eには一切変更を加えていない。

**本ラウンドはP0(先読み排除・期末未決済建玉の除外)の全項目と、P1のうち
「最大DD停止と満席の混同是正」「最大DD停止の解除条件の再設計(自動解除なしを
正式基準に変更)」「寄付き発注の追加監査(コスト込み予定リスク予算・買付上限
価格・同一寄付き決済資金の分離)」を完了した。P1の残り(株式分割、valuation
MktCap移行、Pine/Python不一致等)・P2は未着手。**
完了条件(指示書8章)の全達成はまだ先であり、本報告書は中間報告として、
達成済み/未達成を明確に分けて記載する。満席/DD分離の詳細・修正要因の分離・
DD解除方式5種の比較・8変種への影響測定はRISK_STATE_AUDIT_REPORT.md・
BUG_IMPACT_DECOMPOSITION_REPORT.md・DD_POLICY_COMPARISON_REPORT.md・
EXECUTION_RISK_VALIDATION_REPORT.md・STRATEGY_BEFORE_AFTER_COMPARISON.md参照。

## 1〜2章: 厳格な再現(完了)

`jquants_client.py`に`CACHE_ONLY_MODE`フラグと`CacheOnlyMiss`例外を追加し
(既定False、既存呼び出し元の挙動は不変)、キャッシュ未存在時はネット取得に
フォールバックせず即時終了するようにした上で、`jquants_backtest_build.main()`
相当と`jquants_strategy_b_matrix.run_variant()`のB3を同一入力で再実行した。

- ネットワーク接続ゼロで完走(キャッシュのみ、`v9_audit_data/manifest.json`に記録)。
- 2つのエントリポイントは修正前・修正後のいずれでも完全一致した
  (`entrypoint_parity_check.match: true`)。
- 修正前(本ラウンド開始時点)の再現値は、committed `jquants_backtest_results.json`
  と誤差ゼロで一致した(取引数51、PF1.7592732550521997)。

### 旧報告値(BACKTEST_V88_REPORT.md)との不一致の原因
本人から承認済みの通り、不一致は「固定コミットf4d927e内のMarkdown報告書と
JSON集計結果の差」であり、バックテストロジックの誤差ではない。git logで確認:
`jquants_backtest_build.py`と`jquants_backtest_results.json`はcommit 5fc8af5
(D48・銘柄コード正規化規則の訂正)で最後に再生成されたが、BACKTEST_V88_REPORT.md
はその後のcommit f4d927eで戦略Aの内容を追記する際にB3の数値を再検証せず、
D48修正前の数値を残していた(文書間の不整合。同じVer.8.8内のSTRATEGY_B_REPORT.md
は現在値+31.05%を記載しており、BACKTEST_V88_REPORT.mdのみが古かった)。
**今後はJSON再現値を修正前の基準値とする(本人指示通り)。旧報告書は監査証跡として
保持する。** 詳細は`v9_audit_data/manifest.json`の`reconciliation`節(ローカル専用)。

### 監査台帳
`v9_audit_data/`(Git管理対象外、ローカル専用)に、run_idごとに以下を出力する
仕組みを`backtest.py`の`audit_log`/`run_id`引数(既定None、判定ロジックは
一切変更しない観測専用の追記)として実装した:
`b3_signals.csv`・`b3_orders.csv`・`b3_trades.csv`・`b3_unsettled_trades.csv`
(本ラウンド新設)・`b3_daily_equity.csv`・`b3_open_positions.csv`・`manifest.json`。

## P0修正(完了した項目)

### P0-1/P0-2: 寄付き発注時の先読み排除・発注数量決定と約定時刻の整合

**不具合**: `backtest.py`の新規発注処理(③)が、ポジションサイジング(リスク予算
÷ストップ距離)に当日の実際の始値(`bar_today["open"]`)を使っていた。しかし
寄付き前発注型(market-on-open)では、発注時点でその日の始値がいくらになるかは
未知であり、前日終値までの確定情報でしか数量を決定できない(指示書P0)。

**修正**: 数量・目標値の決定基準を前営業日終値(`planning_price`。breakout.pyの
`sig.entry_price`と同値)に変更した。実際の約定価格(スリッページ込みの当日始値、
`actual_entry_price`)は損益計算にのみ使う。

**反例(修正前後)**: 前日終値1000、寄付き1050にギャップアップ、ストップ950、
リスク予算20,000円のケース。
- 修正前: stop_distance=1050-950=100円 → 200株
- 修正後: stop_distance=1000-950=50円 → 400株(`planning_price`基準)

(`tests/test_backtest.py::test_position_sizing_uses_prior_close_not_actual_open_lookahead_counterexample`)

**実務的な意味**: 修正後は、シグナル発生日からエントリー日にかけて価格が
ギャップアップするほど(=ブレイクアウト戦略としては「狙い通り強く動いた」
ケースほど)、ストップまでの実際の距離(`actual_entry_price - stop_price`)が
計画時の距離(`planning_price - stop_price`)より大きくなり、ストップに
掛かった場合の実現損失が「予定の2%」を超える(寄付き前発注の現実的なリスク)。
これは実装バグではなく、寄付き前に数量を確定する実務上避けられない制約である。

### P0-3: 期末未決済建玉を確定損益から除外

**不具合**: バックテスト期間末尾でまだ戦略自体の決済条件(損切り・利確・時間切れ)
に達していない建玉を、`_close_trade`で強制的に「売却した」ことにし、PF・勝率・
実現RRの対象である`trades`に混入させていた。期間境界という技術的な都合による
評価であり、戦略の実際の判断による決済ではないため統計を歪める。

**修正**: `BacktestResult`に`unsettled_trades`フィールドを新設し、期末の未決済
建玉は`_mark_unsettled`で時価評価のみ記録してそちらに分離した(スリッページ・
手数料・金利は適用しない、実際の売却ではないため)。`compute_metrics`が読む
`trades`には含めない。時価評価そのものはequity_curveの最終日分に既に反映済み
のため、総リターン評価からは失われない。

(`tests/test_backtest.py::test_window_end_unsettled_position_excluded_from_realized_metrics`、
既存の`test_open_position_at_window_end_is_closed_not_dropped`等も新挙動に更新した)

## P1修正(完了): 最大DD停止と「満席」の混同是正・解除条件の明確化

**不具合1(混同)**: `risk_manager.check_trading_halt()`が、単に同時保有上限
(2銘柄)に達している通常運用の状態(`capacity_full`)と、日次/週次損失・
最大DD・合計予定リスク超過という本当のリスク停止を同じ`halted`フラグで
扱っていた。B3の`audit_data/b3_halts.json`(Ver.8.9出力)30件全てが前者のみで、
後者は1件も無かったことから発見。前日が満席だっただけで、当日の寄付きギャップ
決済で枠が空いても新規発注がブロックされ続けるという不要な取引数抑制があった。

**不具合2(解除条件の欠落)**: 最大DD停止には発動条件しかなく、解除条件が
存在しなかった。新規発注停止中はequity自体が動かない(新しい損益が発生しない)
ため、一度でも最大DD(10%)を超えると**実質的に永久に解除されない**ことが
P0修正の検証中に発覚した(修正前の数値確認で取引数が51→7に激減し、原因調査で
発見)。

**修正**: 独立監査からの追加指示(2026-12-07)に基づき、停止理由を6分類
(RISK_HALT/CAPACITY_FULL/INSUFFICIENT_FUNDS/DATA_INVALID/EXECUTION_BLOCKED/
SIGNAL_REJECTED)に正規化した。`TradingHaltCheck`に`risk_halt`/`capacity_full`/
`insufficient_funds`/`daily_or_weekly_loss_halt`/`drawdown_halt_active`を追加し、
翌営業日に持ち越す停止判定から`capacity_full`・`insufficient_funds`単独の寄与を
除外した(どちらも当日の建玉状況から毎日再計算できるため)。最大DD停止の解除は、
equity回復ベースのヒステリシスでは解決しないため(上記理由)、**時間ベースの
クールダウン(暫定20営業日、`risk_cfg.drawdown_stop_cooldown_sessions`、
DECISION_LOG.md D63)**を採用した。新たにしきい値を超えた日からのみクールダウンを
開始し(前日既に超えていた場合は再始動しない)、クールダウン終了後は通常の判定に
戻る。詳細・8変種への単独影響測定はRISK_STATE_AUDIT_REPORT.md・
STRATEGY_BEFORE_AFTER_COMPARISON.md参照。

(`tests/test_backtest.py::test_drawdown_halt_releases_after_cooldown_not_permanently_stuck`、
`test_check_trading_halt_distinguishes_capacity_from_risk_halt`)

**(2026-12-08訂正)** 独立監査の追加指示により、この時間ベースのクールダウンは
正式承認された資金管理条件ではないと明確化された。**「自動解除なし」を正式な
比較基準に変更し、クールダウン(5・10・20営業日)およびDD停止なしは研究用途
専用の比較対象に位置づけを変更した。** 詳細はDD_POLICY_COMPARISON_REPORT.md、
`backtest.run_backtest()`の`dd_release_policy`引数(既定"none")参照。

## 寄付き発注の追加監査(完了、2026-12-08)

独立監査の追加指示「前日終値で株数を決定しただけでは、翌朝のギャップによる
予定リスク超過を防止できない」に対応し、(1)想定手数料・信用金利を予定リスクに
含めた上での株数切り下げ、(2)寄付き前に確定した買付上限価格を超えるギャップ
アップの見送り、(3)同一寄付きの決済資金を発注前の利用可能資金として扱わない
修正を実装した。詳細・反例・B3実データでの影響はEXECUTION_RISK_VALIDATION_
REPORT.md参照。

## B3の修正前後の成績比較(指示書「修正後に成績が悪化しても旧成績を取り戻そうと
しないこと」に従い、そのまま報告する)

**本ラウンドの追加指示により、DD解除条件を「自動解除なし」(正式基準)に変更し、
寄付き発注の追加監査を適用した結果、以下の数値に更新した(前回報告の
取引数40・PF0.7377からさらに悪化している。成績を良くする目的で条件を調整する
ことはしていない)。**

| 指標 | 修正前(committed JSON、f4d927e以来不変) | 修正後(本ラウンド、正式基準) |
|---|---|---|
| 取引数 | 51 | 8 |
| 勝率 | 43.14% | 12.50% |
| PF | 1.7592732550521997 | 0.10701758862004886 |
| 実現RR | 2.3190420180233544 | 0.749123120340342 |
| 平均R | — | -0.8676826377834082 |
| 最大DD | 9.980437626241079% | 11.282807478272753% |
| 総利益率 | +31.050046754408513% | -9.146505666069139% |
| 未決済建玉(unsettled) | (概念自体が無かった) | 0件 |
| DD理由の停止日数 | 0 | 201日(トリガー1回、解除0回=自動解除なしのため) |

**採用基準との照合(正式基準)**: PF≥1.5 → ✕(0.11)。実現RR≥2 → ✕(0.75)。
最大DD≤10% → ✕(11.28%)。取引数≥300 → ✕(8)。**4項目全て不採用。**

**この結果の解釈に関する留保**: 取引数が8件という極小標本であり、統計的安定性は
非常に低い。本報告書の数値は「P0/P1修正適用後の暫定再計算値」であり、指示書
7章の統計再検証(信頼区間・クラスタブートストラップ)が完了するまでは最終的な
採否判断の根拠としない。詳細な感応度(DD解除方式を変えた場合の参考値)は
DD_POLICY_COMPARISON_REPORT.md参照。

**B1/B2/B4/B4c/B6/B7/B8を含む全8変種での比較、個別修正の分離測定(どの修正が
どの変種にどの程度影響していたか)は STRATEGY_BEFORE_AFTER_COMPARISON.md・
BUG_IMPACT_DECOMPOSITION_REPORT.md・RISK_STATE_AUDIT_REPORT.mdにまとめた。**
全変種が採用基準4項目のうち少なくとも2項目(多くは3〜4項目)を満たさず、
全て不採用という結果になった。**重要な訂正: B6/B7のPF回復(0.114→0.45台)は
満席分離単独の効果ではなく、DD解除条件(クールダウン)を追加したこと自体に
起因することが判明した(BUG_IMPACT_DECOMPOSITION_REPORT.md参照、満席分離単独
ではB1/B2/B6/B7は旧実装と完全に同一の結果だった)。**

## 未修正・未着手(次ラウンドへの引き継ぎ、指示書8章「未解決事項の明示」対応)

- **寄付き確認後発注型**(始値観測後に数量決定): 現在のキャッシュが日足のみで
  分足が無いため**測定不能**(推測で補完しない)。分足データ取得の是非は本人判断
  (J-Quants分足アドオン、既存のPAID_DATA_EVALUATION.md参照)。
- 株式分割・併合は価格変化の近似判定(`em.detect_price_reset_ratio`)のまま。
  公式の分割比率・効力発生日データ(J-QuantsのAdjFactor)への移行は未着手。
- valuationエンドポイントへのMktCap移行(提供終了予定日2026-12-28)は未着手。
- ページネーション・欠損・日次市場区分の検証(指示書3章)は未着手。
- Pine ScriptとPythonの相対出来高・コンソリデーションフィルタの不一致
  (Ver.8.9 AUDIT_INPUT_MANIFEST.md 7章で発見、未修正)は未着手
  (`PINE_PYTHON_PARITY_REPORT.md`は次ラウンドで作成する)。
- 戦略Aの財務比較期間の不整合修正(指示書6章)は未着手。
- 統計再計算(信頼区間・集中度分析・クラスタブートストラップ・多重検定補正、
  指示書7章)は未着手(`STATISTICAL_VALIDATION_REPORT.md`は次ラウンドで作成する)。
- A2・Cの前向き模擬検証準備は未着手。
- DD停止以外の解除条件(手動解除・部分解除等)の要否は本人/独立監査の判断を待つ
  (自動解除なしを正式基準とすることは2026-12-08の追加指示で確定した)。
- 「寄付き確認後発注型」は分足データが無く引き続き測定不能
  (EXECUTION_RISK_VALIDATION_REPORT.md参照)。

## テスト

既存171件 + 本ラウンド追加16件(`AuditFixV90RegressionTests`4件・
`RiskStateSeparationRegressionTests`6件・`PreopenOrderExecutionAuditTests`4件・
その他DD解除方式テスト2件)= **187件、全件成功**
(`python -m unittest discover -s tests`)。追加したテストはいずれも合成データに
よる反例形式(修正前の挙動なら失敗するように構成)。
