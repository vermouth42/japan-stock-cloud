# SECOND_AUDIT_MANIFEST.md — 第2回独立監査用パッケージ(2026-12-08)

「GROWTH EDGE Ver.9.0 最終修正・第2回独立監査準備指示」6章への回答。第2回独立監査が
最短距離で判断できるよう、第1回監査以降の全指摘・修正・検証状況を一覧化する。

## 0. 基準点

- **ブランチ**: `audit-fix-v9`(隔離作業ツリー`../growth-edge-v8-audit-fix/`)
- **本マニフェスト作成時点の直前コミット**: `3ca5c05`(「第2回独立監査準備4章: データ
  取得・完全性の確認」)
- **第1回独立監査の基準コミット**: `f4d927e`(Ver.8.8完結時点、`growth-edge-v8`)
- `growth-edge-v8`・`main`・Ver.7.5への変更は一切無い(全作業は`audit-fix-v9`
  ブランチ内、隔離ワークツリーで実施)。

## 1. 第1回独立監査の全指摘事項と対応状況

| # | 指摘事項(第1回独立監査) | 対応 | 詳細 |
|---|---|---|---|
| P0-1/P0-2 | 寄付き発注時の先読み(当日始値を数量決定に使用) | 修正済み・検証済み | AUDIT_FIX_REPORT.md、`backtest.py`数量決定を`planning_price`(前日終値)基準に変更 |
| P0-3 | 期末未決済建玉を確定損益(trades)に混入 | 修正済み・検証済み | AUDIT_FIX_REPORT.md、`backtest.py:213 _mark_unsettled`で分離 |
| P1-1 | 最大DD停止と満席の混同 | 修正済み・検証済み(訂正履歴あり) | RISK_STATE_AUDIT_REPORT.md・BUG_IMPACT_DECOMPOSITION_REPORT.md。満席分離単独の効果はB1/B2/B6/B7でゼロと後に訂正 |
| P1-2 | 最大DD停止に解除条件が存在しない(永久停止) | 修正済み・検証済み | DD_POLICY_COMPARISON_REPORT.md、「自動解除なし」を正式基準、クールダウン5/10/20営業日・DD停止なしは研究用途専用の5方式比較 |
| 追加指示 | 寄付き発注のコスト込みリスク予算・買付上限価格・同一寄付き決済資金の分離 | 修正済み・検証済み | EXECUTION_RISK_VALIDATION_REPORT.md |
| 独立監査追加 | 株式分割・併合の公式調整係数(AdjFactor)移行 | 修正済み・検証済み | `jquants_backtest_build.py:106 build_bars_by_code`、実データ2:1分割で確認 |
| 独立監査追加 | 信用余力(margin_multiple)の精緻化 | 修正済み・検証済み(第2回で31%に再訂正) | 下記2章・DECISION_LOG.md D82 |
| 独立監査追加 | valuation MktCap移行(bars/daily提供終了2026-12-28対応) | 修正済み・検証済み | `jquants_backtest_build.py:72 build_market_cap_by_code_from_valuation` |
| 独立監査追加 | ページネーション(pagination_key)対応 | 修正済み・検証済み | `jquants_client.py`、既存キャッシュ1175ファイル走査で欠落ゼロ確認 |
| 独立監査追加 | 日次ユニバース(週次→日次)移行 | 修正済み・検証済み | 488件取得完了、単独効果はゼロと確認 |
| 独立監査追加 | Pine Script/Python不一致(相対出来高・コンソリデーションフィルタ) | 修正済み・未検証 | Pine側修正済み、TradingView動作確認は本人環境のみ可能 |
| 独立監査追加 | 戦略Aの財務比較期間 | **第1回では不具合未確認→第2回で実際に不具合と確認・修正** | 下記3章・DECISION_LOG.md D76→D79 |
| 独立監査追加 | 統計再検証(信頼区間・ブートストラップ・モンテカルロ・利益集中度) | 修正済み・検証済み | STATISTICAL_VALIDATION_REPORT.md |

**全ての詳細・反例・回帰テストはAUDIT_FIX_REPORT.md「監査項目の最終分類」節
(17項目)を参照。本マニフェストはそれを重複せず、第2回指示固有の内容にのみ
詳細を記す。**

## 2. 第2回独立監査準備指示への対応(ファイル・関数・行番号)

### 2.1 SBI証券の信用余力計算の訂正(1章)

