# FOURTH_AUDIT_MANIFEST.md — 第4回独立監査用パッケージ(Ver.9.1.2)

GROWTH EDGE Ver.9.1.2「GROWTH EDGE Ver.9.1.2 開発続行指示」(第3回独立監査の
判定を全面的に採用、`GROWTH_EDGE_V911_Third_Independent_Audit.md`・
`GROWTH_EDGE_V911_Claude_Code_Minimal_Fixes.md`・
`GROWTH_EDGE_V911_Audit_Evidence.zip`を正式な開発仕様とする指示)対応。

## 0. 基準点

- 検証ブランチ: `engine-rebuild-v912`(`engine-rebuild-v91`の確定コミット
  `48b109696518101e97aa77011f617fcb51f83eb7`から分岐。隔離checkout、原本
  キャッシュ・旧結果を保全)
- `main`・`growth-edge-v8`・`audit-fix-v9`・`engine-rebuild-v91`・Ver.7.5
  (ルート直下)は変更していない
- `execution_model.py`は本ラウンドでも不変(旧backtest.pyとの再現性を保つ
  ため、既存関数は一切変更せず、新規関数`round_price_down_conservative`の
  追加のみ)
- 本ラウンドの最終コミットSHA: `4dfaf5f`(本報告書群を含む直前コミット。
  本行の追記自体がさらに1コミットを要するため、実際にpushされる最終SHAは
  `git log --oneline -1`で都度確認すること)
- 今回の完了条件は「独立監査が要求した通常エンジンの経済的・時系列的・会計的な
  検収条件を満たすこと」であり、テスト件数や黒字戦略の数ではない(指示書8章)

## 1. 指摘ID→修正ファイル・関数→試験ID→修正前/後→未解決の対応表

