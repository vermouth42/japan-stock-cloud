# DATA_CONNECTION_GUIDE.md — 実データ接続ガイド(Ver.8.4)

指示書「5. 実データ接続」への回答。DATA_SOURCE_MATRIX.md(Ver.8.3、公式仕様の概要)
を踏まえ、本人登録前でも完成できる部分(テンプレート・モックテスト・レスポンス解析・
キャッシュ・再開処理・データ品質監査)を用意した。

## 1. 本人の登録が必要な手順(本セッションでは実施していない)

### EDINET
1. `https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1` で無料登録(氏名・
   メールアドレス・SMS認証付き電話番号が必要)。
2. 承認後、マイページでAPIキー(サブスクリプションキー)を発行。
3. `growth_edge/.env`(Git管理対象外、.gitignore済み)に以下を記載:
   ```
   EDINET_API_KEY=発行されたキー
   ```
4. `python edinet_client.py 2026-11-20` で動作確認(キー未設定なら
   `EdinetApiKeyMissing`が明示的に表示され、ネットワークには接続しない)。

### J-Quants
1. `https://jpx-jquants.com/` で無料登録(無料プランでも登録は必須)。
2. 発行されたIDトークンを`growth_edge/.env`に記載:
   ```
   JQUANTS_ID_TOKEN=発行されたトークン
   ```
3. `python jquants_client.py` で動作確認(同様に未設定なら`JQuantsAuthMissing`)。

**本セッションからはいずれの登録も行っていない(本人操作)。** `.env`ファイル・
APIキー・取得した個人向けトークンは一切GitHubにコミットしていない(.gitignore済み)。

## 2. 登録前に完成させたもの

| 項目 | 内容 |
|---|---|
| 接続テンプレート | `edinet_client.py` / `jquants_client.py`。APIキー未設定時は例外を発生させるだけで、ネットワークには一切アクセスしない(単体テストで確認済み、`tests/test_data_connection_templates.py`)。 |
| レスポンス解析 | 両クライアントとも、JSON応答を`EdinetDocument`/`ListedInfo`データクラスに変換するパーサーを実装済み(登録後、実際の応答で検証が必要、4節参照)。 |
| 市場区分の点時点取得 | `universe.build_point_in_time_universe()`(Ver.8.3実装)が`jquants_client.ListedInfo`を受け取り、過去時点のグロース市場銘柄一覧(上場廃止除外)を再構成する変換関数として既に単体テスト済み。 |
| キャッシュ・チェックポイント・再開処理 | `market_cap.py`のアトミック書込み・回路遮断器(Ver.8.3)と同じ設計方針を、EDINET/J-Quants接続時にも流用できる(`_save_checkpoint`パターン)。 |
| データ品質監査 | `data_audit.py`が実行可能な監査として既にある。EDINET/J-Quants接続後は、取得した発行済株式数・市場区分が欠損なく埋まっているかの監査項目を追加する想定(未実装、NEXT_ACTIONS.md)。 |

## 3. 時価総額50〜300億円の判定方法(過去時点ベース、指示書の指定通り)

指示書「時価総額50〜300億円の判定は過去時点の発行済株式数と当時の株価に基づくこと」
への対応として、以下の計算方法を設計した(J-Quants接続後に実装する前提、現時点では
未接続):

```
時価総額(当時) = 当時の終値(prices.csv等の実データ) × 当時の発行済株式数
                  (J-Quants /fins/statements または EDINETのXBRLから取得)
```

- 「当時の終値」は既にgrowth_daily.csvに実データがある(2023年以降)。
- 「当時の発行済株式数」はJ-Quants(2年分、Light以上は5〜10年)またはEDINETの
  有価証券報告書・四半期報告書から取得する(未接続)。
- 株式分割・併合があった期間をまたぐ場合、発行済株式数の調整が必要
  (EXECUTION_AUDIT.md 4.2節の基準値段調整と同じ考え方)。J-Quantsの
  `/fins/statements`は各開示時点の発行済株式数をそのまま返すため、分割前後で
  異なる値が出ることを前提に時系列を扱う必要がある(分割比率で正規化しないと
  時系列が不連続に見える)。
- 上場廃止銘柄は`ListedInfo.is_delisted`(市場区分コード"9")で判定し、
  その銘柄が廃止される**前**の期間は点時点ユニバースに含める
  (生存者バイアスの解消、universe.build_point_in_time_universe参照)。

## 4. 登録後に検証すべきこと(本人向けチェックリスト)

EDINET/J-Quantsのいずれかに登録したら、以下を実施することを推奨する:

1. `edinet_client.list_documents_for_date()` / `jquants_client.get_listed_info()`を
   実際のAPIキーで1回実行し、レスポンス形式が本ガイド作成時点の想定(DocumentList
   APIの`results`配列、listed/infoの`info`配列等)と一致するか確認する。
   (API仕様は変更されることがあるため、本テンプレート作成時点の想定と実際の
   レスポンスに差異が無いか必ず確認すること。)
2. J-Quantsの無料プランの「直近12週間エンバーゴ」が、実際にどの日付から有効か
   (申込日からか、常に「直近12週」か)を確認する。
3. EDINETのXBRLから発行済株式数を抜き出す具体的なXBRLタグ名(例:
   `jpcrp_cor:NumberOfIssuedSharesSummaryOfBusinessResults`等、実際のタグ名は
   書類の様式により異なる)を、実際に取得した書類で確認してパーサーを完成させる
   (本テンプレートにはXBRL解析ロジックは含んでいない)。
4. データ品質監査(`data_audit.py`)に、EDINET/J-Quants由来のデータの欠損率を
   報告する項目を追加する。

## 5. 戦略A・Cのデータ区別(継続、変更なし)

- 戦略A: 市場予想比(`surprise_pct_vs_consensus`)と会社予想比
  (`surprise_pct_vs_guidance`)は`fundamentals.EarningsEvent`で既に分離されている。
  市場コンセンサスはEDINET・J-Quantsのどちらにも存在しないため(DATA_SOURCE_MATRIX.md)、
  `surprise_pct_vs_consensus`は今後もデータ源が無い限り常にNoneになる。
- 戦略C: 官公庁の公式発表データ源は簡易調査のみで未確定(DATA_AUDIT.md 1.5c)。
  深い調査は依然未実施。
