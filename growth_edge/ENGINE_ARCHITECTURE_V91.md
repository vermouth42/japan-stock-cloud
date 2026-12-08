# ENGINE_ARCHITECTURE_V91.md — Ver.9.1研究用エンジンの設計(第2回独立監査対応)

対象: `growth_edge/engine_v91/`(新規追加、ブランチ`engine-rebuild-v91`、基準コミット
`12168973`)。旧エンジン(`backtest.py`・`jquants_backtest_build.py`等)は監査証跡・
比較用にそのまま保存し、変更しない(GROWTH EDGE Ver.9.1エンジン再設計・第2回独立
監査対応指示1章)。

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

### ③ order_planner — 発注時刻より後の情報を渡さない

`compute_preopen_equity_snapshot()`は、既存建玉の評価損益を前営業日終値のみで
計算する(当日のいずれのバーも参照しない)。`plan_order()`は、実際の約定時と
同一のスリッページモデルを使った想定ストップ約定価格・最大保有期間分の金利を
含めて株数を決定し、台帳の`planned_risk_jpy`をこのコスト込みの値とする。

同一寄付きの資金予約は、約定が確定した注文のみがrunning total(`open_notional`・
`total_planned_risk`)に加算されるため、却下された注文の予約が他の注文に
流用されることは構造的に発生しない(`engine.py`の逐次処理)。

### ④ execution_sim — 公式データに基づく約定

分割・併合の保有株数・取得原価・ストップ・目標価格の変換は、当日のバーに含まれる
公式AdjFactorが1.0でない場合にのみ、その場で正確に行う(`apply_official_split_adjustment`)。
価格ジャンプからの推測(旧`execution_model.detect_price_reset_ratio`)は使わない。
値幅制限による約定不能判定は、UL/LL公式フラグを優先し、フラグが無い場合のみ
既存の価格テーブル照合にフォールバックする。

### ⑤ portfolio_accounting — 会計恒等式・期末評価の修正

`verify_accounting_identity()`で、現金相当+未実現損益(手数料込み)== 時価評価
equityの恒等式を検査する。`compute_metrics_v91()`は、確定取引が0件でも常に
`equity_curve`の最終時価からリターンを算出する。

### ⑥ reporting — 16条件モンテカルロ・null許容

`run_monte_carlo_grid()`は、リスク率(0.5/1.0/1.5/2.0%)×暦期間(3/6/12/36か月)の
16条件を計算する(block_size=1/5で2回呼び、合計32セル)。暦期間は実際の取引頻度
(取引数÷バックテスト窓の実際の暦月数)から変換する。取引0件・暦月数算定不能・
推定取引数0件のいずれかに該当する条件は、確率を無理に算出せず`null`+`null_reason`
を返す。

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
