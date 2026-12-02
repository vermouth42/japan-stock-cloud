# IMPLEMENTATION_STATUS.md — 実装状況(2026-12-03、Ver.8.4)

凡例: ✅実データで動作 / 🟡実装済みだがデータ未接続または標本不足 / ⬜未実装

| ファイル | 状態 | 備考 |
|---|---|---|
| config.yaml | ✅ | 指示書の暫定値をそのまま転記 |
| data_fetch.py / data_accumulate.py | ✅ | Ver.7.5とは独立。変更なし |
| market_cap.py | ✅(今日時点のみ、取得率16.8%で停滞) | 変更なし |
| tdnet.py | ✅(直近約45日のみ) | 変更なし |
| market_calendar.py | ✅ **Ver.8.4で拡張** | 休場日判定(`is_market_holiday`)・取引時間区分(`session_at`)・翌営業日計算を追加。昼休み廃止という誤記を訂正 |
| edinet_client.py / jquants_client.py | ✅(テンプレート、キー未接続) **Ver.8.4で拡張** | `.env`からの読み込み(env_config.py)に対応 |
| env_config.py | ✅ **New (Ver.8.4)** | APIキーを環境変数または`.env`(Git管理対象外)から読み込む共通ユーティリティ |
| universe.py | ✅(今日時点の実時価総額まで対応) | 変更なし |
| data_audit.py | ✅ | 変更なし |
| sensitivity_analysis.py | 🟡(Ver.8.1〜8.2の遺産) | 静的ホールドアウトは正式な判定には使わない(継続) |
| walk_forward.py | ✅ **Ver.8.4で拡張** | `generate_train_test_windows`/`run_train_test_walk_forward`/`pool_train_test_metrics`を追加。学習期間・検証期間・次ロールへの移行を明示 |
| strategy_b_comparison.py | ✅(探索的診断として再定義) | Ver.8.3時点の内容。新しいプール方式(walk_forward.py)と並存 |
| vcp_validation.py | ✅ **New (Ver.8.4)** | B1〜B4系統の比較、VCP+出来高収縮/52週高値/支持線/ダウ理論/押し目反発の個別検証 |
| technicals.py | ✅ **Ver.8.4で大幅修正** | `analyze_vcp`(段階的収縮の正しい判定)を追加。`volatility_contraction_score`は後方互換のみ |
| breakout.py (戦略B) | ✅ **Ver.8.4で拡張** | `require_vcp`が`analyze_vcp`の全区間判定を使うよう修正。`require_vcp_volume`を追加 |
| backtest.py | ✅ **Ver.8.4で全面改修** | 処理順序を指示書の6段階に厳密化(EXECUTION_AUDIT.md)。同一銘柄重複防止・合計リスク4%超過防止・信用余力超過防止・基準値段変更対応・ウィンドウ末尾の強制決済を実装 |
| execution_model.py | ✅ **Ver.8.4で全面訂正** | 値幅制限テーブルを公式データに置き換え。`detect_price_reset_ratio`・`expanded_price_limit_band`・`is_locked_at_limit`を追加 |
| risk_manager.py | ✅ | margin_multiple(暫定値、SBI証券の実規制とは区別)に関する注記を追加 |
| monte_carlo.py | ✅ **Ver.8.4で拡張** | `run_monte_carlo_compounding`(R倍率ベースの複利モデル)を追加 |
| earnings_momentum.py (戦略A) | 🟡(実イベント6件のみ) | market_calendar.pyの拡張を反映 |
| theme_momentum.py (戦略C) | 🟡 | 同上 |
| report.py | ✅ | 正式な連続運用バックテストとして再定義(0章参照) |
| tests/ | ✅ | 101件、全て合格(python -m unittest discover -s tests) |
| EXECUTION_AUDIT.md / DATA_CONNECTION_GUIDE.md / VCP_VALIDATION_REPORT.md | ✅ **New (Ver.8.4)** | 指示書7章の新規成果物 |

## Ver.8.4実装監査で見つかった問題と対処(EXECUTION_AUDIT.md参照)

- 当日の決済による確定損益を同日の新規発注のサイジングに使っていた処理順序の誤り(最重要、修正済み)
- 値幅制限テーブルが記憶による再構成で、最初の2段以外ほぼ全て誤っていた(公式データに置き換え済み)
- 同一銘柄の重複建玉・合計予定リスク4%超過・信用余力超過が未防止だった(防止済み)
- ウィンドウ末尾の未決済建玉の境界処理が新しい処理順序でも正しく機能することを確認
- VCPの値幅収縮判定が最初と最後の区間だけの比較だった(全区間判定に修正)
- 「昼休みの廃止」という誤った説明文(訂正済み、ロジック自体は元から正しかった)

## 未実施(データ不足・標本不足のため)

- 戦略A・Cの統計的に十分な標本での実データバックテスト
- 時価総額(50-300億円)フィルタの過去時点への適用、全銘柄カバレッジ(16.8%で停滞)
- 値幅制限拡大(2〜4倍)・基準値段調整の正確な規則の1次資料確認
- EDINET・J-Quantsの実データ接続(登録が本人判断待ち)
- B4(VCP)・B4c(VCP+20日高値)の統計的に十分な標本での検証
