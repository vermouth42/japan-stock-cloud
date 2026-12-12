# ENGINE_ARCHITECTURE_V91.md — Ver.9.1.2研究用エンジンの設計(第3回独立監査後の最小修正対応)

対象: `growth_edge/engine_v91/`(ブランチ`engine-rebuild-v912`、基準コミット
`48b1096`)。旧エンジン(`backtest.py`・`jquants_backtest_build.py`・
`execution_model.py`等)は監査証跡・比較用にそのまま保存し、変更しない
(最小修正指示書0章)。`execution_model.py`は新規関数`round_price_down_
conservative`の追加のみで既存関数は無変更。

## -1. Ver.9.1.2(本ラウンド)での変更点概要

第3回独立監査が実証した新規・残存P0指摘(P0-01〜08、P0-09戦略Aは別検収
工程として対象外)に対応した。詳細な反例・修正箇所・試験はFOURTH_AUDIT_
MANIFEST.md第1節の対応表を正本とする。要約:

1. **UL/LL到達フラグ単独での約定不能判定を廃止**(P0-01): `execution_sim.
   is_unfillable_sell/is_locked_up`が、終日一本値(O=H=L=C)パターンのみで
   約定不能と判定する(J-Quants公式仕様でUL/LLが「到達」フラグであり終日
   売買不能を意味しないことを確認)。
2. **分割日のexit_price clampを当日自身のhigh/low基準に変更**(P0-02):
   `resolve_intraday_exit`が`em.resolve_same_bar_exit`へ`prior_close`を
   渡さなくなり、別スケールの前日終値による架空clampが発生しない。発注日
   当日の分割も`resolve_reserved_order_fill`でその場で変換する。
3. **企業行動種別をJ-Quants公式ExRT値で分類、端株はfloor+残存端数で保存**
   (P0-03): `classify_corporate_action`がExRT(1/2/3)を直接使用。OHLC欠損日も
   企業行動情報(`adj_factor`/`ex_rights_type`)を`data_provider.build_raw_
   bars_by_code`で保持する。同一企業行動の二重適用をaction_idで防止。
4. **隔離建玉は保有枠・予約リスクを占有したまま評価を凍結する**(P0-04):
   `engine.py`に`isolated_open_positions`を新設し、即時削除ではなく
   window末尾でのみ確定する(`Trade.isolated_frozen_valuation_price`)。
   `EngineResult.contains_isolated_positions`で明示する。
5. **許容する最大買付価格を列挙的に探索、金利予約日数を実測最大ギャップから
   算出**(P0-05): `order_planner.plan_order`が費用込みworst-case RRを
   許容誤差なしで満たす価格を探索し、`engine.compute_max_inter_session_gap_
   days`が実データセットから保守的な金利日数を算出する。
6. **シグナル時点までの生のadj_factor列のみで指標窓を再構成**(P0-06):
   `data_provider.rebase_indicator_window_as_of`がJ-Quants公開済みAdj*列を
   一切使わず、将来の分割・API再計算が過去のstop/ATRに影響しないことを
   保証する。
7. **正式モンテカルロを16セル全てnullへ変更**(P0-07): `reporting.run_
   daily_block_bootstrap_grid`が常にnull+`invalid_chronology_and_price_
   path_model`を返す。旧実装は`_run_daily_block_bootstrap_grid_invalid_
   reference_only`として証跡保全のみ継続する。
8. **入力実体・実効設定のhashと変種別完全台帳を保存**(P0-08): 新設の
   `jquants_engine_v912_rerun.py`が、個別キャッシュファイルのSHA256・
   実効config hash・変種×資金区分ごとの完全台帳を`v91_audit_data_v912/`
   (非公開)へ保存する。

## 0. Ver.9.1.1(前ラウンド)での変更点概要

第3回独立監査前・必須検収指示(基準コミット`92a7464`)は、Ver.9.1の実装を
「開発成果として受理」した上で、GitHub上のソースコードを確認した結果、第2回
独立監査の必須指摘が**残存している**として、研究用エンジンとしての承認を保留
した。本ラウンドはその残存事項に限定して対応した:

