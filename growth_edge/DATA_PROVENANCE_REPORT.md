# DATA_PROVENANCE_REPORT.md — 入力・設定・コードのハッシュ(Ver.9.1、第3回監査準備)

## 1. コード

- ブランチ: `engine-rebuild-v91`
- 基準コミット(第2回独立監査対象): `12168973efd21009f5119818d6f467afbf04fee3`
- 本ラウンド最終コミット(本報告書作成時点、確定前): `6e56cede076ec85920c39818bcd85349001efdf6`(engine_v91新設コミット。この後本報告書群を追加コミットするため、THIRD_AUDIT_MANIFEST.mdに最終SHAを別途記録する)

## 2. 設定・入力データのハッシュ(SHA-256)

| ファイル | SHA-256 |
|---|---|
| `config.yaml` | `9319eb27c61c693083fd6c1aa6b6c4d3a6c5b0180bc5f689fdca45e1e09acc2b` |
| `cache/jquants_bulk_fetch_progress.jsonl` | `dabc3c4eb0f3b3779c08a816a118da754b49b00c6a63fc4991b1a834cf009a90` |

(cache/配下の個々のレスポンスファイル(jquants/equities_bars_daily_*.json等)は
件数が多く(日付×エンドポイント、数千ファイル)、個別ハッシュの列挙は本報告書では
省略する。進捗ログ(上記)のハッシュと、DATA_COMPLETENESS_RECONCILIATION.mdの
日数・日付範囲の記録により、使用したキャッシュの範囲を代わりに確定する。)

## 3. 出力のハッシュ(SHA-256、再現性確認用)

| ファイル | SHA-256 |
|---|---|
| `v91_audit_data/backtest_v91_results.json` | `d65472ab3c6ccde83a07785edd357b2476830b12be08313ab6af7e3a504ab221` |
| `v91_audit_data/statistical_validation_v91.json` | `b200fbcfe472827b812e5a18c0b73f8c6cdbddf2d4ba44e4e7bfe62b4e62dc82` |

これらの出力ファイル自体は`.gitignore`で除外されている(非公開の生台帳、
SECOND_AUDIT_MANIFEST.mdの既存方針を継続)。本人環境で`jquants_engine_v91_rerun.py`
を再実行し、同一のキャッシュ(上記ハッシュで特定)に対して同一のハッシュが
再現されることを確認できる(`tests/test_engine_v91.py`のDeterminismInvariantTests
が、同一入力での再現性そのものを人工データで保証する)。

## 4. 実行環境

- `jq.CACHE_ONLY_MODE = True`(ネットワーク遮断、`jquants_engine_v91_rerun.py`内で
  明示的に設定、`data_provider.require_cache_only()`がこれを強制する)。
- 実行日時(UTC): `v91_audit_data/*.json`内の`generated_at_utc`フィールド参照。
- Python実行環境: 本人のClaude Codeデスクトップアプリ・ローカル環境
  (指示書1章)。

## 5. 再現コマンド

```
cd growth_edge
python jquants_engine_v91_rerun.py
python -m unittest discover -s tests
```

## 6. ジャンクション・原本の扱い

`cache/`は`growth-edge-v8`チェックアウトへのディレクトリジャンクションであり、
本ラウンドの全スクリプト実行は`CACHE_ONLY_MODE=True`(読み取りのみ)で行った。
`cache/`配下への書き込みは発生していない(出力は`v91_audit_data/`のみ)。原本
(ジャンクション先)は読み取り専用として扱った(指示書1章)。