| ID | 内容 | 修正ファイル・関数 | 試験 | 修正前 | 修正後 | 未解決 |
|---|---|---|---|---|---|---|
| P0-01 | UL/LL到達フラグの誤用 | `execution_sim.py::is_unfillable_sell/is_locked_up`(フラグ単独の棄却分岐を削除) | `test_engine_v912.py::UpperLowerLimitReachedFlagIsNotUnfillableInvariantTests`、`third_audit_probes.py`の`limit_up_flag`/`limit_down_flag`probe | O100/H150/L99/C100・UL=1で寄付100の買いを無条件棄却 | 終日一本値(O=H=L=C)パターンでのみ約定不能と判定。当probeは今回trade成立を確認 | ①板寄せ配分・特別気配等の約定順序そのものは断定不能(測定不能として扱う設計のまま、改善余地はP2) |
| P0-02 | 分割時の実在しない売却価格 | `execution_sim.py::resolve_intraday_exit`(`em.resolve_same_bar_exit`呼び出しから`prior_close`引数を除去)、`resolve_reserved_order_fill`(発注日当日分割のその場変換) | `test_engine_v912.py::SplitDayFictitiousPriceInvariantTests` | 前日終値(別スケール)基準のclampで699.30円等の架空売却 | 当日自身のhigh/lowへの安全網のみ。`execution_model.py`は無変更(既存の`prior_close=None`既定を利用) | なし(反例は解消を確認) |
| P0-03 | 企業行動分類・端株・停止中欠損 | `execution_sim.py::classify_corporate_action/apply_official_split_adjustment`、`data_provider.py::build_raw_bars_by_code` | `test_engine_v912.py::CorporateActionTypeAndFractionalShareInvariantTests` | ExRT未参照・端株をroundで消失・OHLC欠損行を丸ごと破棄 | ExRT公式値(1/2/3)を直接使用、floor+残存端数保存、OHLC欠損行もadj_factor/ExRTを保持 | 端株の金銭交付方法(現金交付等)は本人が証券会社規定を別途確認する前提。未対応の権利の正式処理は実装していない(測定不能のまま隔離) |
| P0-04 | 隔離建玉の経済的消失 | `engine.py`(`isolated_open_positions`の新設、frozen_open_positionsへの合算)、`portfolio_accounting.py::mark_to_market_equity` | `test_engine_v912.py::IsolatedPositionPreservesEconomicStateInvariantTests` | 隔離時に即時決済・NAV/枠が消える(合格例999,721→1,000,000) | 隔離時点の最終既知値で凍結、保有枠・予約リスクを占有し続け、window末尾でのみ確定 | `contains_isolated_positions=True`のrunはNAVに測定不能な不確実性を含むとして明示する設計のみ実装(正式run資格の自動停止ロジックは未実装、本人が結果を見て判断する運用) |
| P0-05 | 費用込みRR・金利・会計の統一 | `order_planner.py::plan_order`(列挙的探索)、`compute_preopen_equity_snapshot`(entry_commission減算)、`engine.py::compute_max_inter_session_gap_days` | `test_engine_v912.py::StrictCostInclusiveRiskRewardInvariantTests`、`third_audit_probes.py`の`rr_plan`/`holiday_risk`probe | RR=1.945674895(許容誤差で通過)、金利7/5近似で年末年始を過小評価、サイジング資産と会計MTMの費用不一致 | 許容誤差なしでRR>=min_risk_reward、実測最大営業日間ギャップ(年末年始等)から金利日数を算出、同じentry_commission減算をサイジングにも適用 | 呼値(最小刻み)の正式テーブルは未入手(jpx.co.jpが403、代替ソースも入手不能)。1円単位切り下げという保守的近似で代用(`execution_model.round_price_down_conservative`、常に厳しい方向のみの近似) |
| P0-06 | 指標の将来調整依存 | `data_provider.py::rebase_indicator_window_as_of`(生のadj_factor列のみで再構成)、`signal_engine.py::_recompute_point_in_time_stop` | `test_engine_v912.py::FutureAdjustedRoundingRegressionTests`、`third_audit_extra.py`の`future_adjusted_rounding`probe | raw stop98.0→98.005928854(将来1:4分割の丸め誤差) | factor1.0/0.25で stop=98.0・ATR=2.0に完全一致(drift解消) | パターン検出(スイング高安・コンソリデーション)自体は性能上の理由から従来通りグローバル調整済み系列を使う残存の近似(将来情報がシグナル「発火の有無」自体を変える可能性は理論上残るが、未定量化) |
| P0-07 | モンテカルロの時系列破壊 | `reporting.py::run_daily_block_bootstrap_grid`(16セル全てnull化)、旧実装は`_run_daily_block_bootstrap_grid_invalid_reference_only`へ改名保存 | `test_reporting_v91.py::DailyBlockBootstrapGridTests`(新oracle)・`InvalidReferenceOnlyBootstrapTests`(旧実装の証跡保全) | 実在しない日付遷移で価格ギャップ・企業行動二重適用・暦日逆行が発生 | 正式出力は16セル全てnull+`invalid_chronology_and_price_path_model`。再設計・再開は本ラウンドの範囲外(指示書4章) | 正式なモンテカルロ再設計そのものは未着手(指示書4章の方針どおり、意図的に先送り) |
| P0-08 | 正式結果の再現性・監査台帳 | `jquants_engine_v912_rerun.py`(`_build_input_entity_manifest`・`_build_effective_config_manifest`・per変種ledger保存・`result_content_sha256`/`run_envelope_sha256`の分離) | 本書5節 | 入力hashは進捗ログのみ、個別trades/equity_curve/予約/audit_logを保存せず | `/equities/bars/daily`全ファイルの個別SHA256・結合hash、実効RiskConfig/ExecutionConfig/変種params/依存packageのhash、変種×資金区分ごとの完全台帳(trades/unsettled/isolated/equity_curve/halts/audit_log)を`v91_audit_data_v912/ledgers/`へ保存 | B4cの旧「241,046円」は出典台帳が現存せず出典未確認・遡及検証不能のまま(本ラウンドで新たに「解消」したとは主張しない) |
| P0-09 | 戦略Aのバッチ処理 | 対象外(本ラウンドの範囲外) | — | — | — | 指示書3章「P0-09の戦略Aは別の検収工程として対応する」どおり、本ラウンドでは未対応。戦略Aの結果は正式な収益比較に含めない(不採用のまま) |

