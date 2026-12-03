# DATA_COVERAGE_REPORT.md — データ項目別の取得可能性(Ver.8.5、2026-12-04)

指示書「2. 実データ取得」への回答。EDINET・J-Quantsへの実際のAPIキー接続が
未実施(API_CONNECTION_REPORT.md)のため、本レポートの「取得可否」はDATA_SOURCE_MATRIX.md
(Ver.8.3の公式仕様調査)と、Ver.8.5で直接確認したJ-Quants v2エンドポイント一覧
(DATA_CONNECTION_GUIDE.md 3章)に基づく**文書上の見積もりであり、実測ではない**。
実測値(カバレッジ率・欠損率)はキー設定後に実データで埋める(各行の「実測」列に
「未実施」と明記し、推測値を実測値として記載しない)。

| # | データ項目 | 無料プランでの取得可否(文書上) | 想定データ源 | 実測(欠損率・カバー期間) |
|---|---|---|---|---|
| 1 | 上場会社一覧 | 可能(JPX公式無料一覧、既に実データで取得済み) | JPX公式ページ・`jquants_client.get_listed_info` | 実データ済み(589〜590銘柄、universe.py) |
| 2 | 過去時点の市場区分 | **可能性あり**(J-Quants `listed_info`はdate引数で点時点取得可とDATA_SOURCE_MATRIX.mdで確認済みだが、無料プランの履歴範囲(2年)が実際にどこまで遡れるかは未確認) | J-Quants `/v2/equities/master` | 未実施 |
| 3 | 日足OHLCV | 可能(Yahoo Finance無料APIで既に実データ取得済み、J-Quantsでも別途可能) | 既存(Yahoo Finance)、将来はJ-Quants `/v2/equities/bars/daily`と二重化 | 実データ済み(既存growth_daily.csv) |
| 4 | 発行済株式数 | **可能性あり**(EDINETのXBRL、またはJ-Quants `/v2/fins/summary`に含まれる可能性。無料プランでの実際の収録確認は未実施) | EDINET XBRL / J-Quants `/v2/fins/summary` | 未実施 |
| 5 | 時価総額 | **不明**(J-Quants `/v2/equities/valuation`に含まれる可能性があるが、無料プランでの提供有無は未確認。現状はfinance.yahoo.co.jpスクレイピングで今日時点のみ16.8%取得済み) | J-Quants `/v2/equities/valuation`(未確認)/ 既存スクレイピング(今日時点のみ) | 既存スクレイピング分のみ実測(16.8%、今日時点限定) |
| 6 | 売上・営業利益・純利益 | **可能性あり**(J-Quants `/v2/fins/summary`、無料プランでの収録範囲は未確認) | J-Quants `/v2/fins/summary` | 未実施 |
| 7 | EPS | **可能性あり**(同上、`/v2/fins/summary`または`/v2/fins/details`に含まれる可能性) | J-Quants `/v2/fins/summary` または `/v2/fins/details` | 未実施 |
| 8 | 業績予想・修正 | **可能性あり**(EDINETのXBRL(会社予想・修正後予想)で既に方針確定済み。J-Quants `/v2/fins/details`でも取得できる可能性) | EDINET XBRL / J-Quants `/v2/fins/details` | 未実施 |
| 9 | 決算発表日時 | **可能性あり**(J-Quants `/v2/fins/earnings-date`が専用エンドポイントとして存在することを確認済み) | J-Quants `/v2/fins/earnings-date` | 未実施 |
| 10 | 信用取引残高 | **可能性あり**(J-Quants `/v2/markets/margin-interest`が専用エンドポイントとして存在することを確認済み。無料プランでの提供有無・遅延日数は未確認) | J-Quants `/v2/markets/margin-interest` | 未実施 |
| 11 | 株式分割・増資・希薄化 | **可能性あり**(EDINETの臨時報告書・有価証券報告書に記載。構造化データとして機械判読できるかは未確認) | EDINET XBRL | 未実施(現状は`execution_model.detect_price_reset_ratio`による価格跳躍からの近似のみ) |
| 12 | 浮動株関連情報 | **不明**(J-Quants `/v2/markets/short-sale-report`が需給の補助情報になる可能性はあるが、浮動株比率そのものを直接提供するエンドポイントは本調査で確認できなかった) | J-Quants `/v2/markets/short-sale-report`(補助情報のみ) | 未実施 |
| — | 市場コンセンサス(アナリスト予想) | **確認済み・取得不可**(EDINET・J-Quantsのいずれにも存在しない。DATA_SOURCE_MATRIX.mdで確認済み、TradingView `request.financial()`のみが唯一の候補だがPython統合は未実装) | — | 恒久的に取得不可(無料プランの限界ではなく、データ自体が存在しない) |

## 時価総額(50-300億円)の過去時点スクリーニング実装方針

指示書「過去の発行済株式数と当時の株価に基づき、今日時点の値を遡及適用しない」に
対応するため、以下の計算方式を実装する(J-Quants実接続後):

```
時価総額(当時) = 当時の終値(既存のYahoo Finance実データ) × 当時の発行済株式数
                  (J-Quants /v2/fins/summary または EDINETのXBRL)
```

現時点では発行済株式数の過去時点データに未接続のため、**この計算はまだ実行していない**
(DATA_CONNECTION_GUIDE.md 5章)。接続後も、分割・併合をまたぐ期間は株数の比率調整が
必要であり、`execution_model.is_plausible_split_ratio`で検出した比率との整合性を
確認する。

## 有料プランとの比較(無料プランで取得できない可能性が高い項目について)

| 項目 | 必要性 | 想定コスト | 取得可能期間 | 代替手段 |
|---|---|---|---|---|
| J-Quants Light以上(履歴5〜10年) | 点時点市場区分・財務データを無料プランの2年超に拡張する場合に必要 | ¥1,650/月(Light)〜¥16,500/月(Premium) | 5年(Light)〜全期間(Premium) | 無料プランの2年分のみで妥協し、それ以前は検証対象外にする |
| TDnetDBS(有料開示アーカイブ) | 複数年の開示タイミング(戦略A・Cの材料発表時刻)の後ろ向き検証に必要 | ¥36,740/月(税込) | 過去5年 | 無料ページ(直近31〜45日)のみに限定し、長期検証は見送る |
| TradingView `request.financial()`経由の市場コンセンサス | 戦略Aの市場予想比サプライズを正式に測るために必要(現状は恒久的にNone) | 既存のTradingView Premium契約で利用可能(追加コストなし) | 銘柄・期間による制約あり、Pine Script内限定でPythonへの公式エクスポートは未確認 | 市場コンセンサス無しで会社予想比サプライズのみを戦略Aの正式な判定対象とする(現状の方針を継続) |

**いずれの有料プランも、本セッションでは契約・課金を行っていない**(指示書「無断契約・
課金は禁止」に従う)。契約の是非は本人が判断する。

## まとめ

- 本レポートの「取得可否」列は文書調査(DATA_SOURCE_MATRIX.md、J-Quants公式クイック
  スタート)に基づく見積もりであり、**実際にAPIキーで取得できるかどうかはまだ確認して
  いない**。
- 実測によるカバレッジ・欠損率の更新は、本人が`setup_credentials.ps1`でキーを設定した
  後、次回セッションで実施する。
- 市場コンセンサス(アナリスト予想)だけは「プランに関わらず取得不可」と確認済みの
  唯一の項目であり、有料プランへの移行でも解決しない。