| 項目 | 修正前 | 修正後 | ファイル:関数・行 |
|---|---|---|---|
| 新規建保証金率 | 30%(複数証券会社の説明に基づく推定) | **31%**(SBI証券公式ページ、確認日2026-12-08) | `risk_manager.py:RiskConfig.margin_multiple`(既定値`1/0.31`) |
| 評価損益の信用余力への反映 | 評価損益を対称に加算(益も加算) | **評価益はゼロとして扱う(損のみ反映)** | `backtest.py:372 margin_buying_power_base = base_equity_for_sizing + min(unrealized_at_open, 0.0)` |
| allow_margin=Falseの扱い | margin_multipleが常に適用される(バグ) | **倍率1.0(現物)を使う** | `backtest.py:500 effective_margin_multiple = risk_cfg.margin_multiple if risk_cfg.allow_margin else 1.0` |
| 最低委託保証金・単一注文上限 | 無し | **30万円の最低保証金・1億円の単一注文上限を追加** | `backtest.py:505-519`、`risk_manager.py:RiskConfig.margin_minimum_deposit_jpy`/`margin_max_single_order_jpy` |

**反例**: `tests/test_backtest.py::MarginCapacityAccuracyTests`
(`test_allow_margin_false_uses_multiplier_1_regardless_of_margin_multiple`・
`test_unrealized_gain_on_open_position_does_not_expand_margin_capacity`・
`test_rejects_entry_breaching_minimum_margin_deposit_floor`・
`test_rejects_single_order_exceeding_margin_max_single_order_cap`)。

**信用口座区分が不明な場合の扱い**: `allow_margin=True`(通常信用、倍率1/0.31)と
`allow_margin=False`(現物相当。「はじめて信用」も倍率100%=実質現物と同義)の
両方を個別に実行可能な設計とし、どちらが利用可能かは断定しない(指示書の明示的
制約)。8変種の最終再検証(下記5章)は両方で実行した結果を報告する。

### 2.2 株式分割・併合処理の追加監査(2章)

SPLIT_ADJUSTMENT_AUDIT_REPORT.md(新設)に9項目全ての回答を記載。新規コード変更は
無く、`tests/test_backtest.py::SplitAdjustmentLookaheadTests`
(`test_future_split_rescaling_does_not_change_exit_reason_or_pnl`)を追加して
既存設計の妥当性を直接検証した。

### 2.3 戦略Aの財務期間比較の修正(3章)

| 項目 | 修正前 | 修正後 | ファイル:関数・行 |
|---|---|---|---|
| 期間一致 | 1Q/2Q/3Q累計実績をFY予想(FNP)と比較 | **FY実績はFY予想、2Q累計実績はFNP2Q(ある場合)とのみ比較。1Q/3Qは常にデータ不足としてNone** | `strategy_a_fundamentals.py:101 build_earnings_events` |
| 予想の遡り方 | 直前1行のみ参照 | **同一CurFYEnを遡って最後の有効なFNP/FNP2Qを使う** | 同上、`forecast_np_prior`/`forecast_np_2q_prior`算出部 |
| 訂正開示 | 区別なし(同一対象期間の複数開示を別イベントとして扱う) | **`is_correction`で識別、前年同期比・加速度判定の基準・価格反応の主要集計から除外** | 同上、`is_correction_flags`・`jquants_strategy_a_build.py:_period_breakdown` |
| 会計基準・連結範囲 | 区別なし | **RetroRst/SigChgInCがtrueの場合は前年同期比を計算しない** | `strategy_a_fundamentals.py`、`yoy_excluded_reason` |

**反例**: `tests/test_strategy_a_fundamentals.py`
(`GuidanceSurpriseTests`・`YoyGrowthTests`・`ActualDisclosureAndCorrectionTests`、
計10件追加)。再検証は既存キャッシュのみで実施(`jq.CACHE_ONLY_MODE=True`、
ネット取得なし)。結論(戦略A不採用)は変わらない。最終結果は
`jquants_strategy_a_results.json`・STRATEGY_A_REPORT.md参照。

### 2.4 データ取得・完全性の確認(4章)

DATA_COMPLETENESS_RECONCILIATION.md(新設)参照。487/488/490の差異の説明、
全データ源の開始日・終了日・件数の一覧、valuation未取得日とbars/daily未取得日の
重複が無いことの確認、共有ジャンクションへの影響無しの確認を含む。

### 2.5 統計的再検証(5章)

下記5章参照。

## 3. 最終バックテストのrun_id・入力・設定・コードのハッシュ

再検証は`audit_v9_dd_and_bug_decomposition.py`(9設定×8変種)・
`audit_v9_statistical_validation.py`(統計的検証、8変種)を、本マニフェスト作成
直前のコミット(`git_sha`は各JSON出力内に記録、dirty検出付き)で実行した。
出力: `v9_audit_data/bug_impact_decomposition_v9.json`・
`v9_audit_data/statistical_validation_v9.json`(いずれもローカル専用、
`.gitignore`で除外。個別取引明細に近いため公開リポジトリには集計結果
[各*_REPORT.md]のみを置く)。

