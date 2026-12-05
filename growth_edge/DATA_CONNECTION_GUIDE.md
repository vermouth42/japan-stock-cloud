# DATA_CONNECTION_GUIDE.md — 実データ接続ガイド(Ver.8.6)

指示書「5. 実データ接続」への回答。Ver.8.6で本人がJ-QuantsのAPIキーを取得し、
**実際のキーで実通信を行い**、以下の内容を実測で確認した(確認日2026-12-05)。
EDINETは本人が登録済みだがログインできないため、当面EDINETを必須依存から除外し、
J-Quants単独で開発・検証を進める方針に変更した(本ガイド・jquants_client.pyとも
この方針で更新済み)。

## 0. 認証情報の設定(本人操作、2026-12-05時点で完了済み)

本人がJQUANTS_API_KEYを`growth_edge/.env`に設定済みであることを確認した
(値は一切表示・ログ出力していない)。設定時、`setup_credentials.ps1`(Ver.8.5版)が
PowerShellのSet-Content既定(UTF-8 with BOM)で書き込んだため、**先頭行の
キー名にBOM(﻿)が混入し、1行目の変数(EDINET_API_KEY)が読み込めなくなっていた**
バグを発見した(`env_config.py`が`encoding="utf-8"`で読んでいたため)。

- `env_config.load_local_env()`を`encoding="utf-8-sig"`に変更し、BOMがあっても
  正しく読めるよう修正した(再発防止、単体テスト追加)。
- `setup_credentials.ps1`も、今後`.env`を再生成してもBOMが付かないよう、
  `[System.IO.File]::WriteAllLines`+`UTF8Encoding($false)`で明示的にBOM無しで
  書き込むように修正した。
- `setup_credentials.ps1`はWindows PowerShell 5.1の`Parser.ParseFile`で構文エラー
  0件を確認済み。画面表示文言はASCII英数字のみに統一した(コンソールの文字化け
  防止)。**JQUANTS_API_KEYのみで起動できる**ようにし、EDINET_API_KEYは入力を
  空欄(Enterキー)でスキップ可能にした。

## 1. J-Quants v2: 実通信で確認した事実(確認日2026-12-05)

### 1.1 無料プランで利用できたエンドポイント(いずれもHTTP 200で実データを取得)

| エンドポイント | 確認内容 |
|---|---|
| `/v2/equities/master` | 銘柄マスタ。全市場4,447銘柄、うちグロース597銘柄(`MktNm`列が`"グロース"`)。`date`パラメータで**点時点取得が実際に機能する**ことを確認(2024-09-12を指定して200、該当日の過去スナップショットが返った)。 |
| `/v2/equities/bars/daily` | 日足OHLCV。`code`必須。短縮カラム名(下記1.2節)。**`MktCap`列(単位:百万円)がその日の時価総額を直接返す**(発行済株式数×株価を自前計算しなくてよい、DATA_COVERAGE_REPORT.md参照)。 |
| `/v2/fins/summary` | 決算短信サマリー。実績値・会社予想(`F`接頭辞)・開示日時(`DiscDate`/`DiscTime`)・発行済株式数(`ShOutFY`)を含む。 |
| `/v2/fins/earnings-date` | 決算発表予定日(`PubDate`=直近開示日、`SchDate`=次回予定日)。 |
| `/v2/equities/valuation` | PER・PBR・ROE・`FwdEPS`(会社予想ベースと推定、市場コンセンサスではない)・`MktCap`。 |

### 1.2 無料プランで利用できなかったエンドポイント(HTTP 403、実測)

いずれも「This API is not available on your subscription.」という同一メッセージで
403が返った。**これは未接続ではなく、無料プランの仕様として確定した事実である。**

- `/v2/markets/margin-interest`(信用取引残高)
- `/v2/markets/short-sale-report`(空売り報告)
- `/v2/equities/bars/daily/am`(前場のみの日中足 — つまり無料プランには分足はおろか
  前場/後場の半日足すら提供されない。真の分足データはJ-Quantsのどのプランにも
  存在しない可能性が高く、本人の既存PineScript/TradingView側でのみ分足検証が可能)
- `/v2/bulk/list` / `/v2/bulk/get`(銘柄横断の一括取得。使えないため、全銘柄の
  データ取得は銘柄ごとに個別にAPIを呼ぶ必要がある=レート制限の影響を直接受ける)

### 1.3 データ対象期間はローリングウィンドウ(固定の「2年」ではない)

`date`パラメータに範囲外の日付を指定すると、HTTP 400で以下のメッセージが返る:

```
Your subscription covers the following dates: 2024-09-12 ~ 2026-09-12.
```

確認日(2026-12-05)時点の範囲は「2024-09-12〜2026-09-12」。これは**確認した日に
応じて動くローリングウィンドウ**(直近約12週間のエンバーゴ+遡及約2年)であり、
固定の日付をコードやドキュメントにハードコードしてはならない。
`jquants_client.get_subscription_date_range()`が、この400エラーメッセージを都度
解析して動的に範囲を返す関数として実装済み。

### 1.4 短縮カラム名(実レスポンスで確認、v2の実際の仕様)

Ver.8.5作成時点の想定(`CompanyName`・`MarketCode`等の長い名前)は誤りだった。
実際のレスポンスは以下のような短縮名を使う:

