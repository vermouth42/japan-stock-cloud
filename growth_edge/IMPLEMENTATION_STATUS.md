# IMPLEMENTATION_STATUS.md — 実装状況(2026-12-05、Ver.8.6)

凡例: ✅実データで動作 / 🟡実装済みだがデータ未接続または標本不足 / ⬜未実装

| ファイル | 状態 | 備考 |
|---|---|---|
| config.yaml | ✅ | 変更なし |
| data_fetch.py / data_accumulate.py | ✅ | Ver.7.5とは独立。変更なし |
| market_cap.py | ✅(今日時点のみ、取得率16.8%で停滞) | 変更なし。J-Quantsの`MktCap`列により今後不要になる可能性あり(DATA_COVERAGE_REPORT.md) |
| tdnet.py | ✅(直近約45日のみ) | 変更なし |
| market_calendar.py | ✅ | 変更なし |
| edinet_client.py | ✅(テンプレート、本人ログイン不可のため当面未使用) | 変更なし。パイプラインから一切importされていないことを確認(構造的にEDINET任意) |
| jquants_client.py | ✅ **実データで動作確認済み(Ver.8.6)** | v2実通信をテストし、実際の短縮カラム名に合わせて全面書き直し。レート制限(5回/分)・ディスクキャッシュ・429リトライを実装 |
| setup_credentials.ps1 | ✅ **Ver.8.6で修正** | PowerShell 5.1対応(Parser.ParseFileで構文エラー0件確認)・表示文言ASCII化・JQUANTS_API_KEYのみで起動可能・EDINET_API_KEY任意化・BOM無し書き込みに修正 |
| env_config.py | ✅ **Ver.8.6でBOM対応** | `encoding="utf-8-sig"`に変更(本人の実際の`.env`でBOM混入による読み込み失敗を発見・修正) |
| universe.py | ✅ **Ver.8.6で拡張** | `market_cap_jpy_by_code_from_daily_bars()`を新設(J-QuantsのMktCap列から過去時点の時価総額を取得、先読み防止込み) |
| data_audit.py | ✅ | 変更なし |
| sensitivity_analysis.py | 🟡(Ver.8.1〜8.2の遺産) | 変更なし |
| walk_forward.py | ✅ | 変更なし |
| strategy_b_comparison.py / vcp_validation.py | ✅ | 変更なし(Ver.8.5で再確認済み、backtest.py自体に変更が無いため再実行は不要) |
| technicals.py / breakout.py | ✅ | 変更なし |
| backtest.py / execution_model.py | ✅ | **Ver.8.6で変更なし**(Ver.8.5の追加監査7項目をそのまま継続、全テスト合格を確認) |
| risk_manager.py / monte_carlo.py | ✅ | 変更なし |
| earnings_momentum.py (戦略A) | 🟡(実イベント8件のみ) | 変更なし。J-Quants `/fins/summary`の会社予想データで拡張できる可能性があるが本ラウンドでは未着手(NEXT_ACTIONS.md) |
| theme_momentum.py (戦略C) | 🟡 | 変更なし |
| report.py | ✅ | 変更なし(backtest.py本体が変わっていないため、結果はVer.8.5と同一) |
| tests/ | ✅ | 115件、全て合格(python -m unittest discover -s tests) |
| API_CONNECTION_REPORT.md / DATA_COVERAGE_REPORT.md | ✅ **Ver.8.6で全面更新** | 文書調査(Ver.8.5)から実通信結果(Ver.8.6)へ更新 |
| BACKTEST_V86_REPORT.md | ✅ **New (Ver.8.6)** | 指示書7章の新規成果物 |

## Ver.8.6で実施した主な変更

- EDINETを必須依存から除外し、J-Quants単独で開発・検証を進める構成に変更した。
- 本人の実際のJ-Quants APIキーで実通信を行い、無料プランで取得可能/不可能な
  エンドポイントを確定した(API_CONNECTION_REPORT.md)。
- `.env`のBOM混入による変数読み込み失敗を発見・修正した(D35、再発防止テスト追加)。
- `jquants_client.py`を実際のv2レスポンス仕様(短縮カラム名)に合わせて全面書き直し、
  レート制限・キャッシュ・429リトライを実装した。
- `setup_credentials.ps1`をPowerShell 5.1対応・ASCII表示・EDINET任意化に修正した。
- 時価総額の過去時点取得を、J-Quantsの`MktCap`列を直接使う方式に簡略化した。

## 未実施(データ不足・標本不足・時間制約のため)

- 全597グロース銘柄への時価総額フィルタの完全適用(無料プランのレート制限5回/分
  により、全銘柄・全履行期間の取得には長時間を要する。BACKTEST_V86_REPORT.md参照)。
- 戦略A・Cの統計的に十分な標本での実データバックテスト(未着手、継続課題)。
- 株式分割・増資・希薄化の構造化データ取得(未実測、DATA_COVERAGE_REPORT.md)。
- 値幅制限拡大(2〜4倍)・基準値段調整の正確な規則の1次資料確認(継続課題)。
- B4(VCP)・B4c(VCP+20日高値)の統計的に十分な標本での検証。
