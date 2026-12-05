# API_CONNECTION_REPORT.md — EDINET・J-Quants API接続状況(Ver.8.6、2026-12-05)

指示書「1. 認証設定の修正」「2. J-Quants v2実通信」への回答。本レポートはVer.8.6で
**実際に発行されたJ-QuantsのAPIキーを使い、実通信を行って確認した結果**をまとめる
(キー自体は一切表示・ログ出力・コミットしていない)。

## 1. 方針変更の反映

本人の指示により、EDINETを必須依存から除外し、J-Quants単独で開発・検証を進める
構成に変更した。

| 項目 | 状況 |
|---|---|
| J-Quants APIキー | **取得済み・`.env`に設定済み・実通信で動作確認済み** |
| EDINET APIキー | 登録済みだがログイン不可のため当面利用しない(`.env`には設定されているが、実通信は試みていない) |
| EDINETへの構造的依存 | **無い(確認済み)**。`report.py`等のパイプラインはedinet_client.pyを一切importしていない |

## 2. 認証設定の修正(指示書1章)

### 2.1 発見した不具合: .envのBOM混入による1行目の変数読み込み失敗

Ver.8.5の`setup_credentials.ps1`が使っていた`Set-Content -Encoding utf8`は、
Windows PowerShell 5.1では**UTF-8 with BOM**で書き込む。本人が実際に設定した
`.env`を調査した結果、**1行目(EDINET_API_KEY)の先頭にBOM(﻿)が混入し、
`env_config.py`が`encoding="utf-8"`で読んでいたため、キー名が
`"﻿EDINET_API_KEY"`という別の文字列になり、`EDINET_API_KEY`としては
一切読み込めていなかった**ことを発見した(2行目のJQUANTS_API_KEYはBOMの影響を
受けないため正常に読めていた)。

修正: `env_config.load_local_env()`を`encoding="utf-8-sig"`に変更(BOMがあれば
自動的に取り除く、無ければ通常のUTF-8と同じ動作)。単体テスト
(`test_bom_prefixed_file_does_not_corrupt_first_key_name`)で再発防止を確認した。

この調査過程で、別のテスト分離の不備(他のテストファイルが先にjquants_client.pyを
importすると、実際の`.env`の値がプロセス全体のos.environに読み込まれ、
test_env_config.pyの検証用の値を上書きできなくなる)も発見し、該当テストを
`mock.patch.dict(os.environ, {}, clear=True)`で完全隔離するよう修正した。

### 2.2 setup_credentials.ps1の修正

| 要件 | 対応 |
|---|---|
| Windows PowerShell 5.1対応 | `[System.Management.Automation.Language.Parser]::ParseFile`で構文エラー0件を確認(PSVersion 5.1.26100.10068で検証)。PS7限定構文は使用していない |
| 表示文言をASCII英数字に | 全てのWrite-Host/Warning文言を英語ASCIIに変更(確認済み、非ASCII文字0件) |
| JQUANTS_API_KEYのみで設定可能 | 必須項目をJQUANTS_API_KEYのみとし、未入力ならエラーにする構成に変更 |
| EDINET_API_KEYは任意 | 空欄(Enter)でスキップ可能にし、スキップ時は既存値も含め`.env`に書き込まない(不要なキーを強制しない) |
| 非表示入力 | `Read-Host -AsSecureString`を維持 |
| .envのGit管理除外確認 | `git check-ignore -q`を維持 |
| ログ・画面への表示禁止 | 値を一切echo/Write-Hostしない設計を維持 |
| BOM無し保存 | `[System.IO.File]::WriteAllLines`+`UTF8Encoding($false)`に変更(2.1節の不具合の再発防止) |

## 3. J-Quants v2実通信の結果(指示書2章、確認日2026-12-05)

### 3.1 無料プランで取得できたもの(HTTP 200)

