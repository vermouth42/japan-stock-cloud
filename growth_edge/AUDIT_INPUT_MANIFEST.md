# AUDIT_INPUT_MANIFEST.md — Ver.8.8再現のための監査用データ整理(Ver.8.9、2026-12-07)

指示書「Ver.8.8（f4d927e）を独立監査の基準として固定する」「1. Ver.8.8の再現に
必要なコード、設定、データ期間、取引明細、資産推移、シグナル履歴、除外理由を
整理する」「3. 学習期間、ウォームアップ期間、未使用検証期間を明示する」への回答。

**本ドキュメント自体は公開リポジトリにコミットする。個別取引明細・シグナル履歴
そのものは`audit_data/`(Git管理対象外、`.gitignore`で除外済み)に出力済みであり、
本ドキュメントはそのローカルファイルへの参照のみを含む(内容を埋め込まない)。**

## 0. 基準コミット

- **基準コミット: `f4d927e`**(「GROWTH EDGE Ver.8.8完結: 戦略Aの財務サマリー
  取得完了・全市場実行・不採用判定」)。
- `git log --oneline growth-edge-v8`で確認した通り、`f4d927e`は本ラウンド開始時点の
  `growth-edge-v8`ブランチのHEADと一致する(それ以降、戦略A・Bのロジック・設定
  ファイルへの変更は行っていない)。
- 本ラウンド(Ver.8.9)で新規に追加したのは、既存ロジックを呼び出すだけの監査用
  出力スクリプト(`audit_export_b3.py`)とドキュメントのみであり、`breakout.py`・
  `backtest.py`・`risk_manager.py`・`jquants_backtest_build.py`・`config.yaml`の
  内容は`f4d927e`から一切変更していない。

## 1. 再現コマンド

```
cd growth_edge
# (1) J-Quantsからの生データ取得(既取得済みなら全てキャッシュヒットでスキップされる)
python jquants_bulk_fetch_v88.py
# (2) B3バックテストの再現 + 監査用データのローカル出力
python audit_export_b3.py
```

`audit_export_b3.py`は`jquants_backtest_build.py`の`main()`と全く同じ手順
(①`load_progress_dates()`で進捗ログから取得済み日付を復元 → ②`build_bars_by_code()`
で日足を銘柄別に再構成 → ③普通株式のみに限定(`security_codes.is_common_stock_suffix`)
→ ④`build_growth_membership_by_snapshot()`で週次masterから点時点の市場区分を復元 →
⑤`breakout.detect_breakout_signals(breakout_lookback=252)`でシグナル検出 →
⑥時価総額50-300億円・グロース市場の点時点フィルタ → ⑦`backtest.run_backtest()`)
を呼び出すのみで、判定ロジックを一切変更していない。

## 2. 設定(config.yaml、変更なし)

バックテストが依拠する設定値(`config.yaml`より抜粋、Ver.8.0から数値変更なし):

| 項目 | 値 |
|---|---|
| 時価総額バンド | 50億円〜300億円(`market_cap_min_jpy`/`market_cap_max_jpy`) |
| 初期資金 | 100万円(`capital.initial_jpy`) |
| 1トレード許容リスク | 2.0%(`risk_per_trade_pct`) |
| 最大同時保有 | 2(`max_concurrent_positions`) |
| 最大ドローダウン停止 | 10.0%(`max_drawdown_stop_pct`) |
| 信用取引の実効倍率 | 3.3倍(margin_multiple、暫定値。NEXT_ACTIONS.md項目11) |
| 戦略B相対出来高下限 | 2.0倍 |
| 戦略B移動平均期間 | 20・100・200日 |
| 戦略B3ブレイクアウト参照期間 | 252営業日(52週高値、`breakout_lookback=252`) |

## 3. データ期間(全て実測、`audit_data/b3_audit_summary.json`と一致)

