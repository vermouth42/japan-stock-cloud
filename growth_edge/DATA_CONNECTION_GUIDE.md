# DATA_CONNECTION_GUIDE.md — 実データ接続ガイド(Ver.8.5)

指示書「5. 実データ接続」への回答。Ver.8.4で作成した本ガイドは、J-Quantsの認証方式を
「メールアドレス+パスワード→refreshToken→idToken」(v1相当)と想定していたが、
Ver.8.5で本人がEDINET・J-Quantsの無料登録を完了させたため公式クイックスタートを
直接確認したところ、**現行のJ-Quants API(v2、`https://api.jquants.com/v2`)はトークン
交換を行わず、発行されたAPIキーを`x-api-key`ヘッダーにそのまま載せるだけの単純な方式
だった。** 本ガイドはこれに合わせて全面的に訂正した(jquants_client.pyもv2向けに
書き直し済み)。

## 1. 本人が行う操作(setup_credentials.ps1、本セッションでは未実施)

EDINET・J-Quantsとも**登録自体は本人が既に完了済み**(2026-12-04時点)。残っている
作業は、発行されたAPIキーをこのプロジェクトの`.env`に安全に保存することのみ。

### 手順(本人のPowerShellで実行、Claude Codeのツール経由では実行できない)

1. 両方のサービスのマイページ等でAPIキー(EDINETはサブスクリプションキー、
   J-QuantsはAPIキー)を確認する。
2. `growth_edge`ディレクトリで以下を実行する:
   ```
   cd growth_edge
   powershell -ExecutionPolicy Bypass -File .\setup_credentials.ps1
   ```
3. `EDINET_API_KEY`・`JQUANTS_API_KEY`をそれぞれ聞かれたら貼り付ける
   (`Read-Host -AsSecureString`を使用しており、**入力中は画面に文字が表示されない**)。
4. スクリプトは`.env`が`git check-ignore`で無視対象になっているかを確認し、
   無視対象でなければ警告を出して中断する(誤ってコミットする事故を防止)。
5. 既存の`.env`に同じキー名が既にある場合は上書き前に`y/N`で確認する
   (不用意な上書きを防止)。
6. 完了後、スクリプトが次に実行すべきコマンド
   (`python edinet_client.py 2026-11-20` / `python jquants_client.py`)を表示する。

**この`setup_credentials.ps1`はClaude Codeの実行環境では動かせない。** ツール経由の
シェル呼び出しは標準入力がnullデバイスにリダイレクトされているため、`Read-Host`の
対話的な非表示入力を受け付けられない。本人が自分のPowerShellターミナルで直接実行する
必要がある。

`.env`・APIキー・取得した個人向け認証情報は一切GitHubにコミットしない
(`.gitignore`で`.env`を除外済み、本セッションでも確認済み)。

## 2. J-Quants認証方式の訂正(Ver.8.5で修正)

| 項目 | Ver.8.4までの想定(誤り) | Ver.8.5で確認した実際の方式 |
|---|---|---|
| ベースURL | 不明(v1を想定) | `https://api.jquants.com/v2` |
| 認証 | メール+パスワード→`/token/auth_user`→`/token/auth_refresh`でidToken取得 | 発行された**APIキーをそのまま`x-api-key`ヘッダーに載せる**。トークン交換は不要 |
| `.env`に保存する項目 | `JQUANTS_EMAIL`・`JQUANTS_PASSWORD` | `JQUANTS_API_KEY`のみ |
| 確認方法 | — | `https://jpx-jquants.com/en/spec/quickstart`を直接取得(curl)し、`auth_user`/`auth_refresh`/`idToken`/`refreshToken`の記載が無く、`x-api-key`ヘッダーの使用例のみが存在することを確認(確認日2026-12-04) |

**未解決事項**: 「J-Quants」(本ガイドが対象とする、トークン交換の無いx-api-key方式の
製品)と「J-Quants Pro」が同一の登録・契約なのか別サービスなのかは、本セッションで
取得できた公式資料だけでは完全に確認できなかった。本人がダッシュボード
(`https://jpx-jquants.com/en/dashboard`)で発行したキーがどちらの製品に属するかを
確認し、もし別物であれば本人に確認を依頼する。

## 3. 確認済みのJ-Quants v2エンドポイント一覧(jquants_client.pyに実装済み)

