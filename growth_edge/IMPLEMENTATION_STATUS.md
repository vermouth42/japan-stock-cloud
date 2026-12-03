# IMPLEMENTATION_STATUS.md — 実装状況(2026-12-04、Ver.8.5)

凡例: ✅実データで動作 / 🟡実装済みだがデータ未接続または標本不足 / ⬜未実装

| ファイル | 状態 | 備考 |
|---|---|---|
| config.yaml | ✅ | 指示書の暫定値をそのまま転記 |
| data_fetch.py / data_accumulate.py | ✅ | Ver.7.5とは独立。変更なし |
| market_cap.py | ✅(今日時点のみ、取得率16.8%で停滞) | 変更なし |
| tdnet.py | ✅(直近約45日のみ) | 変更なし |
| market_calendar.py | ✅ | 変更なし(Ver.8.4で拡張済み) |
| edinet_client.py | ✅(テンプレート、キー未接続) | 変更なし(Ver.8.4でenv対応済み) |
| jquants_client.py | ✅(テンプレート、キー未接続) **Ver.8.5で全面書き直し** | v1(メール+パスワード→トークン交換)前提から、公式クイックスタート直接確認により判明したv2(`x-api-key`ヘッダー認証、`https://api.jquants.com/v2`)前提へ移行。`get_listed_info`等7関数を新エンドポイント一覧に対応 |
| setup_credentials.ps1 | ✅ **New (Ver.8.5)** | `EDINET_API_KEY`・`JQUANTS_API_KEY`を本人が自分のPowerShellで非表示入力する専用スクリプト。`.env`のgit-ignore確認・既存値の上書き確認を含む |
| env_config.py | ✅ | 変更なし(Ver.8.4新設) |
| universe.py | ✅(今日時点の実時価総額まで対応) | 変更なし |
| data_audit.py | ✅ | 変更なし |
| sensitivity_analysis.py | 🟡(Ver.8.1〜8.2の遺産) | 静的ホールドアウトは正式な判定には使わない(継続) |
| walk_forward.py | ✅ | 変更なし(Ver.8.4で拡張済み) |
| strategy_b_comparison.py | ✅ **Ver.8.5で再実行、ロック有無の比較を確認** | B1のみhalt-on/off間でわずかに取引数が異なる(69対73)、他は一致 |
| vcp_validation.py | ✅ **Ver.8.5で再実行、Ver.8.4と完全一致を確認** | B1〜B4系統の数値に変化なし(BACKTEST_V85_REPORT.md 4.2節) |
| technicals.py | ✅ | 変更なし(Ver.8.4で大幅修正済み) |
| breakout.py (戦略B) | ✅ | 変更なし |
| backtest.py | ✅ **Ver.8.5で追加監査・修正** | 値幅制限ロック方向判定(上下両対応)・新規建玉への日中ロック伝播・含み損益を反映したサイジング(`equity_for_sizing`)・欠損日の直前値carry forward(`last_known_close`)・分割比率の妥当性検証連携・ウィンドウ末尾の約定不能建玉の区別・カレンダー日ベース信用金利を実装(BACKTEST_V85_REPORT.md) |
| execution_model.py | ✅ **Ver.8.5で拡張** | `is_locked_at_limit`に`direction`パラメータ追加、`_TYPICAL_SPLIT_RATIOS`・`is_plausible_split_ratio`を新設 |
| risk_manager.py | ✅ | 変更なし |
| monte_carlo.py | ✅ **Ver.8.5でフィールド名変更** | `median_sessions_to_target`→`median_trades_to_target`に改名(取引回数と営業日数の混同を避ける)、`estimated_calendar_days_to_target`を新設 |
| earnings_momentum.py (戦略A) | 🟡(実イベント8件のみ) | 変更なし。市場コンセンサスは構造的にデータ源無し |
| theme_momentum.py (戦略C) | 🟡 | 変更なし。官公庁発表データパイプライン未着手 |
| report.py | ✅ **Ver.8.5で文言修正** | モンテカルロ出力ラベルを`median_trades_to_target`対応に修正 |
| tests/ | ✅ | 110件、全て合格(python -m unittest discover -s tests) |
| EXECUTION_AUDIT.md / DATA_CONNECTION_GUIDE.md / VCP_VALIDATION_REPORT.md | ✅ | DATA_CONNECTION_GUIDE.mdはVer.8.5でv2認証方式に全面訂正。他2件はVer.8.5追記のみ |
| API_CONNECTION_REPORT.md / DATA_COVERAGE_REPORT.md / BACKTEST_V85_REPORT.md | ✅ **New (Ver.8.5)** | 指示書7章の新規成果物 |

## Ver.8.5で実施した主な変更

- EDINET・J-Quantsの本人登録完了を受け、J-Quants APIの実際の認証方式(v2・x-api-key)を
  公式クイックスタートの直接取得で確認し、`jquants_client.py`を全面書き直しした
  (API_CONNECTION_REPORT.md)。
- 認証情報入力用の`setup_credentials.ps1`を新設した(本人が自分のターミナルで実行する
  必要があり、本セッションでは未実行)。
- バックテストエンジンの追加監査7項目(値幅制限ロックの方向別判定、含み損益を反映した
  サイジング、欠損日の価格carry forward、分割比率の妥当性検証、カレンダー日信用金利等)
  を実装・単体テストで検証した(BACKTEST_V85_REPORT.md)。
- モンテカルロの「取引回数」と「カレンダー日数」を明確に区別するフィールド名変更を行った。

## 未実施(データ不足・標本不足・本人操作待ちのため)

- 実際のEDINET・J-QuantsのAPI通信テスト(`.env`へのキー設定が本人操作待ち)。
- 戦略A・Cの統計的に十分な標本での実データバックテスト。
- 時価総額(50-300億円)フィルタの過去時点への適用、全銘柄カバレッジ(16.8%で停滞)。
- 値幅制限拡大(2〜4倍)・基準値段調整の正確な規則の1次資料確認。
- 戦略Cの官公庁・公式材料発表データパイプライン(未着手)。
- B4(VCP)・B4c(VCP+20日高値)の統計的に十分な標本での検証。