| エンドポイント | 結果 |
|---|---|
| `/v2/equities/master` | 全市場4,447銘柄、グロース597銘柄を取得。`date`パラメータによる点時点取得が実際に機能することを確認(2024-09-12を指定して該当日時点のスナップショットが返った) |
| `/v2/equities/bars/daily` | 日足OHLCV・出来高・売買代金・調整後四本値・**時価総額(MktCap、百万円単位)**を取得 |
| `/v2/fins/summary` | 決算短信サマリー(実績・会社予想・発行済株式数・開示日時)を取得 |
| `/v2/fins/earnings-date` | 決算発表予定日・直近開示日を取得 |
| `/v2/equities/valuation` | PER・PBR・ROE・`FwdEPS`等を取得 |

### 3.2 無料プランで取得できなかったもの(HTTP 403「This API is not available on your subscription.」)

| エンドポイント | 備考 |
|---|---|
| `/v2/markets/margin-interest` | 信用取引残高、有料プラン限定 |
| `/v2/markets/short-sale-report` | 空売り報告、有料プラン限定 |
| `/v2/equities/bars/daily/am` | 前場のみの半日足。**分足そのものはJ-Quantsのどのプランにも存在しない可能性が高い**(半日足すら無料では不可) |
| `/v2/bulk/list` / `/v2/bulk/get` | 銘柄横断の一括取得、有料プラン限定。全銘柄データの取得は銘柄ごとに個別呼び出しが必要 |

### 3.3 データ対象期間(ローリングウィンドウ、確認日時点)

範囲外の日付を指定すると、HTTP 400で「covers the following dates: 2024-09-12 ~
2026-09-12」という実際のメッセージが返った。**固定の2年ではなく、確認時点に応じて
動くローリングウィンドウ**(直近約12週のエンバーゴ+遡及約2年)。
`jquants_client.get_subscription_date_range()`で都度動的に確認する設計にした
(ハードコードしない)。

### 3.4 短縮カラム名・ページネーション・欠損値

- カラム名は短縮形(`CoName`・`Mkt`・`MktNm`・`O`/`H`/`L`/`C`・`Vo`/`Va`・`MktCap`等)。
  Ver.8.5作成時点の想定(`CompanyName`・`MarketCode`等)は誤りだったため、
  `jquants_client.py`のデータクラスを実スキーマに合わせて全面的に書き直した。
- `/v2/equities/master`は4,447件を1回のレスポンスで全件返しており、**本セッションで
  確認した範囲ではページネーションは発生しなかった**(ページ送りパラメータ・
  nextトークン等は観測されなかった)。
- 欠損値は空文字列(`""`)または`null`として返る(`/v2/fins/summary`のEPS・配当等の
  多くの項目が未開示期は空文字列だった)。

### 3.5 レート制限対応(毎分5回)・キャッシュ・再開・429リトライ

- `jquants_client.RateLimiter`(スライディングウィンドウ、5回/60秒)を実装。
- `jquants_client._get()`に`cache/jquants/`への応答キャッシュを実装。同じ呼び出しは
  再度ネットワークへ接続しない(途中中断後の再開、レート制限の節約)。
- HTTP 429時、`Retry-After`ヘッダーまたは指数バックオフで最大5回まで自動リトライ。
- 単体テストでレート制限の待機ロジックを確認済み(実際の時間待機はテストでは
  モック化、ネットワーク呼び出しは行わない)。

## 4. 未解決事項

- 「J-Quants」と「J-Quants Pro」が同一登録・同一キーで使える同じ製品か別契約かは、
  本セッションでも完全には確認できていない(無料プランのレスポンスが実際に返って
  いるため、少なくとも本人のキーは基本エンドポイントには有効であることは確定した)。
- EDINETのログイン不可の原因は未調査(本人のブラウザ・アカウント側の問題である
  可能性が高く、Claude Codeの範囲外)。

## 5. 公開リポジトリへの非掲載の確認

本レポートに記載した数値(銘柄数・カラム名・エラーメッセージ文言等)は実通信結果の
メタデータであり、J-Quantsのライセンス契約で再配布が制限される可能性のある**生の
相場・財務データそのものは一切含んでいない**。実際に取得した日足・決算データは
`cache/jquants/`(`.gitignore`で除外済み、コミットしない)にのみ保存した。