## 4. 再現コマンド

```
cd growth_edge
# 全テスト(216件)
python -m unittest discover -s tests
# 戦略Aの再検証(既存キャッシュのみ、ネット取得なし)
python jquants_strategy_a_build.py
# 8変種×9設定の分解測定(既存キャッシュのみ)
python audit_v9_dd_and_bug_decomposition.py
# 統計的検証(信頼区間・モンテカルロ・利益集中度、既存キャッシュのみ)
python audit_v9_statistical_validation.py
```

いずれも`jq.CACHE_ONLY_MODE = True`をスクリプト内で明示的に設定しており、
ネットワークアクセスは発生しない(キャッシュ未存在時は`CacheOnlyMiss`で即時
停止する)。

## 5. 全成果物の一覧(本ラウンドで新設・更新した主要ファイル)

**新設**:
- `SECOND_AUDIT_MANIFEST.md`(本書)
- `SPLIT_ADJUSTMENT_AUDIT_REPORT.md`
- `DATA_COMPLETENESS_RECONCILIATION.md`

**本ラウンドで更新**:
- `AUDIT_FIX_REPORT.md`(監査項目の最終分類を更新)
- `STRATEGY_A_REPORT.md`(財務期間比較修正後の最終検証結果)
- `risk_manager.py`・`backtest.py`(信用余力計算の訂正)
- `strategy_a_fundamentals.py`・`jquants_strategy_a_build.py`(財務期間比較の修正)
- `tests/test_backtest.py`・`tests/test_risk_manager.py`・
  `tests/test_strategy_a_fundamentals.py`(回帰テスト、計18件追加)
- `PROJECT_HANDOVER.md`・`NEXT_ACTIONS.md`・`DECISION_LOG.md`(D79〜D82)
- `BUG_IMPACT_DECOMPOSITION_REPORT.md`・`DD_POLICY_COMPARISON_REPORT.md`・
  `BACKTEST_V90_REPORT.md`・`STRATEGY_BEFORE_AFTER_COMPARISON.md`・
  `STATISTICAL_VALIDATION_REPORT.md`・`DATA_REQUIREMENTS_MATRIX.md`
  (信用余力・戦略A修正を反映した最終数値、487/488の誤記訂正)

**既存のまま(Ver.8.8時点、監査証跡として保持)**:
- `STRATEGY_B_REPORT.md`・`STRATEGY_C_REPORT.md`・`BACKTEST_V88_REPORT.md`

## 6. 未解決事項・データ不足事項(第2回時点)

| # | 事項 | 状態 |
|---|---|---|
| 1 | 当時の実株数・売買単位との厳密な一致(分割調整済み空間でのロット丸め誤差) | 既知の限界、定量的な上限は未検証(SPLIT_ADJUSTMENT_AUDIT_REPORT.md) |
| 2 | 信用取引の維持率・margin call機構のモデル化 | データ不足(ブローカー個別設定、取引所単一規定なし) |
| 3 | Pine Script/Python不一致の修正後動作確認 | 本人のTradingView環境でのみ可能(次章参照) |
| 4 | JPX公式の新規上場・上場廃止・市場変更履歴の直接照合 | データ不足(JPX公式ページが403で自動アクセス拒否) |
| 5 | 寄付き確認後発注型の測定、VWAPリテスト・アンカードVWAP | データ不足(分足データ無し、有料アドオン契約は本人判断) |
| 6 | A2(戦略Aの再定式化)・C(官公庁発表モメンタム)の前向き検証 | 未着手(準備のみ、指示書の明示的な範囲) |

## 7. 本人環境でのみ再現可能な項目

- **Pine Script/TradingViewでの動作確認**: コード修正は完了しているが、
  TradingView上での実際のチャート表示・Deep Backtesting動作確認は、本人の
  TradingViewアカウント・Pine Script環境でのみ可能(PAID_DATA_EVALUATION.md、
  TradingView利用規約によりデータの外部持ち出しが禁止されているため、本プロジェクト
  側で代替検証する手段が無い)。
- **信用口座区分の確認**: 通常信用・はじめて信用のいずれの口座区分であるか(または
  未開設か)は本人のSBI証券口座情報に依存し、本プロジェクト側では確認できない。
- **J-Quants分足アドオン・TDnetアドオン等、追加データソースの契約是非**: 無断課金
  禁止のため、契約判断は本人のみが行える。