## 2. 元7反例・新規P0反例の再現結果

第3回独立監査添付の`third_audit_probes.py`・`third_audit_extra.py`
(反例スクリプト、改変せずそのまま使用)を基準SHA(`48b1096`)と本ラウンド
(`engine-rebuild-v912`)の両方に対して実行した。

- 元7反例(`check_seven.py`のassert条件、旧SHAの数値再現を含む): **7/7 PASS**
  (Ver.9.1.1でも合格していたが、本ラウンドの修正後も全件維持を確認)。
- 新規P0反例(`limit_up_flag`/`limit_down_flag`/`entry_split`/`isolation`/
  `classify_rights_05`/`fractional_consolidation`/`no_backfill`/`rr_plan`/
  `holiday_risk`/`holding_split_stop`/`duplicate_split`/
  `suspended_split_ingestion`/`future_adjusted_rounding`/`snapshot_vs_equity`/
  `interest_reserve_days`/`dd_count_last_day`/`boundary_gap`/
  `first_hit_vs_terminal`): 個別の確認結果は本書1節の表、および
  `tests/test_engine_v912.py`(新規14件、全件合格)に記録した。

反例スクリプトの出力そのもの(`probes912.json`・`extra912.json`)は
私用環境のみに保存し(スクラッチパッド、本リポジトリ・GitHubへは送らない)、
監査資料(`GROWTH_EDGE_V911_*`)自体もGitHubへアップロードしていない。

## 3. 既存回帰試験の状況

`python -m unittest discover -s tests` で **254件、0失敗・0エラー**
(既存240件+新規`tests/test_engine_v912.py`14件)。既存240件のうち、
P0-07の旧oracle変更に伴い2件(`test_reporting_v91.py`の
`DailyBlockBootstrapGridTests`)を新oracleへ変更し、旧実装はクラス名を変えて
証跡として別途保全した(本書1節のP0-07行、docstringに変更理由を記録)。

## 4. 独立会計・時点不変条件のログ

- 会計恒等式(`verify_accounting_identity`、隔離建玉を含む)の検査は
  `tests/test_engine_v91.py`の既存不変条件試験に引き続き含まれる。
- 事前意思の不変性(①②)・経済的企業行動の不変性(③④、本ラウンドでP0-02/03を
  強化)・会計(⑤、P0-04/05で強化)の各不変条件は、`tests/test_engine_v91.py`
  (既存16件)+`tests/test_engine_v912.py`(新規14件)で回帰試験化した。

## 5. 入力実体manifest・実効設定・依存・seed・clean完全SHA・結果hash

`jquants_engine_v912_rerun.py`の出力(`v91_audit_data_v912/
backtest_v912_results.json`、非公開・`.gitignore`済み)に記録:

- `input_entity_manifest`: `/equities/bars/daily`の実際に読んだキャッシュ
  ファイル全件のパス・SHA256・件数・取得版(`fetched_at`)、および
  `combined_content_sha256`(いずれか1ファイルの価格値を1つ変更すれば
  必ず変化する結合hash)。
- `effective_config_sha256`(変種・資金区分ごと): 実効RiskConfig・
  ExecutionConfig・戦略params・holding・DD policy・モンテカルロseed・
  依存package版(PyYAML/python-dateutil/holidays)を含む正規化JSONのSHA256。
- `git_sha`・`git_is_dirty`・`git_diff_sha256`・`run_mode`
  (`formal_clean_sha`/`exploratory_dirty_allowed`): `--formal`指定時、
  dirtyならhard failする(`jquants_engine_v912_rerun.py::main`)。
- `result_content_sha256`(実行日時・OSパス・platform文字列等を除いた
  計算結果のみのhash)と`run_envelope_sha256`(全体)を区別。clean SHAでの
  2回実行で`result_content_sha256`が一致することを別途確認する(本書6節)。

