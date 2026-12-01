# CLAUDE.md — growth_edge/ 作業時の留意点

このディレクトリはVer.8.0 GROWTH EDGE専用。リポジトリ直下のprices.csv・latest.csv・
status.json・.github/workflows/main.yml・.github/workflows/csv-integrity-ci.yml・
tests/test_csv_manifest.py は **Ver.7.5 CLOUD-LITE** であり、変更しない。

## 作業開始時に読む順序
PROJECT_HANDOVER.md → DATA_AUDIT.md → IMPLEMENTATION_STATUS.md → NEXT_ACTIONS.md

## 絶対のルール
- 取得不能なデータを捏造しない。欠損は欠損として明示する(missing_data等のステータス)。
- バックテスト成績を良く見せるために採用基準や条件を事後的に変更しない。
- mainへの直接push・merge禁止。開発はgrowth-edge-v8ブランチで行う。
- APIキー・個人情報・契約上公開できないデータをコミットしない。
- cache/ (data_fetch.pyで再取得できる大容量の生データ)はコミットしない(.gitignore済み)。

## よく使うコマンド
```
cd growth_edge
python -m unittest discover -s tests -v        # 単体テスト
python data_fetch.py --codes-file jpx_growth_list.json --lookback-days 1400 --out growth_daily.csv
python report.py                                 # ユニバース選定→バックテスト→レポート生成
python data_audit.py                             # データ監査(機械可読)
```

## データの実態(詳細はDATA_AUDIT.md)
自動化できているのは日足OHLCV(Yahoo Finance無料API)と市場区分(JPX公式無料一覧)のみ。
時価総額・浮動株・信用残・決算日程・公式材料発表時刻は未接続。このため戦略A・Cは
実データバックテストができていない(戦略Bのみ実施済み)。新しい作業を始める前に、
この制約が変わっていないか(本人がNEXT_ACTIONS.mdの項目に対応したか)を確認すること。
