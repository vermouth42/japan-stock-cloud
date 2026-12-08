# AUDIT_FIX_REPORT.md — Ver.9.0独立監査対応・P0/P1/P2修正報告(2026-12-08、第2回独立監査準備 最終更新)

## これは何か
「Claude Code用実装指示書 GROWTH EDGE Ver.8.8再監査」(監査基準コミット
f4d927e22850b156cb7bd32f4a902c6d086883db)の1〜2章(厳格な再現・監査台帳)、
P0(致命的不具合)、P1、P2(統計再検証)の対応結果の報告。専用の検証ブランチ
`audit-fix-v9`(隔離作業ツリー`../growth-edge-v8-audit-fix/`)で作業した。
`growth-edge-v8`・`main`・Ver.7.5・監査基準コミットf4d927eには一切変更を
加えていない。

**本版は開発続行指示(2026-12-08)で指定された残存修正(株式分割・併合の
公式調整係数移行、信用余力の精緻化、valuation MktCap移行、ページネーション・
日次ユニバース、Pine/Python不一致、統計再検証)を全て対応した最終報告である。**
全監査項目の修正済み・検証済み・データ不足・未着手の分類は本書末尾の
「監査項目の最終分類」節を参照。満席/DD分離の詳細・修正要因の分離・DD解除
方式5種の比較・8変種への影響測定・統計再検証はRISK_STATE_AUDIT_REPORT.md・
BUG_IMPACT_DECOMPOSITION_REPORT.md・DD_POLICY_COMPARISON_REPORT.md・
EXECUTION_RISK_VALIDATION_REPORT.md・STRATEGY_BEFORE_AFTER_COMPARISON.md・
STATISTICAL_VALIDATION_REPORT.md参照。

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

**最終版(P0/P1/P2の全修正適用、株式分割調整・valuation MktCap・日次ユニバースを
含む)の数値は以下。成績を良くする目的で条件を調整することはしていない。**

| 指標 | 修正前(committed JSON、f4d927e以来不変) | 修正後(最終、正式基準) |
|---|---|---|
| 取引数 | 51 | 9 |
| 勝率 | 43.14% | 22.22% |
| PF | 1.7592732550521997 | 0.23176103759437672 |
| 実現RR | 2.3190420180233544 | 0.8111636315803185 |
| 最大DD | 9.980437626241079% | 11.235615256020205% |
| 総利益率 | +31.050046754408513% | -7.5517593701264945% |
| 未決済建玉(unsettled) | (概念自体が無かった) | 0件 |
| DD理由の停止日数 | 0 | 201日(トリガー1回、解除0回=自動解除なしのため) |

**採用基準との照合(正式基準)**: PF≥1.5 → ✕(0.23)。実現RR≥2 → ✕(0.81)。
最大DD≤10% → ✕(11.24%)。取引数≥300 → ✕(9)。**4項目全て不採用。**

**この結果の解釈に関する留保**: 取引数が9件という極小標本であり、統計的安定性は
非常に低い。統計再検証(STATISTICAL_VALIDATION_REPORT.md)により、PF95%
信頼区間は[0.000, 0.902]であることを確認した。標本不足そのものが、PFの悪さ
以前の根本的な制約である。詳細な感応度(DD解除方式を変えた場合の参考値)は
DD_POLICY_COMPARISON_REPORT.md参照。

**B1/B2/B4/B4c/B6/B7/B8を含む全8変種での比較、個別修正の分離測定(どの修正が
どの変種にどの程度影響していたか)は STRATEGY_BEFORE_AFTER_COMPARISON.md・
BUG_IMPACT_DECOMPOSITION_REPORT.md・RISK_STATE_AUDIT_REPORT.mdにまとめた。**
全変種が採用基準4項目のうち少なくとも2項目(多くは3〜4項目)を満たさず、
全て不採用という結果になった。**重要な訂正: B6/B7のPF回復(0.114→0.45台)は
満席分離単独の効果ではなく、DD解除条件(クールダウン)を追加したこと自体に
起因することが判明した(BUG_IMPACT_DECOMPOSITION_REPORT.md参照、満席分離単独
ではB1/B2/B6/B7は旧実装と完全に同一の結果だった)。**

## 監査項目の最終分類(開発続行指示5章「修正済み・検証済み・データ不足・
未着手を区別する」への対応)