実際の値(`--formal`実行結果、確定コミット`f95b994`上で2回連続実行して
一致を確認したもの):

```
run_mode: formal_clean_sha
git_sha: f95b994bf94d318696502151b1f20c17602bcd7b
input_entity_manifest.file_count: 487
input_entity_manifest.combined_content_sha256: f3bc76792beb206736fe6882dcd232ae4497923ccc757a508a1d839ee4f59b43
result_content_sha256: 0e63206d93a454ade771ceb600b67a8c475da67d093432f5c0b8562e593cf8e9
run_envelope_sha256(1回目): 067ad56596d5509afd233e7b995a2c513eab844f06fd766ce1c05aa25bc52a37
run_envelope_sha256(2回目): b9fb95a8135aaf1d5388d3c867dc0b509be1f61104b8c0e214566d25547cbed5
```

## 6. clean SHA再実行による計算hash一致の確認

同一コミット(`f95b994`、clean)上で`jquants_engine_v912_rerun.py --formal`を
2回連続実行した。`run_envelope_sha256`は実行日時が異なるため両者で異なるが、
`result_content_sha256`(実行日時・OSパス等を除いた計算結果のみのhash)は
**両回とも`0e63206d93a454ade771ceb600b67a8c475da67d093432f5c0b8562e593cf8e9`
で完全一致**した。同一入力・同一コードでの再実行による計算結果の再現性を確認
した。

## 7. 現物・信用別8変種の再計算結果

対象: daily dates 487日(2024-09-13〜2026-09-14)、common stock候補4,742
コード(正式基準、`dd_release_policy="none"`、valuation厳密定義)。
`v91_audit_data_v912/backtest_v912_results.json`の`cash_variants`/
`margin_variants`より:

| 変種 | 現物n/PF/RR/DD%/ret% | 信用n/PF/RR/DD%/ret% |
|---|---|---|
| B1(20日高値ブレイク) | 18 / 0.254 / 0.508 / 11.40 / -10.13 | 18 / 0.271 / 0.542 / 10.33 / -9.08 |
| B2(60日高値ブレイク) | 18 / 0.333 / 0.667 / 10.31 / -9.05 | 20 / 0.299 / 0.699 / 10.40 / -10.40 |
| B3(52週高値ブレイク・基準) | 14 / 0.156 / 0.572 / 10.54 / -8.92 | 12 / 0.145 / 0.724 / 11.31 / -8.10 |
| B4(VCP・52週) | 6 / 1.616 / 3.232 / 2.16 / +1.38 | 6 / 1.597 / 3.194 / 2.18 / +1.34 |
| B4c(VCP+20日高値) | 24 / 1.283 / 1.796 / 6.28 / +4.27 | 25 / 1.274 / 1.911 / 6.33 / +4.14 |
| B6(120日高値ブレイク) | 28 / 0.389 / 0.821 / 11.02 / -11.02 | 29 / 0.385 / 0.855 / 11.06 / -11.06 |
| B7(年初来高値ブレイク) | 26 / 0.409 / 0.920 / 10.04 / -10.04 | 27 / 0.402 / 0.956 / 10.20 / -10.20 |
| B8(カップウィズハンドル・52週) | 0 / null / null / 0.00 / 0.00 | 0 / null / null / 0.00 / 0.00 |

全変種・両資金区分で、PF≥1.5かつ実現RR≥2かつ最大DD≤10%かつ取引数≥300を
同時に満たすものは無い(採用基準は変更していない)。B4は点推定でPF・RR・DDの
3条件を満たすが取引数が6件(現物)/6件(信用)と極小であり、Ver.9.1.1時点
(n=9)よりもさらに少ない(本ラウンドのP0-05修正[費用込みRRの許容誤差撤廃]に
より、一部注文が`worst_case_cost_inclusive_rr_below_minimum_after_search`で
不成立となったため)。B4cはRR≥2(信用のみ1.911、現物1.796)に近いがPF<1.5。
いずれも標本数不足のため正式な優位性の証明には使えない(第3回独立監査第7節)。
isolated_trade_count・unsettled_trade_countは全変種・両資金区分で0件
(実データ上で企業行動種別不明な変更日に遭遇した開放建玉は無かった)。
dd_halt_trigger_countは1(B1/B2/B3/B6/B7、両資金区分)、0(B4/B4c/B8)。

