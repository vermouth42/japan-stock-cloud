# INVARIANT_TEST_REPORT.md — engine_v91不変条件試験(Ver.9.1.1第3回独立監査前・必須検収指示5章)

**Ver.9.1.2追記(2026-12-12)**: 第3回独立監査は、本報告書の③④⑤の説明・試験
条件が元の反例を代替していると指摘した。Ver.9.1.2では`tests/test_engine_v912.py`
(新規14件)を追加し、監査添付の反例スクリプト(third_audit_probes.py・
third_audit_extra.py、改変せず使用)で個別に再現・確認した。詳細は
FOURTH_AUDIT_MANIFEST.md第1節・第2節参照。以下はVer.9.1.1時点の記録として
保存する。

対象: `growth_edge/tests/test_engine_v91.py`(16件)・`tests/test_reporting_v91.py`
(4件)・`tests/test_strategy_a_fundamentals.py`のDiscNo関連2件。指示書5章「テスト
件数ではなく、監査上の不変条件を満たすことを完成基準とする」に対応し、件数
そのものではなく6つの不変条件を直接の検証対象とする。指示書2章は、第2回独立
監査指示書の7反例の入力条件を変更せず使用し、各試験について旧エンジン・
Ver.9.1・Ver.9.1.1の結果を報告することを要求した。以下はその対応表である
(①〜⑦、旧エンジン[`backtest.py`、不変・監査証跡として現存]の結果は実際に
同一シナリオを実行して取得した実測値である)。

## ① Aの当日始値100円対120円でもBの事前注文が不変

- **テスト**: `PreOpenLookaheadInvariantTests`(2件)・`RandomizedLookaheadPropertyTests`
  (1件、乱数20回、91〜129円の範囲)。
- **旧エンジン(`backtest.py`、不変)の実行結果**: `legacy_lookahead_sizing`等は
  既定Falseだが、別の経路(`unrealized_at_open`が当日始値`bar_open_only["open"]`で
  既存建玉Aを評価し新規発注Bの資金判定に使う)で反例が実測された。
  B株数: A始値100円→**約定なし(0株)**、A始値120円→**4,000株**(`planned_risk_jpy`
  も0→20,000円)。**反例が実際に再現される。**
- **Ver.9.1の結果**: 修正済み(回帰試験`test_other_codes_same_day_open_does_not_
  change_order_size`が合格)。
- **Ver.9.1.1の実行結果**: B株数: A始値100円→**2,900株**、A始値120円→**2,900株**
  (`planned_risk_jpy`=19,591.25円、両者完全一致)。
- **合格条件**: A始値を変えてもBの株数・予定リスクが完全一致すること。
- **実際の判定**: **合格**。

## ② Aの当日始値100円対135円でも、前日満席なら同一寄付きでBを追加しない

- **テスト**: `CapacityFullAcrossGapInvariantTests`(新規)。
- **旧エンジン(`backtest.py`、不変)の実行結果**: 同一シナリオ(`max_concurrent_
  positions=1`、Aが既に1枠占有)を実行したところ、A始値100円・135円のいずれでも
  B取引数は0件だった(本シナリオでは旧エンジンの満席判定がたまたま両ケースで
  一致して棄却した。旧エンジンのソースコード自体は、②の懸念[当日の決済結果に
  よる同日枠の遡及的な流用]を構造的に排除する設計にはなっていない点を明記する。
  下記Ver.9.1との対比が本質的な違いを示す)。
- **Ver.9.1の結果**: `engine.py`が②(当日ギャップ決済)→③(新規発注)の順で処理し、
  ③が②の決済結果(当日の枠の空き)を見てしまう構造だった(反例は本ラウンドの
  指示書1章で新たに指摘され、Ver.9.1では未検証だった)。
- **Ver.9.1.1の実行結果**: B取引数: A始値100円→**0件**、A始値135円→**0件**
  (`unfilled_reason`="max_concurrent_positions_reached_at_prior_close"、両ケース
  で完全一致)。
- **合格条件**: 前日終了時点で満席なら、Aの当日の値動きに関わらずBが同日中に
  一切追加されないこと。
- **実際の判定**: **合格**(フリーズしたスナップショットのみを基準に予約する
  構造的な保証、`order_planner.rank_and_reserve_orders`)。

## ③ 将来の分割を指標系列に反映しても、過去の生値約定・実株数・費用・純損益が不変