| # | 項目 | 分類 | 根拠 |
|---|---|---|---|
| 1 | 寄付き発注の先読み排除(P0) | **修正済み・検証済み** | 反例テスト、全8変種再検証完了 |
| 2 | 期末未決済建玉の確定損益からの除外(P0) | **修正済み・検証済み** | 反例テスト完了 |
| 3 | 最大DD停止と満席の混同是正(P1) | **修正済み・検証済み** | BUG_IMPACT_DECOMPOSITION_REPORT.md、単独効果がB1/B2/B6/B7でゼロと判明・訂正済み |
| 4 | DD停止の解除条件再設計(自動解除なしを正式基準) | **修正済み・検証済み** | DD_POLICY_COMPARISON_REPORT.md、5方式比較完了 |
| 5 | 寄付き発注の追加監査(コスト込みリスク予算・買付上限価格・同一寄付き決済資金) | **修正済み・検証済み** | EXECUTION_RISK_VALIDATION_REPORT.md、反例テスト4件 |
| 6 | 株式分割・併合の公式調整係数(AdjFactor)移行 | **修正済み・検証済み** | 実データ(2:1分割)で確認、反例テスト2件 |
| 7 | 信用余力(margin_multiple)の精緻化 | **修正済み・検証済み** | SBI証券公式ページ(確認日2026-12-08)により31%(旧30%は誤り)に再訂正。評価益を加算しない非対称処理・allow_margin=Falseでの倍率1.0・最低保証金/単一注文上限を追加。回帰テスト7件。維持率・margin call機構は**データ不足**(公式の単一規定が無く、ブローカー個別設定であることを確認済み、モデル化は見送り) |
| 8 | valuation MktCap移行(提供終了2026-12-28) | **修正済み・検証済み** | date単位一括取得、全戦略の`build_bars_by_code`に接続。単独効果はこのデータセットでゼロと確認 |
| 9 | ページネーション(pagination_key)対応 | **修正済み・検証済み** | 既存キャッシュ1175ファイル走査で欠落ゼロを確認、回帰テスト2件 |
| 10 | 日次ユニバース(週次→日次)移行 | **修正済み・検証済み** | 488件取得完了、単独効果はこのデータセットでゼロと確認 |
| 11 | Pine Script/Python不一致(相対出来高・コンソリデーションフィルタ) | **修正済み・未検証** | Pine側を修正したが、TradingView環境での動作確認(本人のみ可能)は未実施 |
| 12 | 戦略Aの財務比較期間 | **修正済み・検証済み** | 第1回監査時点では不具合未確認(D76)だったが、第2回指示の具体的指摘を受け実データ調査の結果、四半期累計実績を通期予想と比較する不具合等を実際に確認・修正した(D79、strategy_a_fundamentals.py書き直し、回帰テスト10件、STRATEGY_A_REPORT.md) |
| 13 | 統計再検証(信頼区間・ブロックブートストラップ・モンテカルロ・利益集中度) | **修正済み・検証済み** | STATISTICAL_VALIDATION_REPORT.md、全8変種完了(標本不足のため参考値扱い) |
| 14 | 「寄付き確認後発注型」の測定 | **データ不足** | 分足データが無く測定不能(推測で補完しない、分足アドオン契約は本人判断) |
| 15 | A2・Cの前向き検証 | **未着手(準備のみ)** | STRATEGY_RESEARCH_ROADMAP.mdで計画整理のみ実施、指示書の明示的な範囲(実装は次ラウンド) |
| 16 | VCP・VWAPリテスト・アンカードVWAP・マルチタイムフレーム・相対強度/出来高の新規研究 | **未着手(準備のみ)** | STRATEGY_RESEARCH_ROADMAP.mdでデータ・仮説・実装可否を整理、指示書の明示的な指定により実装は見送り |
| 17 | JPX公式の新規上場・上場廃止・市場変更履歴の直接照合 | **データ不足** | JPX公式ページへの自動アクセスが403で拒否される(本人による直接確認が必要) |
| 18 | 株式分割・併合処理の追加監査(第2回指示2章、9項目チェックリスト) | **修正済み・検証済み(6項目は既存設計で構造的に非該当、2項目は回帰テスト、1項目は既知の限界として明記)** | SPLIT_ADJUSTMENT_AUDIT_REPORT.md新設。コード変更は無し(既存設計の妥当性確認) |
| 19 | データ取得・完全性の確認(第2回指示4章、487/488/490の差異) | **修正済み・検証済み** | DATA_COMPLETENESS_RECONCILIATION.md新設。valuation取得日数の誤記(488→487)を複数報告書で訂正 |

## テスト

既存198件 + 第2回独立監査準備指示での追加18件(信用余力の回帰7件・分割調整
将来AdjFactor回帰1件・戦略Aの財務期間比較回帰10件)
= **216件、全件成功**(`python -m unittest discover -s tests`)。追加したテストは
いずれも合成データによる反例形式(修正前の挙動なら失敗するように構成)。