1. **発注・約定処理の時系列を完全に分離**(指示書1章): `engine.py`が、前営業日
   終了時点の建玉スナップショットを*フリーズ*し、当日のいずれのバーも読まずに
   発注候補の順位付け・予約(`order_planner.rank_and_reserve_orders`)を確定した
   *後*に、初めて当日の価格情報を読み、既存建玉の決済と予約済み注文の約定を
   独立に解決するよう再構成した(旧Ver.9.1は、当日の既存建玉ギャップ決済→
   新規発注の順で処理しており、当日自身の決済結果[枠の空き]を同日の新規発注
   判定に流用できてしまっていた)。
2. **予定リスクの算定基準を「許容する最大買付価格」に変更**(指示書3章):
   `order_planner.plan_order`が、値幅制限上限とRR確保上限(費用込み計画RRが
   `min_risk_reward`を満たす上限価格)の小さい方を*先に*確定し、その価格での
   最悪ケース損失が予算内になるよう株数を決める(旧Ver.9.1は逆に、通常ケースの
   株数を決めてからその株数が予算を使い切る価格を逆算していた)。
3. **企業行動の種別区別・隔離**(指示書4章): `execution_sim.classify_corporate_action`
   が、AdjFactor!=1の変更日を「典型的な分割・併合比率に一致する」か否かで分類
   し、一致しない場合(ライツイシュー等の疑いがあるが確証なし)は調整を適用せず
   隔離する(`Trade.isolated_reason`、正式指標から除外)。
4. **valuationの厳密な定義**(指示書5章): `data_provider`が、旧MktCapへの
   フォールバックを一切行わない正式経路(`_apply_strict_valuation_market_cap`)
   と、比較専用の旧定義(`build_signal_bars_by_code_legacy_mktcap_fallback`)を
   明確に分離した。
5. **戦略Aの同時刻開示タイブレークの実質的修正**(指示書6章): `strategy_a_
   fundamentals.py`が、コメント追加に留まらず、同一(DiscDate, DiscTime)の開示を
   「以前に利用可能」とは扱わない実装(`_is_strictly_earlier_batch`)に変更した。
6. **正式モンテカルロの手法変更**(指示書7章): `reporting.run_daily_block_bootstrap_grid`
   が、取引単位のR倍率リサンプリングではなく、営業日単位のブロックを復元抽出して
   `run_backtest_v91`を丸ごと再実行する(候補・発注・約定・不成立・建玉・DD停止
   の全ダイナミクスを再現する)。旧方式は参考分析に位置づけを変更した。

以下の第1〜4節はVer.9.1時点の記述を保持し、変更箇所には上記0節の対応する
番号を付記する。

## 1. 背景: 第2回独立監査が確認した4件の実行時不具合

第2回独立監査(基準コミット`12168973`)は、既存テストが捉えていなかった4件の
実行時不具合を人工データで再現した。本エンジンは、これらをbacktest.pyへの
場当たり的な条件分岐追加ではなく、責務分離された新しい設計で修正する。

| # | 不具合 | 原因 | 修正方針 |
|---|---|---|---|
| 1 | 寄付き前の発注数量が、無関係な銘柄の当日始値で変化する | 既存建玉の評価損益を「当日始値」で計算し、新規発注の資金判定に使っていた | 既存建玉の評価は常に「前営業日終値」のみを使う(`order_planner.compute_preopen_equity_snapshot`) |
| 2 | 将来の分割を遡及させると過去の確定利益が変わる | シグナル検出・発注計画・約定のすべてが単一の調整済み価格系列(Adj*列)に依存しており、将来の企業行動でAdj*列が遡及改訂されると過去の判断も変わった | 約定・会計は生値系列のみを使う(`data_provider.build_raw_bars_by_code`)。シグナル検出(調整済み系列)との接続は、シグナル発行日1回限りのraw/adjusted比で行う(`signal_engine.translate_signal_to_raw`)。分割調整自体は価格ジャンプの推測ではなく公式AdjFactorで行う(`execution_sim.apply_official_split_adjustment`) |
| 3 | 予定損失(2%)・合計予定リスク(4%)が、スリッページ・金利を含めず過小算定されていた | ストップ決済時の想定約定価格にスリッページを適用していなかった。信用金利も1日分のみ見積もっていた | `order_planner.plan_order`が、実際の約定(`execution_sim`)と同一のスリッページモデルを使い、金利は最大保有期間分で見積もる。結果の`planned_risk_jpy`はコスト込みの最悪ケースであり、台帳(Rの分母・合計予定リスクの判定)にそのまま使う |
| 4 | 確定取引0件・期末未決済建玉に未実現益がある場合、総利益率が常に0.0%と出力される | `compute_metrics`のtrade_count==0分岐が`total_return_pct`を0.0でハードコードしていた | `portfolio_accounting.compute_metrics_v91`は、trade_count==0であっても常に`equity_curve`の最終時価(未決済建玉の時価評価を含む)から算出する |