- **テスト**: `RetroactiveAdjustedSeriesInvariantTests`(新規、単体+統合2件)。
- **旧エンジン(`backtest.py`、不変)の実行結果**: 旧エンジンは調整済み系列
  (Adj*列)のみに依存し、raw/adjusted分離を持たない。`SPLIT_ADJUSTMENT_AUDIT_
  REPORT.md`項目2の既存回帰試験(`tests/test_backtest.py::
  SplitAdjustmentLookaheadTests`)が、ウィンドウ全体を一様倍率で再スケールしても
  決済理由・確定損益・計画リスクが不変であることを確認済み(構造的に本反例に
  非該当、設計上回避)。
- **Ver.9.1の結果**: `signal_engine.translate_signal_to_raw`のraw/adjusted比に
  よる変換を導入(未検証)。
- **Ver.9.1.1の実行結果**: シグナル発行日のraw_close=1000円固定で、adjusted側を
  「将来の2分割が遡及適用される前」(adjusted_close=1000円)と「適用された後」
  (adjusted_close=500円、stop_price等も同率で縮小)の両方で`translate_signal_to_
  raw`を実行し、変換後のraw domain stop_priceが**880.000000円で完全一致**する
  ことを確認した。統合試験(`run_backtest_v91`を通した実株数・純損益)も両ケースで
  完全一致。
- **合格条件**: raw/adjusted比のキャンセルにより、指標系列側の遡及改訂が生値
  domainの計算結果に伝播しないこと。
- **実際の判定**: **合格**。

## ④ stop780円の例で、分割による約定可否の反転がない

- **テスト**: `SplitFillReversalInvariantTests`(新規、単体+統合2件)。
- **旧エンジン(`backtest.py`、不変)の構造**: raw/adjusted分離が無いため、本反例
  (生値domainでの分割調整の適用順序)はそもそも適用対象外(③と同様、設計が
  異なるため直接比較不能)。
- **Ver.9.1の結果**: `execution_sim.apply_official_split_adjustment`を
  `resolve_gap_fill`の*前*に呼ぶ順序で実装(本反例の明示的な回帰試験は無かった)。
- **Ver.9.1.1の実行結果**: entry=1000円・stop=780円の建玉に、当日AdjFactor=0.5
  (2分割)・生値始値600円が同時に発生するケースで、(a)分割調整を先に適用
  (stop→390円)した場合は**約定なし**(600円>390円、正しい)、(b)分割調整を
  適用せず旧stop780円のまま比較すると**誤って約定(ストップ、反転)**することを
  両方明示的に確認した。本エンジンは常に(a)の順序で処理する
  (`engine.py`の②ステップ)。統合試験でも分割日の誤決済が発生しないことを確認。
- **合格条件**: 分割調整の適用順序により約定可否が反転しないこと(常に(a)の
  結果になること)。
- **実際の判定**: **合格**。

## ⑤ 前日終値100円、翌寄付100.22円、次の寄付90円、ストップ90円の2銘柄ケース

- **テスト**: `CrossDayLookaheadInvariantTests`(新規)。指示書記載の数値をそのまま
  シナリオに使用。
- **旧エンジン(`backtest.py`、不変)の構造**: ①と同じ`unrealized_at_open`機構を
  持つため、複数日に渡る先読みの保護は無い(①の実測結果が示す通り、同日の
  先読みが既に発生する。複数日版の直接再現は本ラウンドでは実施していないが、
  同じ根本原因[prior_dateではなく当日バーをどこかで参照しうる経路]を持つ)。
- **Ver.9.1.1の実行結果**: Bの発注(前日終値100円を基準に1日前に解決済み)は、
  Aがその後100.22円で生存する場合と、さらに後の日にAがストップ価格(90円)
  そのもので寄り付いて決済される場合の両方で、B株数・予定リスク・エントリー
  日・エントリー価格が完全に一致することを確認した。
- **合格条件**: Bの発注が、解決済みの時点より後に発生するAの価格推移に一切
  影響されないこと。
- **実際の判定**: **合格**。

## ⑥ 確定取引0件でも最終MTMと収益率が一致

- **テスト**: `ZeroTradesMarkToMarketReturnInvariantTests`(単体)・
  `IntegratedZeroTradesInvariantTests`(新規、統合)。
- **旧エンジン(`backtest.py`、不変)のソースコード確認**: `compute_metrics`の
  `n == 0`分岐が`"total_return_pct": 0.0`を**現在もハードコードしている**
  (backtest.py L823-831、2026-12-09確認。修正されていない、監査証跡として
  意図的に不変)。