| エンドポイント | 用途 | 対応する指示書2章のデータ項目 |
|---|---|---|
| `/v2/equities/master` | 銘柄一覧(市場区分含む) | 上場会社一覧、市場区分 |
| `/v2/equities/bars/daily` | 日足OHLCV | 日足四本値・出来高 |
| `/v2/equities/bars/daily/am` | 前場のみの日中足 | (前場高値安値など、補助的) |
| `/v2/equities/valuation` | バリュエーション(時価総額等含む可能性) | 時価総額 |
| `/v2/fins/summary` | 決算サマリー(実績・会社予想) | 売上・営業利益・純利益・EPS・業績予想 |
| `/v2/fins/earnings-date` | 決算発表予定日 | 決算発表日時 |
| `/v2/fins/details` | 決算詳細 | 業績予想の修正詳細 |
| `/v2/markets/margin-interest` | 信用取引残高 | 信用残高 |
| `/v2/markets/short-sale-report` | 空売り報告 | (浮動株・需給の補助情報) |
| `/v2/bulk/get` / `/v2/bulk/list` | バルク取得 | 大量データの一括取得(用途は実接続後に確認) |

**市場コンセンサス(アナリスト予想)はこのエンドポイント一覧に無い**(DATA_SOURCE_MATRIX.md
で既に確認済みの結論と一致)。`fins/summary`等は実績値と会社自身の予想(修正後含む)の
みであり、`surprise_pct_vs_consensus`を埋めるデータ源にはならない。

## 4. 実際の接続テストは次回(キー設定後)

本セッションでは`.env`にキーが存在しないため、`EdinetApiKeyMissing`/`JQuantsAuthMissing`
が即座に発生し、ネットワークには一切接続していない(`tests/test_data_connection_templates.py`
で確認済み)。本人が上記1章の手順でキーを設定した後、以下を実施する想定
(API_CONNECTION_REPORT.mdのプレースホルダー参照):

1. `python edinet_client.py 2026-11-20` / `python jquants_client.py`相当のスクリプトで
   実際にHTTPリクエストを送信し、ステータスコード・件数・カバー期間を記録する。
2. レスポンス形式(JSON構造、フィールド名)が本ガイド作成時点の想定(DocumentList
   APIの`results`配列、`get_listed_info`が返す`info`配列相当など)と一致するか確認する。
3. J-Quants無料プランの「直近12週間エンバーゴ」が実際にどの日付から有効かを確認する。
4. EDINETのXBRLから発行済株式数を抜き出す具体的なXBRLタグ名を、実際に取得した書類で
   確認してパーサーを完成させる(本テンプレートにはXBRL解析ロジックは含んでいない)。

## 5. 時価総額50〜300億円の判定方法(過去時点ベース、指示書の指定通り、方針は変更なし)

```
時価総額(当時) = 当時の終値(prices.csv等の実データ) × 当時の発行済株式数
                  (J-Quants /v2/fins/summary または EDINETのXBRLから取得)
```

- 「当時の終値」は既にgrowth_daily.csvに実データがある(2023年以降)。
- 「当時の発行済株式数」はJ-Quants(無料プランは2年分、Light以上は5〜10年)または
  EDINETの有価証券報告書・四半期報告書から取得する(キー設定後に実接続)。
- 株式分割・併合があった期間をまたぐ場合、発行済株式数の調整が必要
  (EXECUTION_AUDIT.md 4.2節の基準値段調整と同じ考え方)。
- 上場廃止銘柄は`ListedInfo.is_delisted`で判定し、その銘柄が廃止される**前**の期間は
  点時点ユニバースに含める(生存者バイアスの解消、`universe.build_point_in_time_universe`)。

## 6. 戦略A・Cのデータ区別(継続、変更なし)

- 戦略A: 市場予想比(`surprise_pct_vs_consensus`)と会社予想比
  (`surprise_pct_vs_guidance`)は`fundamentals.EarningsEvent`で既に分離されている。
  市場コンセンサスはEDINET・J-Quantsのどちらにも存在しないため、
  `surprise_pct_vs_consensus`は今後もデータ源が無い限り常にNoneになる。
- 戦略C: 官公庁の公式発表データ源は簡易調査のみで未確定(DATA_AUDIT.md 1.5c)。
  深い調査は依然未実施。