4件とも`tests/test_engine_v91.py`に人工データによる直接の回帰試験がある
(各不変条件テストクラスのdocstringに元の反例を記載)。

## 2. モジュール構成(6つの責務分離)

```
engine_v91/
  data_provider.py       ① データ管理・時点管理
  signal_engine.py        ② シグナル生成
  order_planner.py        ③ 寄付き前の発注計画・資金予約
  execution_sim.py        ④ 約定シミュレーション
  portfolio_accounting.py ⑤ ポートフォリオ会計・リスク管理
  reporting.py             ⑥ 統計分析・報告書生成
  engine.py                上記を束ねるオーケストレーター(run_backtest_v91)
```

### ① data_provider — 生値/調整済み値の分離

J-Quants `/equities/bars/daily`の各レコードは、生値(O/H/L/C/Vo)と公式調整済み値
(AdjO/AdjH/AdjL/AdjC/AdjVo)、調整係数そのもの(AdjFactor、通常1.0)、値幅制限の
公式フラグ(UL/LL)を同時に持つ(確認日2026-12-09、キャッシュ直接確認)。

- `build_signal_bars_by_code()`: 調整済み系列。シグナル検出(移動平均・ATR・
  52週高値等、連続性が必要な指標)専用。既存`jquants_backtest_build.build_bars_by_code`
  をそのまま再利用する。
- `build_raw_bars_by_code()`: 生値系列+AdjFactor+UL/LL。約定シミュレーション・
  ポジション会計専用。新規実装。

`require_cache_only()`により、`jq.CACHE_ONLY_MODE`が`True`でない状態での呼び出しは
`NetworkAccessBlocked`例外でハードフェイルする(Ver.9.0ラウンドでの環境変数設定
ミスによる意図しないネットワーク接続の再発防止)。

### ② signal_engine — raw/adjusted変換

`breakout.py`(既存、再利用)で調整済み系列からシグナルを検出し、
`translate_signal_to_raw()`で生値domainに変換する。変換はシグナル発行日1回限りの
比(`raw_close(日) / adjusted_close(日)`)で行うため、キャッシュ取得後にAdj*列が
遡及的に改訂されても、発行済みのシグナル・それに基づく発注・約定には影響しない。

### ③ order_planner — 発注時刻より後の情報を渡さない(Ver.9.1.1で0節1・2を反映)

`compute_preopen_equity_snapshot()`は、既存建玉の評価損益を前営業日終値のみで
計算する(当日のいずれのバーも参照しない)。`plan_order()`は、値幅制限上限
(`execution_model.limit_up_price`)とRR確保上限(費用込み計画RRが
`risk_cfg.min_risk_reward`を満たす上限価格)のうち小さい方を`max_buy_price_jpy`
として*先に*確定し、その価格で約定した場合の費用込み最悪ケース損失が予算内に
収まるよう株数を決める。台帳の`planned_risk_jpy`はこの最悪ケース値であり、
通常想定(ギャップ無し)の参考値(`typical_case_risk_jpy`等)とは明確に区別
して保持する。

