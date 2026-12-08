# THIRD_AUDIT_MANIFEST.md — 第3回独立監査用パッケージ(Ver.9.1.1更新版)

GROWTH EDGE Ver.9.1.1「第3回独立監査前・必須検収指示」対応。

## 0. 基準点

- 検証ブランチ: `engine-rebuild-v91`(`audit-fix-v9`から分岐)
- 分岐元(第2回独立監査の対象コミット): `12168973efd21009f5119818d6f467afbf04fee3`
- 前ラウンド(Ver.9.1)の確定コミット・本ラウンドの検収対象: `92a746492ffcba5baa1a47fb48bcfeaca2ad0345`
- 本ラウンド(Ver.9.1.1)最終コミット: `5659d21`(本報告書群を含む直前コミット。
  本行の追記自体がさらに1コミットを要するため、実際にpushされる最終SHAは
  `git log --oneline -1`で都度確認すること)
- `main`・`growth-edge-v8`・`audit-fix-v9`・Ver.7.5(ルート直下)は変更していない

## 1. 第3回監査前・必須検収指示の全指摘事項と対応状況

THIRD_AUDIT_PRECHECK_REPORT.md(検収結果)・SECOND_AUDIT_REMEDIATION_REPORT.md
(対応表)参照。要約:

| カテゴリ | 件数 | 状況 |
|---|---|---|
| 発注・約定処理の時系列分離(指示書1章) | 1件 | 対応済み・人工データで回帰試験済み |
| 第2回監査7反例の厳密な再現(指示書2章) | 7件 | 全件、指示書記載の数値をそのまま使用して再現・対応済み |
| 費用込み予定リスクの再設計(指示書3章) | 1件 | 対応済み(許容最大買付価格を先に確定する方式に再設計) |
| 企業行動・資金管理・DD(指示書4章) | 1件 | 対応済み(企業行動種別の区別・隔離を追加) |
| 時価総額の定義統一(指示書5章) | 1件 | 対応済み(valuation厳密定義、境界銘柄1,153行は定量化のみ完了) |
| 戦略Aの時点管理(指示書6章) | 1件 | 対応済み(DiscNoタイブレークを実装レベルで修正) |
| 統計・モンテカルロ(指示書7章) | 1件 | 対応済み(営業日単位ブロックブートストラップ、全128セルnull無し) |
| 完全な再現性(指示書8章) | 1件 | 対応済み(reproducibility_manifest追加)。B4c旧転記矛盾は出典消失により遡及検証不能と確定 |

## 2. 本指示書の各章への対応(ファイル・関数)

| 章 | 内容 | 対応ファイル・関数 |
|---|---|---|
| 1 | 発注・約定処理の時系列を完全に分離 | `engine_v91/engine.py`(フリーズ→予約→当日情報読込→決済/約定解決の順に再構成) |
| 2 | 第2回監査の人工データを厳密に再現 | `tests/test_engine_v91.py`(①〜⑥)・`tests/test_strategy_a_fundamentals.py`(⑦)、INVARIANT_TEST_REPORT.md |
| 3 | 費用込み予定リスクの修正 | `engine_v91/order_planner.py::plan_order`(値幅制限上限とRR確保上限の小さい方を先に確定) |
| 4 | 企業行動・資金管理・DDの検証 | `engine_v91/execution_sim.py::classify_corporate_action`・`apply_official_split_adjustment` |
| 5 | 時価総額の定義統一 | `engine_v91/data_provider.py::_apply_strict_valuation_market_cap`・`build_signal_bars_by_code_legacy_mktcap_fallback` |
| 6 | 戦略Aの時点管理 | `strategy_a_fundamentals.py::_is_strictly_earlier_batch` |
| 7 | 統計・モンテカルロ | `engine_v91/reporting.py::run_daily_block_bootstrap_grid`・`build_daily_blocks` |
| 8 | 完全な再現性 | `jquants_engine_v91_rerun.py::_build_reproducibility_manifest`、DATA_PROVENANCE_REPORT.md |
| 9 | 第3回独立監査の開始条件 | THIRD_AUDIT_PRECHECK_REPORT.md(本節4参照) |