| データ種別 | 範囲 | 件数 | 備考 |
|---|---|---|---|
| 日足(全市場、date単位一括取得) | 2024-09-13 〜 2026-09-14 | 487営業日 | `candidate_codes_used`=4,639銘柄(普通株式フィルタ前の取得対象コード数) |
| 週次masterスナップショット | 2024-09-13 〜 2026-09-14 | **117件(重複排除後)** | 4章で詳細 |
| 財務サマリー(fins/summary、date単位) | 2024-09-17 〜 2026-09-14 | 486取引日 | 戦略A用(本ラウンドでは再検証していない) |

普通株式フィルタ(`security_codes.is_common_stock_suffix`)適用後のシグナル生成
対象銘柄数は`audit_data/b3_signal_history.csv`に銘柄別で記録済み。

## 4. 週次masterの重複日付・取得期間・月次混在の確認(指示書4章への回答)

進捗ログ(`cache/jquants_bulk_fetch_progress.jsonl`)を直接集計した結果:

- `kind=="master"`のログ行は**132行**存在するが、**一意な日付は117件**。
  14個の日付(例: 2026-03-02、2025-11-04、2024-12-02等)が2回ログされている。
- 重複行を実際に比較した結果、**同一日付の重複行は`rows`(取得件数)も完全に
  一致しており(例: 2026-03-02は2回とも`rows: 4439`)、データ内容の不整合は無い**。
  これは複数回に分けて`jquants_bulk_fetch_v88.py`を再実行した際に、既取得済みの
  日付がキャッシュヒットで再度「ok」としてログに追記された結果であり、取得データ
  自体の矛盾や二重取得ではない。
- バックテスト本体が使う`jquants_backtest_build.load_progress_dates()`は
  `{l["date"] for l in lines if ...}`という**集合(set)で読み込むため、重複行は
  自動的に1件に畳み込まれる**。実際に`audit_export_b3.py`の出力
  (`master_snapshots_used: 117`)はこの重複排除後の件数であり、**117件という
  指示書記載の数値は、重複を含まない正しい件数であることを確認した**。
- 日足データ側でも同様の現象を確認した: `kind`未設定(日足取得ログ)は978行存在
  するが一意な日付は487件。重複行は全て`cache_hit: true`(新規API呼び出しなしの
  再ログ)であり、`rows`件数も一致している。財務サマリー(`fins_summary_by_date`)
  も489行/486一意日付で同様のパターン。
- **月次キャッシュとの混在**: `jquants_bulk_fetch.py`は`month_start_trading_days()`
  と`week_start_trading_days()`の両方を提供するが、Ver.8.8以降の`master`取得は
  週次関数のみで駆動している。進捗ログの`kind`フィールドには`"master"`
  (週次master、または初回の月初日)・`"fins_summary"`(廃止済み、銘柄単位の旧方式)・
  `"fins_summary_by_date"`(date単位の現行方式)の3種類のみが存在し、「月次master」
  という別種別のログは存在しない(Ver.8.7時点の月次運用からの移行時に、月次専用の
  ログ種別は使われていなかった)。したがって「週次masterと月次キャッシュの混在」
  という問題は、ログ上は確認されなかった。
- **指示書の「117件」という前提は正しいが、進捗ログ自体には(API呼び出しを伴わない)
  重複エントリが存在する点を監査人に開示する。** この重複はバックテスト結果には
  影響しないが、ログの可読性のためには`load_progress_dates()`書き込み側でも
  重複を排除する改善の余地がある(Ver.8.9では戦略ロジック凍結のため未対応。
  NEXT_ACTIONS.mdに記録)。

## 5. ウォームアップ期間・学習期間・未使用検証期間の明示(指示書3章への回答)

**ウォームアップ期間**:
- 戦略B3は52週高値ブレイクアウト(`breakout_lookback=252`営業日)とMA200を使うため、
  どの銘柄についても**最初の252営業日(2024-09-13〜2025-09-26)はシグナルが
  原理的に生成できないウォームアップ期間**である(`breakout.detect_breakout_signals`
  が`breakout_lookback`本未満のヒストリーではシグナルを返さない)。