`rank_and_reserve_orders()`が、前営業日終了時点で確定した建玉・資金の
スナップショット(`ReservationState`)のみを基準に発注候補を順位付け・予約する
(当日のバーは一切参照しない)。`engine.py`は、この予約結果が確定した*後*に
初めて当日の価格情報を読み、既存建玉の決済(②)と予約済み注文の約定(③で確定
済みのリストのみ)を独立に解決する。これにより、満席時に当日の決済で枠が
空いても、その空きを同日の別注文に遡って流用することが構造的に発生しない。

### ④ execution_sim — 公式データに基づく約定(Ver.9.1.1で0節3を反映)

分割・併合の保有株数・取得原価・ストップ・目標価格の変換は、当日のバーに含まれる
公式AdjFactorが1.0でなく、かつその比率が典型的な分割・併合比率と一致する場合
(`classify_corporate_action`が`"clean_split_or_consolidation"`と判定した場合)
にのみ行う(`apply_official_split_adjustment`)。比率が一致しない場合
(ExRTフィールドの正式な値定義が確認できないため、比率のみを基準に判定する。
ライツイシュー等の疑いがあるが確証なし)は`"unknown_adjustment_type_isolated"`
として調整を適用せず、`engine.py`が直近既知値で時価決済して隔離する
(`Trade.isolated_reason`、正式な確定取引・PF等には混入しない)。価格ジャンプ
からの推測(旧`execution_model.detect_price_reset_ratio`)は使わない。値幅制限
による約定不能判定は、UL/LL公式フラグを優先し、フラグが無い場合のみ既存の
価格テーブル照合にフォールバックする。

### ⑤ portfolio_accounting — 会計恒等式・期末評価の修正

`verify_accounting_identity()`で、現金相当+未実現損益(手数料込み)== 時価評価
equityの恒等式を検査する。`compute_metrics_v91()`は、確定取引が0件でも常に
`equity_curve`の最終時価からリターンを算出する。

### ⑥ reporting — 16条件モンテカルロ・null許容(Ver.9.1.1で0節6を反映)

`run_daily_block_bootstrap_grid()`(正式結果)は、リスク率(0.5/1.0/1.5/2.0%)×
暦期間(3/6/12/36か月)の16条件それぞれについて、実在の営業日ブロック(既定
21営業日)を復元抽出して連結した日付列で`run_backtest_v91`を丸ごと再実行する
(候補・発注・約定・不成立・建玉・DD停止の全ダイナミクスを含む)。標本不足で
ブロックが1つも作れない場合のみ`null`+`null_reason`を返す(通常は推定不能に
ならない、取引0件の変種でも「取引が発生しない」という正当な結果が得られる)。

`run_monte_carlo_grid()`(取引単位のR倍率リサンプリング、旧方式)は**参考分析**
として保持する。暦期間は実際の取引頻度(取引数÷バックテスト窓の実際の暦月数)
から変換するため、取引0件・暦月数算定不能・推定取引数0件のいずれかに該当する
条件は`null`+`null_reason`を返す(正式結果ではこの限界は解消されている)。

## 3. 既存モジュールの再利用

`risk_manager.py`(資金管理ルール自体)・`execution_model.py`(コスト・値幅制限
モデル)・`monte_carlo.py`(モンテカルロの数値計算)・`breakout.py`(シグナル検出
パターン)・`jquants_backtest_build.py`の点時点ユニバース判定関数群
(`load_progress_dates`・`build_market_cap_by_code_from_valuation`・
`build_growth_membership_by_snapshot`・`market_cap_jpy_at_open`・`is_growth_as_of`)
は、第1回・第2回のいずれの独立監査でも指摘を受けていないため、そのまま再利用する
(指示書2章「既存モジュールの再利用は認める」)。

## 4. 旧エンジンとの関係

`backtest.py`・`jquants_backtest_build.py`・`jquants_strategy_b_matrix.py`等は
削除・変更しない。`BACKTEST_V91_REPORT.md`は、同じ基準データ(キャッシュ)に対する
旧エンジン(`backtest.py`、第2回独立監査で不承認)と新エンジン(`engine_v91`)の
結果を並べて報告する。