## 3. 最終バックテストのrun_id・入力・設定・コードのハッシュ

DATA_PROVENANCE_REPORT.md参照。run_id: `engine_v91_rerun`・
`statistical_validation_v91`。

## 4. 成果物一覧(本ラウンドで新設・更新)

**新設**: `THIRD_AUDIT_PRECHECK_REPORT.md`(本書)・`tests/test_reporting_v91.py`

**更新(内容を大幅に変更)**: `ENGINE_ARCHITECTURE_V91.md`(0節追加)・
`SECOND_AUDIT_REMEDIATION_REPORT.md`・`INVARIANT_TEST_REPORT.md`(①〜⑦の
旧エンジン/Ver.9.1/Ver.9.1.1比較表に全面改訂)・`DATA_PROVENANCE_REPORT.md`・
`ACCOUNTING_RECONCILIATION_REPORT.md`・`BACKTEST_V91_REPORT.md`・
`STATISTICAL_VALIDATION_V91_REPORT.md`(3世代比較・正式モンテカルロ16条件を
日次ブロックブートストラップに変更)・`THIRD_AUDIT_MANIFEST.md`(本書)・
`growth_edge/engine_v91/`(order_planner.py・execution_sim.py・engine.py・
data_provider.py・reporting.py・portfolio_accounting.py)・
`strategy_a_fundamentals.py`(実装レベルの修正)・`jquants_engine_v91_rerun.py`

**更新(テスト追加のみ)**: `tests/test_engine_v91.py`(9→16件)・
`tests/test_strategy_a_fundamentals.py`(19→21件)

**変更なし(本ラウンドの対象外)**: `forward_observation_ledger.py`・
`A2_PREREGISTRATION.md`・`C_PREREGISTRATION.md`(指示書9章「A2・Cの事前登録・
前向き観測の準備は維持する」)

**非公開(`.gitignore`で除外、ローカルのみ)**: `v91_audit_data/*.json`、
`cache/`(ジャンクション先、読み取り専用)

## 5. 再現コマンド

```
cd growth_edge
python jquants_engine_v91_rerun.py
python -m unittest discover -s tests
```

## 6. 未解決事項・データ不足事項

SECOND_AUDIT_REMEDIATION_REPORT.md 5節(B4cのクラスタ化ブートストラップ・
valuation欠損境界銘柄1,153行の個別再検証・日次ブロックブートストラップの
多重比較補正)。B4cの旧転記矛盾(+241,046円)は出典台帳が現存しないため
遡及検証不能と確定した(これ以上の追跡作業は存在しない、今後は
`jquants_engine_v91_rerun.py`の出力を正本として扱う)。いずれも戦略B全8変種の
不採用判断そのものには影響しないと判断する(採用基準4項目中複数を同時に
満たさない変種が大半であり、統計的な精緻化だけで結論が覆る見込みは低いため)。

## 7. 本人環境でのみ再現可能な項目

- SBI証券の口座区分(通常信用/はじめて信用)の確認。
- 分足データ・TDnetアドオンの契約判断、契約後のA2・C本体の検証。
- 模擬通知から実際に発注操作できるまでの時間の実測(A2_PREREGISTRATION.md・
  C_PREREGISTRATION.mdの前向き観測の一部)。

## 8. 本ラウンドの到達点

**本ラウンドの目標は新機能の追加ではなく、第2回独立監査の必須指摘を正確に
解消することである(指示書冒頭)。** 第3回監査前の検収指示が指摘した8件の
残存事項(発注・約定の時系列分離、7反例の厳密な再現、費用込み予定リスクの
再設計、企業行動種別の区別、valuationの定義統一、DiscNoの実装修正、営業日
単位モンテカルロ、B4c旧矛盾の出典確認)は、いずれも対応済みであり、必須
回帰試験(240件)は全件合格した。**戦略そのものの採否判断(全戦略B・戦略A
不採用)は変わっておらず、新たに採用すべき戦略は無い。** 実資金運用・自動
発注・新規契約のいずれも行っていない。