- 実際に生成された最初のシグナルは期間の後半に集中しており、実現した51取引の
  年別内訳(`audit_data/b3_audit_summary.json`の`by_year`)は**2025年18件・2026年
  33件のみで、2024年の取引は0件**。これはウォームアップ期間の存在と整合する
  (捏造でも偶然でもなく、ロジック上必然の結果)。
- 実質的な「シグナル生成可能期間」は2025-09-29〜2026-09-14(約12か月弱)であり、
  見かけ上の全期間487営業日(約2年)のうち、**最初の約252営業日(約1年)は
  シグナルが出ない区間として全体日数に含まれている**点を監査人は認識すべきである。

**学習期間・未使用検証期間(重要な開示)**:
- **本ラウンドのJ-Quants実データによるB3バックテストは、静的な学習期間/検証期間の
  分割を行っていない。** 利用可能な全期間(ウォームアップ後の実質約12か月)を
  単一の連続run(`backtest.run_backtest`を1回だけ実行)として使い、パラメータ
  (`breakout_lookback=252`・`relative_volume_min=2.0`・`ma_periods=(20,100,200)`等)の
  選定後に再実行して結果を見てから調整する、という操作は行っていない
  (Ver.8.9指示書の「監査結果が出るまで条件変更を行わない」制約の遵守そのもの)。
- これは、DECISION_LOG.md D19「静的な学習/ホールドアウト分割を正式な検証方法として
  使い続けることをやめた」という既存の方針転換(Ver.8.1〜8.3)の延長であり、
  代わりに`walk_forward.py`による3か月ロールのウォークフォワード検証を**同じ
  全期間の中で**実施している(別に確保された未使用の検証専用期間ではない)。
- **したがって「未使用検証期間」は存在しない**。全487営業日のうち、約252営業日が
  ウォームアップ、残り約235営業日がシグナル生成とウォークフォワード検証の両方に
  使われている。これは取引数(51件)が採用基準の目標(300件)に遠く及ばない
  一因でもある(STRATEGY_B_REPORT.md・BACKTEST_V88_REPORT.md既報)。
- 監査人への申し送り: 完全に独立した「見たことのないホールドアウト期間」での
  検証が必要と判断される場合、現状のデータ期間(2024-09-13〜2026-09-14)では
  確保できておらず、J-Quantsの無料プランのローリングウィンドウが前進し
  データが蓄積された後、将来期間を新たな未使用検証期間として確保する必要がある
  (6章のDATA_EXTENSION_PLAN.mdで扱う)。

## 6. 取引明細・資産推移・シグナル履歴・除外理由(ローカル専用ファイルへの参照)

以下はすべて`audit_data/`(Git管理対象外)に出力済み。公開リポジトリには
ファイル内容を含めず、本ドキュメントでファイル構成とフィールド定義のみを示す。

| ファイル | 内容 | 件数/サイズ |
|---|---|---|
| `audit_data/b3_signal_history.csv` | 全raw signal(date, code, entry_price, stop_price, relative_volume, consolidation_range_pct, atr_at_entry, **eligibility**)。`eligibility`列は除外理由(`not_growth_segment_at_signal_date`/`market_cap_unavailable_or_stale`/`market_cap_below_50oku`/`market_cap_above_300oku`/`eligible`) | 3,890行 |
| `audit_data/b3_trades_detail.csv` | 実現51取引の明細(code, signal_date, entry_date, entry_price, stop_price, target_price, shares, planned_risk_jpy, exit_date, exit_price, exit_reason, holding_sessions, pnl_jpy, r_multiple, fees_jpy, atr_at_entry) | 51行 |
| `audit_data/b3_equity_curve.csv` | 日次の資産推移(date, equity_jpy, mark_to_market_equity_jpy, open_positions) | 487行 |
| `audit_data/b3_halts.json` | 最大ドローダウン停止等の取引停止ログ | - |
| `audit_data/b3_audit_summary.json` | 再現に必要な全メタデータ(本章1〜3の数値の出典) | - |