## 8. B4cの台帳整合

本ラウンドの新台帳(`v91_audit_data_v912/ledgers/B4c_*.json`)から導出
(`jquants_engine_v912_rerun.py::_run_one_variant`の`b4c_ledger_derived_summary`):

| 資金区分 | gross_profit | gross_loss | net_pnl | final MTM equity | n |
|---|---:|---:|---:|---:|---:|
| 現物 | 193,394.797円 | 150,721.478円 | 42,673.320円 | 1,042,673.320円 | 24 |
| 信用 | 192,603.135円 | 151,160.638円 | 41,442.497円 | 1,041,442.497円 | 25 |

旧第2回監査が引用した「241,046円」(n=25、PF1.172)は、対応する生の個別取引
ログが本リポジトリ・キャッシュ履歴のいずれにも現存しないため、
**出典未確認・遡及検証不能(現時点)**のままとする。新台帳の内部整合は
旧矛盾の解消を意味しない(第3回独立監査第7節の指摘どおり)。

## 9. A2/Cの研究準備

本ラウンドの範囲外(指示書7章「A2・Cは追加課金なしの準備を並行」はP0修正と
抱き合わせない)。`A2_PREREGISTRATION.md`・`C_PREREGISTRATION.md`は
Ver.9.1.1時点のまま変更していない。第2回独立監査報告書5節への仕様適合
(A2の初動・押し目・執行条件、Cのシグナル・対応表条件)は未着手であり、
別の検収工程として扱う。

## 10. 成果物一覧(本ラウンドで新設・更新)

**新設**: `FOURTH_AUDIT_MANIFEST.md`(本書)・`tests/test_engine_v912.py`・
`jquants_engine_v912_rerun.py`

**更新(内容を変更)**: `growth_edge/engine_v91/`(data_provider.py・engine.py・
execution_sim.py・order_planner.py・portfolio_accounting.py・reporting.py・
signal_engine.py)・`execution_model.py`(新規関数1個追加のみ、既存関数は
無変更)・`tests/test_engine_v91.py`(ExRT対応のfixture更新)・
`tests/test_reporting_v91.py`(P0-07新oracle)・`DECISION_LOG.md`・
`PROJECT_HANDOVER.md`・`NEXT_ACTIONS.md`

**非公開(`.gitignore`で除外、ローカルのみ)**: `v91_audit_data_v912/`
(ledgers/含む)、`cache/`(ジャンクション先、読み取り専用)

## 11. 再現コマンド

```
cd growth_edge
python -m unittest discover -s tests
python jquants_engine_v912_rerun.py --formal
```

## 12. 未解決事項

- JPXの正式な呼値(最小刻み)テーブルを未入手(P0-05、ネットワーク遮断環境で
  jpx.co.jpが403、代替ソースも入手不能)。1円単位切り下げの保守的近似で代用。
- パターン検出(スイング高安・コンソリデーション)自体は性能上の理由から
  グローバル調整済み系列を使う残存の近似(P0-06、ストップ/ATR自体は点時点で
  再構成済み)。
- モンテカルロの正式な再設計(P0-07)、戦略Aのバッチ処理修正(P0-09)、
  P1項目(依存調整済みCI・valuation境界1,153行の個別再検証・多重比較補正等)は
  本ラウンドの範囲外として明示的に未着手。
- 現物/信用の実際の口座区分・手数料・金利起算日はSBI証券規定の本人確認が
  必要(P2、本人環境でのみ再現可能)。

## 13. 次回独立監査への引き継ぎ

第3回独立監査第9節の順序どおり、次回監査はまずBの連続時系列エンジン
(本ラウンドのP0修正)を対象とする。MC・A・現物/信用等の未承認スコープは
分けて表示する。**Bが承認されてもCは自動承認しない**(第3回独立監査報告書)。
