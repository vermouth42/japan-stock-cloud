# PROJECT_HANDOVER.md — ChatGPTとの引継資料(Ver.8.6、2026-12-05)

## これは何か
日本株分析 Ver.8.0〜8.6 GROWTH EDGE の実装。初期資金100万円→1,000万円を目指す
東証グロース市場の小型株短期売買分析システムを、既存Ver.7.5 CLOUD-LITE(ルートの
prices.csv等)を変更せずにgrowth_edge/内に構築した。**Ver.8.6はEDINETを必須依存から
除外し、本人が取得したJ-QuantsのAPIキーで実通信を行う回**で、これまで文書調査の
見積もりに留まっていたJ-Quantsのデータ取得可否を、実際のキーで確認できた。

## 最初に読むべき順序
1. **API_CONNECTION_REPORT.md**(Ver.8.6で全面更新) — J-Quants実通信の結果、
   認証設定の不具合修正(BOM問題)
2. **DATA_COVERAGE_REPORT.md**(Ver.8.6で全面更新) — データ項目別の実測取得可否、
   有料プラン比較
3. **BACKTEST_V86_REPORT.md**(新設) — 時価総額スクリーニングの実データ検証、
   前回までの追加監査の継続確認
4. DATA_CONNECTION_GUIDE.md(Ver.8.6で全面更新) — J-Quants v2の実スキーマ・
   上場廃止判定の訂正
5. EXECUTION_AUDIT.md / BACKTEST_V85_REPORT.md(Ver.8.4〜8.5) — バックテストエンジン
   監査の経緯(Ver.8.6ではbacktest.py本体は変更していない)
6. VCP_VALIDATION_REPORT.md / BACKTEST_REPORT.md
7. DATA_AUDIT.md / IMPLEMENTATION_STATUS.md / DECISION_LOG.md / NEXT_ACTIONS.md

## Ver.8.6での主な進展

- **EDINETを必須依存から除外した**。本人がEDINETに登録済みだがログインできないため、
  J-Quants単独で開発・検証が進む構成に変更した。パイプライン本体はEDINETを一切
  importしていないことを確認済み。
- **J-Quantsの実際のAPIキーで実通信を行い、無料プランの取得可否を確定した**:
  上場会社一覧・過去時点市場区分・日足OHLCV・財務サマリー・決算発表日・バリュエーション
  はHTTP 200で取得可能。信用残高・空売り報告・前場半日足・bulk一括取得はHTTP 403
  (有料プラン限定)と確認した。
- **`.env`のBOM混入による変数読み込み失敗を発見・修正した**。本人が実際に設定した
  `.env`の1行目(EDINET_API_KEY)がBOMにより読み込めていなかった構造的な不具合で、
  `env_config.py`を`utf-8-sig`に修正し、`setup_credentials.ps1`もBOM無し書き込みに
  修正した。
- **時価総額の過去時点取得方法を簡略化した**。当初想定の「発行済株式数×当時の株価の
  自前計算」ではなく、J-Quantsの`bars/daily`が返す`MktCap`列(百万円)をそのまま
  使えることが実通信で判明した。
- **上場廃止の判定ロジックを訂正した**。Ver.8.5までの「市場区分コード"9"」という
  未確認の仮定を廃止し、実際のv2スキーマには明示的な廃止フラグが無いことを確認。
  「後の日付のスナップショットに存在しなくなる」ことで暗黙的に判定する設計に変更。
- `setup_credentials.ps1`をPowerShell 5.1対応(構文エラー0件を確認)・ASCII表示・
  JQUANTS_API_KEYのみで起動可能・EDINET_API_KEY任意化に修正した。
- バックテストエンジン(backtest.py/execution_model.py)はVer.8.5から変更しておらず、
  正式な連続運用バックテストの結果(PF1.3556、取引数27件、暫定採用基準未達)は
  Ver.8.5と同一である。

## 一言要約(変わらず重要)

- **分足データはJ-Quantsのどのプランにも存在しない可能性が高い**(前場半日足すら
  無料プランでは403だった)。場中の執行タイミングを厳密に検証する必要がある場合、
  本人の既存TradingView Premium契約(Pine Script側)が唯一の現実的な手段になる見込み。
- 無料プランのレート制限(毎分5回)により、597銘柄全体への実データ接続は長時間を
  要する。本ラウンドはサンプル規模での実施に留めた(BACKTEST_V86_REPORT.md)。
- 市場コンセンサス(アナリスト予想)はEDINET・J-Quantsのいずれにも存在しない
  (有料プランでも解決しない)。
- **現状のロジックでの実運用は推奨しない**(暫定採用基準4項目全て未達、変更なし)。

## 既存Ver.7.5との関係
Ver.7.5は一切変更していない。

## 未統合ブランチの扱い
変更なし(DATA_AUDIT.md 1.4)。