| 実際のカラム名 | 意味 |
|---|---|
| `CoName`/`CoNameEn` | 会社名(和文/英文) |
| `Mkt`/`MktNm` | 市場区分コード/名称(グロースは`"0113"`) |
| `S33`/`S33Nm` | 業種33区分コード/名称 |
| `O`/`H`/`L`/`C` | 日足の始値・高値・安値・終値 |
| `Vo`/`Va` | 出来高/売買代金 |
| `UL`/`LL` | ストップ高/ストップ安フラグ("1"で張り付き) |
| `AdjFactor`/`Adj*` | 分割調整係数・調整後四本値・調整後出来高 |
| `MktCap` | 時価総額(百万円) |
| `ExRT` | 権利調整比率 |
| `ShOutFY`/`AvgSh` | 発行済株式数(期末)/平均株式数 |
| `DiscDate`/`DiscTime` | 開示日・開示時刻 |

`jquants_client.py`の`ListedInfo`/`DailyBar`/`ValuationRow`/`EarningsDateRow`
データクラスはこの実際のカラム名に合わせて全面的に書き直した。

### 1.5 上場廃止の判定方法を訂正

Ver.8.5までは「市場区分コード"9"=上場廃止」という**未確認の仮定**で実装していたが、
実際のv2 `equities/master`レスポンスにはそのようなコードは存在しない。
**上場廃止を示す明示的なフラグは無く**、「ある日付のスナップショットに銘柄が存在する
こと」自体が「その日時点で上場していたこと」を意味し、上場廃止は「後の日付の
スナップショットに存在しなくなる」ことで暗黙的に表現される。`ListedInfo.is_delisted`
は現在常にFalseを返す(誤ったフラグより、判定しないことを明示する方が安全)。
生存者バイアスの解消は、`universe.build_point_in_time_universe()`に複数の日付の
スナップショットを渡すことで実現する(各日付ごとに独立にその日時点の在籍銘柄を
確定するため、後から上場廃止になった銘柄も、廃止前の日付では正しく含まれる)。

### 1.6 レート制限・キャッシュ・再開・429リトライ

本人の指示に基づき、無料プランのレート制限を「毎分5回」として実装した(公式の
数値表は本セッションでは確認できていないため安全側の暫定値)。

- `jquants_client.RateLimiter`: 直近60秒間の呼び出し回数をスライディングウィンドウで
  数え、上限に達していれば必要な分だけ待機する。
- `jquants_client._get()`: 呼び出し内容(エンドポイント+パラメータ)ごとに
  `cache/jquants/`にレスポンスをキャッシュする。同じ呼び出しを再実行してもキャッシュ
  があればネットワークに接続しない(途中中断後の再開、レート制限の節約)。
  `force_refresh=True`で強制再取得できる。
- HTTP 429(レート制限超過)を受けた場合、`Retry-After`ヘッダーがあればその秒数、
  無ければ指数バックオフ(5秒→10秒→20秒...)で最大5回まで自動リトライする。

## 2. 時価総額50〜300億円の判定方法(Ver.8.6で確定)

当初の想定(「発行済株式数×当時の株価を自前で計算する」)よりも単純な方法が
実際に使えることが分かった。`/v2/equities/bars/daily`の`MktCap`列が、**その日の
時価総額(百万円)を直接返す。** 50〜300億円は5,000〜30,000(百万円)に相当する。

`universe.market_cap_jpy_by_code_from_daily_bars(daily_bars_by_code, as_of_date)`を
新設し、as_of_date**以前**で最も新しいバーのMktCap列のみを使う(先読み防止、
as_of_dateより後のバーは一切参照しない)よう実装した(単体テスト済み)。

発行済株式数そのもの(`/v2/fins/summary`の`ShOutFY`)は、MktCapが欠損している
場合のフォールバックや、株式分割時の株数調整の検証に使う想定。

## 3. 戦略A・Cのデータ区別(継続、変更なし)

- 戦略A: 市場予想比(`surprise_pct_vs_consensus`)と会社予想比
  (`surprise_pct_vs_guidance`)は`fundamentals.EarningsEvent`で既に分離されている。
  市場コンセンサスはEDINET・J-Quantsのどちらにも存在しない(`/equities/valuation`の
  `FwdEPS`も会社予想ベースと推定され、アナリスト予想と混同しないよう注記済み)。
  `surprise_pct_vs_consensus`は今後もデータ源が無い限り常にNoneになる。
- 戦略C: 官公庁の公式発表データ源は簡易調査のみで未確定(DATA_AUDIT.md 1.5c)。
  TDnet・東証上場会社情報サービス・企業公式IRを補完情報源とする方針(本人指示)。
  深い調査は依然未実施。

## 4. EDINET(参考、現在は必須依存から除外)

EDINETは本人が登録済みだがログインできないため、当面利用しない。
`edinet_client.py`は変更していない(API v2テンプレート、EDINET_API_KEY任意)。
パイプライン(`report.py`等)はEDINETを一切importしておらず、構造的にEDINET無しで
動作する(確認済み)。EDINETのログイン問題が解消した場合に備え、テンプレート自体は
削除せず維持する。
