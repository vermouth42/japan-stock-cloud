# API_CONNECTION_REPORT.md — EDINET・J-Quants API接続状況(Ver.8.5、2026-12-04)

指示書「1. API接続」への回答。

## 1. 現状のまとめ

| 項目 | 状況 |
|---|---|
| 本人の無料登録 | **完了済み**(EDINET・J-Quantsとも、本人より報告を受けた) |
| `.env`へのAPIキー設定 | **未実施**(本セッションでは行えない、2章参照) |
| 実際のAPI通信テスト | **未実施**(キーが設定されていないため) |
| J-Quants APIバージョンの確認 | **実施済み**。v1(メール+パスワード→トークン交換)は廃止され、
現行はv2(`https://api.jquants.com/v2`、`x-api-key`ヘッダー認証)であることを公式クイック
スタートページの直接取得で確認した(3章) |
| 接続クライアントの実装 | `edinet_client.py`(v2、変更なし)・`jquants_client.py`
(**v2向けに全面書き直し**、4章) |
| 認証情報入力スクリプト | `setup_credentials.ps1`(新規、5章) |

## 2. 本セッションで実際のAPI通信を行えない理由

Claude Codeのツール呼び出しは標準入力がnullデバイスにリダイレクトされており、
`Read-Host`等の対話的な非表示入力を受け付けられない。そのため、APIキーを
`growth_edge/.env`に安全に(画面表示せず、ログに残さず)書き込む作業は、
**本人が自分のPowerShellターミナルで`setup_credentials.ps1`を実行する以外に方法がない**
(指示書が明示する「入力時にキーを画面表示しない」「ログやコミットに認証情報を
残さない」という要件を満たすための構造的な制約であり、回避策は意図的に用意していない)。

`.env`が存在しない現時点では、`edinet_client.py`/`jquants_client.py`はいずれも
`EdinetApiKeyMissing`/`JQuantsAuthMissing`を即座に発生させ、**ネットワークには
一切接続していない**(`tests/test_data_connection_templates.py`で単体テスト済み)。

## 3. J-Quants APIバージョンの調査結果

Ver.8.3〜8.4では、フォークしたリサーチエージェントの部分的な調査結果から
「メールアドレス+パスワード→`/token/auth_user`→`/token/auth_refresh`→idToken」という
v1相当の認証フローを前提に実装していた。Ver.8.5で本人が実際に登録を完了させたため、
この前提を実際の公式ドキュメントで再確認する必要が生じた。

- `https://jpx-jquants.com/`のトップページ・調査用のWebFetchエージェントはいずれも
  403で直接取得できなかった。
- `https://jpx-jquants.com/en/spec/quickstart`を直接curlで取得したところ、
  `auth_user`・`auth_refresh`・`idToken`・`refreshToken`の記載は一件も無く、
  `x-api-key`ヘッダーの使用例が多数存在し、`GET https://api.jquants.com/v2/equities/bars/daily`
  に`x-api-key`ヘッダーを付与するサンプルコードが明記されていた(確認日2026-12-04)。
- これにより、v1のトークン交換フローは廃止または非推奨であり、**現行のv2 APIは
  発行済みAPIキーをそのまま`x-api-key`ヘッダーに載せるだけの単純な方式**であると
  結論した。

**未解決事項**: 「J-Quants」(本レポートが対象とする製品)と「J-Quants Pro」が
同一登録・同一APIキーで使える同じ製品なのか、別契約が必要な別製品なのかは、
本セッションで取得できた資料だけでは完全に確認できなかった。本人がダッシュボード
(`https://jpx-jquants.com/en/dashboard`)で発行したキーが実際にどちらに該当するかは、
実接続テスト(4章「登録後に確認すべきこと」)で確認する。

## 4. 実装の変更内容

`jquants_client.py`をv1前提から**v2・x-api-key前提へ全面的に書き直した**:

- ベースURLを`https://api.jquants.com/v2`に設定。
- `JQUANTS_API_KEY`を`.env`から読み込み、`x-api-key`ヘッダーとしてリクエストに付与する
  単純な`_get()`ヘルパーに置き換えた(トークン取得・リフレッシュ処理は完全に削除)。
- `get_listed_info`・`get_financial_statements`・`get_earnings_date`・`get_daily_quotes`・
  `get_valuation`・`get_margin_interest`・`get_short_sale_report`の7関数を、
  DATA_CONNECTION_GUIDE.md 3章のエンドポイント一覧に対応させて用意した。
- `tests/test_data_connection_templates.py`に、`BASE_URL`がv2であることと
  `AUTH_USER_URL`/`AUTH_REFRESH_URL`のような旧属性が存在しないことを確認する
  テストを追加した(v1への回帰を検知するため)。

## 5. 認証情報入力スクリプト(`setup_credentials.ps1`)

指示書の要件を満たすよう以下を実装した:

| 要件 | 実装内容 |
|---|---|
| 画面にキーを表示しない | `Read-Host -AsSecureString`を使用 |
| `growth_edge/.env`に保存 | `Set-Content -Encoding utf8 -Force`で書き込み |
| Git管理対象外であることの確認 | `git check-ignore -q .env`を実行し、無視対象でなければ
警告を表示して中断 |
| ログやコミットに認証情報を残さない | 値を一切echo/Write-Hostせず、ファイルへの直接書込みのみ |
| 既存の認証情報を不用意に上書きしない | 既存`.env`を読み込み、同名キーが既にある場合は
`y/N`で確認してから上書き |

実行は本人が自分のPowerShellターミナルで行う(2章)。

## 6. 次に行うこと(キー設定後、本人からの連絡を受けて実施)

1. `python edinet_client.py 2026-11-20`・`python jquants_client.py`相当のスクリプトで
   実際にHTTPリクエストを送信し、HTTPステータス・取得件数・カバー日付範囲・
   欠損率を記録する。
2. DATA_COVERAGE_REPORT.mdの各項目(プレースホルダー)を実データで更新する。
3. J-Quantsキーが「J-Quants」「J-Quants Pro」のどちらの権限を持つかを実レスポンスで確認する。
4. 無料プランで取得できないデータ項目について、有料プランの必要性・コスト・
   取得可能期間・代替手段を比較する(DATA_COVERAGE_REPORT.md)。

本レポートに記載した内容はいずれも**捏造した測定値ではない**。実際のAPI通信結果は
未取得のため「未実施」「未確認」として明示し、推測や期待値を実測値として記載していない。
