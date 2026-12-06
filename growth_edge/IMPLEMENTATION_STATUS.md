# IMPLEMENTATION_STATUS.md — 実装状況(2026-12-06、Ver.8.7)

凡例: ✅実データで動作 / 🟡実装済みだがデータ未接続または標本不足 / ⬜未実装

| ファイル | 状態 | 備考 |
|---|---|---|
| config.yaml | ✅ | 変更なし |
| data_fetch.py / data_accumulate.py | ✅ | Ver.7.5とは独立。変更なし |
| market_cap.py | ✅(今日時点のみ、取得率16.8%で停滞) | 変更なし |
| tdnet.py | ✅ **Ver.8.7で不具合修正** | コード変換関数が新形式(英字入り)コードを誤って4桁に切り詰める不具合を修正(DATA_QUALITY_REPORT.md 4.2節) |
| market_calendar.py | ✅ | 変更なし |
| edinet_client.py | ✅(テンプレート、本人ログイン不可のため当面未使用) | 変更なし、必須依存から除外(継続) |
| jquants_client.py | ✅ **Ver.8.7で機能強化** | URLエンコード修正、取得統計(stats)、キャッシュ破損対策(原子的書き込み・自動回復)、最新/確定データのTTL区別、`get_subscription_date_range`の重複呼び出し解消。さらにNone値を含むパラメータ辞書がキャッシュキーをずらしてしまう不具合も発見・修正(例: `get_listed_info`経由の呼び出しが`jquants_bulk_fetch.py`が既に取得したキャッシュを再利用できていなかった) |
| jquants_bulk_fetch.py | ✅ **New (Ver.8.7)、全期間取得完了** | 日付単位の全市場取得(銘柄単位より呼び出し回数が少ないことを実測確認)。486営業日・4,646銘柄・エラー0件で完了(DATA_ACQUISITION_REPORT.md) |
| jquants_backtest_build.py | ✅ **New (Ver.8.7)** | J-Quants実データで点時点ユニバース(グロース市場+時価総額50-300億円)を構築し戦略B3をバックテスト。51取引・PF1.7662(BACKTEST_V87_REPORT.md 13章、標本不足のため未採用) |
| setup_credentials.ps1 | ✅ **Ver.8.7で安全性強化** | .env未除外時の即時停止、必須キー空欄時の成功扱い禁止を追加 |
| env_config.py | ✅ | 変更なし(Ver.8.6でBOM対応済み) |
| universe.py | ✅ **Ver.8.7で重大な不具合修正+拡張** | `CODE_PATTERN`が実在する5桁コードを全て拒否していた不具合を修正(DATA_QUALITY_REPORT.md 4.1節)。`market_cap_jpy_by_code_at_open`・`max_staleness_days`・`diff_master_snapshots`を新設 |
| technicals.py | ✅ **Ver.8.7で3指標追加** | `is_year_to_date_high_breakout`・`relative_strength_vs_benchmark`・`detect_cup_with_handle`を新設(単体テスト16件) |
| breakout.py | ✅ **Ver.8.7で拡張** | `breakout_mode="year_to_date"`・`require_cup_with_handle`・`min_relative_strength`パラメータを追加(既存動作との後方互換を確認済み) |
| data_audit.py | ✅ | 変更なし |
| sensitivity_analysis.py | 🟡(Ver.8.1〜8.2の遺産) | 変更なし |
| walk_forward.py | ✅ | 変更なし |
| strategy_b_comparison.py | ✅ **Ver.8.7で新条件を追加して再実行** | B6(120日高値)・B7(年初来高値)・B8(カップウィズハンドル)・相対強度フィルタを追加(STRATEGY_COMPARISON_REPORT.md) |
| vcp_validation.py | ✅ | 再実行し、breakout.py変更後も数値が完全に一致することを確認(退行無し) |
| backtest.py / execution_model.py | ✅ | **Ver.8.7で変更なし**。report.py再実行で退行が無いことを確認(PF1.3556、取引数27件、不変) |
| risk_manager.py / monte_carlo.py | ✅ | 変更なし |
| earnings_momentum.py (戦略A) | 🟡(実イベント8件のみ) | 変更なし。本ラウンドでは未着手(STRATEGY_COMPARISON_REPORT.md 3章) |
| theme_momentum.py (戦略C) | 🟡 | 変更なし。本ラウンドでは未着手 |
| report.py | ✅ | 変更なし。再実行で結果不変を確認 |
| tests/ | ✅ | 139件、全て合格(python -m unittest discover -s tests) |
| DATA_QUALITY_REPORT.md / DATA_ACQUISITION_REPORT.md / STRATEGY_COMPARISON_REPORT.md / PAID_DATA_EVALUATION.md / BACKTEST_V87_REPORT.md | ✅ **New (Ver.8.7)** | 指示書10章の新規成果物 |

## Ver.8.7で実施した主な変更

- EDINETを正式に必須依存から除外した。
- 銘柄コード正規化の重大な不具合を2件発見・修正した(universe.py・tdnet.py)。
  いずれも実データを本格的に使う前に発見できた。
- J-Quants取得処理を最適化した(日付単位 > 銘柄単位、実測で確認)。URLエンコード・
  取得統計・キャッシュ破損対策・TTL区別を実装した。
- 時価総額の単位・算出方法を実データでクロスチェックし、寄付き時点の未来情報防止・
  無期限carry forward禁止を実装した。
- 戦略Bの指標を3つ新設し(年初来高値・相対強度・カップウィズハンドル)、既存の
  比較に追加した。相対強度フィルタが有望な結果を示した(採用はまだ)。
- 認証設定スクリプトの安全性を強化した。
- J-Quants有料プラン・TradingView分足データを公式サイトで直接確認し、Ver.8.6の
  誤った推測(分足はどのプランにも存在しない)を訂正した。
- **J-Quants全期間(486営業日・4,646銘柄)の実データ蓄積を完了した**。
- **この実データで戦略B3の初回バックテストを実行した(51取引、PF1.7662、
  標本不足のため未採用、BACKTEST_V87_REPORT.md 13章)。**

## 未実施(データ不足・標本不足・時間制約のため)

- J-Quants由来バックテスト(13章)の学習/検証分離・パラメータ感応度分析による
  頑健性のさらなる検証。
- 戦略A・Cの統計的に十分な標本での実データバックテスト(未着手、継続課題)。
- 相対強度・カップウィズハンドルのパラメータ感応度分析。
- 値幅制限拡大(2〜4倍)・基準値段調整の正確な規則の1次資料確認(継続課題)。
- 株式分割・増資・希薄化の構造化データ取得(未実測)。