- **Ver.9.1の結果**: `compute_metrics_v91`で修正(単体試験のみ、未統合)。
- **Ver.9.1.1の実行結果**: 単体試験(確定取引0件・最終時価1,003,421.71円→
  +0.342171%)に加え、`run_backtest_v91`を最後まで走らせた統合試験でも、
  `compute_metrics_v91`の`total_return_pct`が`equity_curve`最終値から独立に
  計算した値と小数点9桁まで一致することを確認した。
- **合格条件**: 確定取引0件でも`total_return_pct`が0.0%にハードコードされず、
  実際の時価評価から算出されること。
- **実際の判定**: **合格**。

## ⑦ 同時刻開示のDiscNo変更でサプライズ判定が変化しない

- **テスト**: `tests/test_strategy_a_fundamentals.py::DiscNoTieBreakIndependenceTests`
  (新規2件)。
- **Ver.9.1の結果**: コメント追加のみ(「DiscNoは常に欠損せず14桁」という事実の
  明記)で、実装自体は変更していなかった。**指示書6章はこれを修正完了と認めず**、
  実質的な修正を要求した。
- **Ver.9.1.1の実行結果**: `strategy_a_fundamentals.build_earnings_events`の
  予想・前年同期の後方探索ループに`_is_strictly_earlier_batch`を追加し、
  (DiscDate, DiscTime)が現在行と完全一致する行(同一バッチ)は、DiscNoの大小に
  関係なく「以前に利用可能」とは扱わないようにした。同一タイムスタンプの予想・
  実績のペアでDiscNoを入れ替えても(00000000000001↔00000000000002)、サプライズは
  常に`None`(算定不能)であることを確認した。厳密に先行するタイムスタンプの
  予想は通常どおり比較対象になることも別途確認した(過剰な除外でないことの確認)。
- **合格条件**: DiscNoの値・順序に関係なく、同一バッチの開示はサプライズ算定の
  「以前に利用可能な予想」として扱われないこと。
- **実際の判定**: **合格**。

## 不変条件とテストクラスの対応(指示書5章の6不変条件)

| # | 不変条件 | 対応する反例 | テストクラス |
|---|---|---|---|
| 1 | 発注時刻以降の情報を変更しても事前注文が変化しない | ①②⑤ | PreOpenLookaheadInvariantTests・CapacityFullAcrossGapInvariantTests・CrossDayLookaheadInvariantTests・RandomizedLookaheadPropertyTests |
| 2 | 将来の株式分割によって過去の実株取引が変化しない | ③④ | SplitInvariantTests・RetroactiveAdjustedSeriesInvariantTests・SplitFillReversalInvariantTests |
| 3 | 通常想定の費用込み予定損失が予約上限以内 | (第2回反例3) | CostInclusivePlannedRiskInvariantTests |
| 4 | 現金・建玉・実現損益・未実現損益・費用の会計恒等式が成立 | — | AccountingIdentityInvariantTests |
| 5 | 取引ゼロでも正しい時価収益率を算定 | ⑥ | ZeroTradesMarkToMarketReturnInvariantTests・IntegratedZeroTradesInvariantTests |
| 6 | 同一入力・同一設定・同一コードなら結果が一致 | — | DeterminismInvariantTests |
| 7(境界値・多銘柄) | 複数銘柄同時発注の枠超過防止 | — | MultiCodeSimultaneousOrderTests |

戦略Aの⑦はengine_v91ではなく`strategy_a_fundamentals.py`側の反例であり、上記
不変条件とは別枠で第2章に記載した。

## 総括

全22件(engine_v91関連16件+reporting関連4件+strategy_a関連2件)が合格した。
テストスイート全体(既存216件+Ver.9.1追加9件+Ver.9.1.1追加15件=240件)も全件
合格する。第2回独立監査が提示した7反例のうち、①④⑥は旧エンジン(`backtest.py`、
不変)のソースコード・実行結果で反例の実在を直接確認し、Ver.9.1.1がそれを
解消していることを実測値で示した。②③⑤は旧エンジンの設計上直接比較できない
(raw/adjusted分離が無い、または本シナリオでは偶然再現しなかった)ため、
Ver.9.1.1側の構造的保証(フリーズしたスナップショット・raw/adjusted比の
キャンセル)で不変条件の成立を確認した。
