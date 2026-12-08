# THIRD_AUDIT_MANIFEST.md — 第3回独立監査用パッケージ

GROWTH EDGE Ver.9.1エンジン再設計・第2回独立監査対応指示8章対応。

## 0. 基準点

- 検証ブランチ: `engine-rebuild-v91`(`audit-fix-v9`から分岐)
- 分岐元(第2回独立監査の対象コミット): `12168973efd21009f5119818d6f467afbf04fee3`
- 本ラウンド最終コミット: 本報告書群のコミット後のSHA(git logで確認。
  `DATA_PROVENANCE_REPORT.md`の`6e56ced`はengine_v91新設コミットの時点であり、
  本報告書群を追加した後の最終SHAはこれより新しい)
- `main`・`growth-edge-v8`・`audit-fix-v9`・Ver.7.5(ルート直下)は変更していない

## 1. 第2回独立監査の全指摘事項と対応状況

SECOND_AUDIT_REMEDIATION_REPORT.md(対応表)参照。要約:

| カテゴリ | 件数 | 状況 |
|---|---|---|
| 実行時反例(エンジンの不具合) | 4件 | 全件修正済み・人工データで回帰試験済み |
| 戦略Aの指摘 | 2件 | 1件は既存結論(不採用)と整合、1件は理論上の限界として明示(未解決) |
| 統計・データの指摘 | 5件 | 3件修正済み、2件未解決(SECOND_AUDIT_REMEDIATION_REPORT.md 5節) |

## 2. 本指示書の各章への対応(ファイル・関数)

| 章 | 内容 | 対応ファイル・関数 |
|---|---|---|
| 1 | 開発環境と旧結果の保全 | `engine-rebuild-v91`ブランチ新設、`cache/`ジャンクションは読み取り専用のまま、出力は`v91_audit_data/`に分離、`data_provider.require_cache_only()`でネットワーク遮断を強制 |
| 2 | 実装方針の変更(責務分離) | `engine_v91/`(data_provider・signal_engine・order_planner・execution_sim・portfolio_accounting・reporting・engine)、ENGINE_ARCHITECTURE_V91.md |
| 3 | 株式分割・売買会計 | `data_provider.build_raw_bars_by_code`・`signal_engine.translate_signal_to_raw`・`execution_sim.apply_official_split_adjustment` |
| 4 | 資金管理 | `order_planner.compute_preopen_equity_snapshot`・`plan_order`(既存の正式基準パラメータは`risk_manager.RiskConfig`から変更せず継続) |
| 5 | テスト方法の変更 | `tests/test_engine_v91.py`(6不変条件+境界値・乱数・複数銘柄同時発注、INVARIANT_TEST_REPORT.md) |
| 6 | データ品質・統計 | `reporting.run_monte_carlo_grid`(16条件)、DATA_COMPLETENESS_RECONCILIATION.mdの明確化、STATISTICAL_VALIDATION_V91_REPORT.md 3.1節(B4c転記矛盾の解消) |
| 7 | 新規研究準備(A2・C) | A2_PREREGISTRATION.md・C_PREREGISTRATION.md・`forward_observation_ledger.py` |
| 8 | 成果物 | 本節4参照 |
| 9 | 権限と制約 | 無断課金・契約無し(NEXT_ACTIONS.mdに本人判断項目を明示)、採用基準の緩和無し、戦略選抜を目的としない旨をBACKTEST_V91_REPORT.md・STATISTICAL_VALIDATION_V91_REPORT.mdの結論に明記 |

## 3. 最終バックテストのrun_id・入力・設定・コードのハッシュ

DATA_PROVENANCE_REPORT.md参照。run_id: `engine_v91_rerun`・
`statistical_validation_v91`。

## 4. 成果物一覧(本ラウンドで新設・更新)

**新設**:
- `growth_edge/engine_v91/`(data_provider.py・signal_engine.py・order_planner.py・
  execution_sim.py・portfolio_accounting.py・reporting.py・engine.py・__init__.py)
- `tests/test_engine_v91.py`・`tests/test_forward_observation_ledger.py`
- `forward_observation_ledger.py`
- `jquants_engine_v91_rerun.py`
- `ENGINE_ARCHITECTURE_V91.md`・`SECOND_AUDIT_REMEDIATION_REPORT.md`・
  `INVARIANT_TEST_REPORT.md`・`DATA_PROVENANCE_REPORT.md`・
  `ACCOUNTING_RECONCILIATION_REPORT.md`・`BACKTEST_V91_REPORT.md`・
  `STATISTICAL_VALIDATION_V91_REPORT.md`・`A2_PREREGISTRATION.md`・
  `C_PREREGISTRATION.md`・`THIRD_AUDIT_MANIFEST.md`(本書)

**更新**: `PROJECT_HANDOVER.md`・`DECISION_LOG.md`(D83〜D87)・
`NEXT_ACTIONS.md`(項目39)・`strategy_a_fundamentals.py`(DiscNoタイブレークの
限界を明記するコメントのみ、挙動は不変)・
`DATA_COMPLETENESS_RECONCILIATION.md`(2節に明確化の一文)

**非公開(`.gitignore`で除外、ローカルのみ)**: `v91_audit_data/*.json`、
`cache/`(ジャンクション先、読み取り専用)

## 5. 再現コマンド

```
cd growth_edge
python jquants_engine_v91_rerun.py
python -m unittest discover -s tests
```

## 6. 未解決事項・データ不足事項

SECOND_AUDIT_REMEDIATION_REPORT.md 5節(戦略AのDiscNo欠損時タイブレーク・
B4cのクラスタ化ブートストラップ・valuation欠損銘柄の境界再検証)。いずれも
戦略B全8変種の不採用判断そのものには影響しないと判断する(採用基準4項目中
複数を同時に満たさない変種が大半であり、統計的な精緻化だけで結論が覆る見込みは
低いため)。

## 7. 本人環境でのみ再現可能な項目

- SBI証券の口座区分(通常信用/はじめて信用)の確認。
- 分足データ・TDnetアドオンの契約判断、契約後のA2・C本体の検証。
- 模擬通知から実際に発注操作できるまでの時間の実測(A2_PREREGISTRATION.md・
  C_PREREGISTRATION.mdの前向き観測の一部)。

## 8. 本ラウンドの到達点

**本ラウンドの目標は「戦略を採用すること」ではなく「戦略の収益性を正しく評価
できる研究用エンジンを完成させること」であり(指示書9章)、この目標自体は
達成したと判断する**: 第2回独立監査が確認した4件の実行時不具合をすべて修正し、
修正を人工データによる不変条件試験で固定した。一方、**戦略そのものの採否
判断(全戦略B・戦略A不採用)は変わっておらず、新たに採用すべき戦略は
無い。** 実資金運用・自動発注・新規契約のいずれも行っていない。
