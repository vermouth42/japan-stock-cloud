# DATA_PROVENANCE_REPORT.md — 入力・設定・コードのハッシュ(Ver.9.1.1、第3回監査前)

**Ver.9.1.2追記(2026-12-12)**: 第3回独立監査P0-08「入力hashは進捗ログだけで、
価格本文を変えても同じ」の指摘により、本報告書の方式(進捗ログhash+件数)は
不十分と判定された。Ver.9.1.2からは`jquants_engine_v912_rerun.py`が
`/equities/bars/daily`の実際に読んだキャッシュファイル全件の個別SHA256・
結合hash(`input_entity_manifest.combined_content_sha256`)を記録し、価格値を
1つ変更すれば必ず結合hashが変化することを保証する。最新の値は
`FOURTH_AUDIT_MANIFEST.md`第5節を正本とする。以下はVer.9.1.1時点の記録として
保存する。

## 1. コード

- ブランチ: `engine-rebuild-v91`
- 基準コミット(第2回独立監査対象): `12168973efd21009f5119818d6f467afbf04fee3`
- Ver.9.1の確定コミット(第3回監査前・必須検収指示の対象、前ラウンド):
  `92a746492ffcba5baa1a47fb48bcfeaca2ad0345`
- 本ラウンド(Ver.9.1.1)最終コミット: THIRD_AUDIT_MANIFEST.mdに確定SHAを記録する
  (本報告書作成後に追加コミットするため、作成時点では未確定)。

## 2. 設定・入力データのハッシュ(SHA-256)

| ファイル | SHA-256 |
|---|---|
| `config.yaml` | `9319eb27c61c693083fd6c1aa6b6c4d3a6c5b0180bc5f689fdca45e1e09acc2b` |
| `cache/jquants_bulk_fetch_progress.jsonl` | `dabc3c4eb0f3b3779c08a816a118da754b49b00c6a63fc4991b1a834cf009a90` |

(前ラウンドから変更なし。本ラウンドはキャッシュへの新規取得を一切行っていない
[`CACHE_ONLY_MODE=True`、ネットワーク遮断]ため、入力データ自体はVer.9.1時点と
同一である。)

cache/配下の個々のレスポンスファイル(jquants/equities_bars_daily_*.json等)は
件数が多く(日付×エンドポイント、数千ファイル)、個別ハッシュの列挙は本報告書では
省略する。代わりに、取得日数・日付範囲を`reproducibility_manifest`
(`jquants_engine_v91_rerun.py`が各実行の出力JSONに埋め込む、指示書8章「ファイル名・
内容SHA256・件数・日付範囲・取得版を含むマニフェストをローカルに保存する」対応)
として記録する:

```json
{
  "master_snapshot_dates_count": 488,
  "master_snapshot_dates_range": ["2024-09-13", "2026-09-15"],
  "daily_dates_count": 487,
  "daily_dates_range": ["2024-09-13", "2026-09-14"],
  "monte_carlo_seed": 11,
  "monte_carlo_block_size_days": 21,
  "monte_carlo_n_resamples": 100
}
```

（実行環境のPythonバージョン・OSは3節に記載。進捗ログのハッシュだけで入力内容の
同一性を証明しない、という指示書8章の要求に対応し、日付範囲・件数を併記する。）

## 3. 出力のハッシュ(SHA-256、再現性確認用、本ラウンド再実行分)

| ファイル | SHA-256 |
|---|---|
| `v91_audit_data/backtest_v91_results.json` | `4a801f77406c5f0c37f53f8b4fc39c95109b177df46d6e92b49102883ab2b0dc` |
| `v91_audit_data/statistical_validation_v91.json` | `c7a701284bb21e75be8d32e4cb99b13a8ffdc169389f5ee9cd33a6fca13e3d53` |

実行環境: Python 3.14.7、Windows-11-10.0.26300-SP0(`platform.platform()`、
`reproducibility_manifest.python_version`/`.platform`フィールドに同一内容を
出力ファイル自身にも埋め込む)。これらの出力ファイル自体は`.gitignore`で除外
されている(非公開の生台帳)。本人環境で`jquants_engine_v91_rerun.py`を再実行し、
同一のキャッシュ(上記ハッシュで特定)に対して同一のハッシュが再現されることを
確認できる(`tests/test_engine_v91.py`のDeterminismInvariantTestsが、同一入力での
再現性そのものを人工データで保証する)。

**日時など再実行時に変わるメタデータと計算結果のハッシュの区別(指示書8章)**:
`generated_at_utc`フィールド(実行毎に変わる)はハッシュ対象の外側ではなく出力
JSON内に含まれているため、上記SHA-256値は厳密には「実行時刻を含めた全体」の
ハッシュである。実行時刻を除いた計算結果のみの同一性は、`DeterminismInvariantTests`
(人工データ、`generated_at_utc`を持たない`run_backtest_v91`の戻り値そのものを
2回比較)で別途保証している。実データでの厳密な結果ハッシュ(`generated_at_utc`
除外版)の算出は本ラウンドでは実施していない(未解決、今後`jquants_engine_v91_
rerun.py`に`generated_at_utc`を除いた正規化ハッシュ出力を追加する余地がある)。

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