### 除外理由の内訳(`signal_eligibility_breakdown`、`audit_export_b3.py`実行結果)

| 除外理由 | 件数 |
|---|---|
| `not_growth_segment_at_signal_date`(シグナル日時点でグロース市場に属していない) | 3,731 |
| `market_cap_below_50oku`(時価総額50億円未満) | 27 |
| `market_cap_above_300oku`(時価総額300億円超) | 21 |
| `eligible`(全フィルタを通過) | 111 |
| **raw signal合計** | **3,890** |

111件の適格シグナルに対し、資金管理(最大同時保有2・最大DD停止等)の結果、
実現した取引は51件(`backtest.run_backtest`の約定ロジックによる絞り込み。
シグナル→取引の差59件は、同時保有枠の競合・DD停止による新規停止・既存
ポジションとの重複銘柄排除等による。個別の内訳は`b3_signal_history.csv`と
`b3_trades_detail.csv`を突き合わせれば再構成可能)。

### 再現性の検証(ドリフトが無いことの確認)

`audit_export_b3.py`実行結果は、Ver.8.8で既報(STRATEGY_B_REPORT.md・
BACKTEST_V88_REPORT.md)の数値と完全一致した:

```
trade_count: 51
raw_signals: 3890
eligible_signals: 111
PF (profit_factor): 1.7592732550521997
win_rate_pct: 43.137...
realized_risk_reward: 2.3190...
max_drawdown_pct: 9.9804...
```

これにより、本監査用データ出力作業自体がVer.8.8の結果に一切の変更を加えていない
ことを確認した。

## 7. Pine Script(TradingView監視指標)とPython版B3の整合性確認(指示書10章への回答)

`pine/GrowthEdge_Breakout_v8.pine`(Ver.8.0から存在する監視用インジケーター)と
`breakout.py`の`detect_breakout_signals`(B3既定パラメータ: `breakout_lookback=252`、
`ma_periods=(20,100,200)`、`relative_volume_min=2.0`、`wick_ratio_threshold=0.4`)を
行単位で比較した。

**一致している点**: ブレイクアウト判定(52週高値の99.9%以上)・MA20>MA100>MA200の
トレンド整合・上ヒゲ比率による否定条件は、PineとPythonで完全に同一の条件式。

**不一致1(相対出来高の算出基準)**: Pine
(`relVol = volume / ta.sma(volume, 25)`)は**当日の出来高を25日平均の計算に含める**。
Python(`technicals.relative_volume`)は`window = volumes[i-lookback:i]`であり、
**当日を含まない直近lookback営業日の平均**を使う(docstringにも明記)。両者は
異なる計算結果を返す可能性がある。

**不一致2(コンソリデーション/値幅フィルタの欠落)**: Pythonの
`detect_breakout_signals`は`consolidation_lookback=60`・
`consolidation_max_range_pct=35%`という追加の値幅収縮フィルタを適用するが、
**Pine Scriptには対応する条件が存在しない**。

**ストップ・目標値管理はPythonのみに存在する**が、これはPineが監視・アラート用途に
限定されたインジケーター(スクリプト冒頭のコメントで明記)であり、フルストラテジー
ではないため、不一致としては扱わない。

**本ラウンドでの対応**: 指示書「監査結果が出るまでは、戦略A・Bのパラメータ変更や
バックテスト結果に合わせた条件変更を行わない」に従い、**上記2件の不一致は発見した
だけで修正していない**。TradingView上でPine Scriptを使った監視・アラートと、
Python版バックテストの結果は、現状この2点について厳密には一致しない可能性がある
ことを監査人に申し送る。修正は独立監査の結果を受け取ってから判断する。

## 8. 公開範囲の確認

- 本ドキュメント(集計結果・メタデータのみ)は公開リポジトリにコミットする。
- `audit_data/`配下の個別取引明細・シグナル履歴そのものは`.gitignore`で除外済み、
  ローカル専用。
- APIキー・ライセンス制限データは本ドキュメント・`audit_data/`のいずれにも含めていない。
