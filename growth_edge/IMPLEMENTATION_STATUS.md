# IMPLEMENTATION_STATUS.md — 実装状況(2026-12-07、Ver.8.9)

凡例: ✅実データで動作 / 🟡実装済みだがデータ未接続または標本不足 / ⬜未実装

| ファイル | 状態 | 備考 |
|---|---|---|
| config.yaml | ✅ | 変更なし |
| data_fetch.py / data_accumulate.py | ✅ | Ver.7.5とは独立。変更なし |
| market_cap.py | ✅(今日時点のみ、取得率16.8%で停滞) | 変更なし |
| security_codes.py | ✅ **New (Ver.8.8)** | 内部共通コード(発行体コード)の正規化・相互変換。5桁コードの器種区分(末尾"0"=普通株式)を実データで検証(単体テスト12件) |
| tdnet.py | ✅ **Ver.8.8で訂正** | Ver.8.7の誤った規則(英字の有無)をsecurity_codes.pyベースの正しい規則(器種区分)に訂正 |
| market_calendar.py | ✅ | 変更なし |
| edinet_client.py | ✅(テンプレート、本人ログイン不可のため当面未使用) | 変更なし |
| jquants_client.py | ✅ **Ver.8.8で機能強化** | キャッシュTTL判定を当日・将来日・直近訂正期間・確定済みの4段階に再設計。None値パラメータによるキャッシュキーのずれを修正 |
| jquants_bulk_fetch.py | ✅ **Ver.8.8で拡張** | masterスナップショットを月次→週次に格上げ。財務サマリー一括取得・取引カレンダー照合関数を追加 |
| jquants_bulk_fetch_v88.py | ✅ **New (Ver.8.8)、全取得完了** | 週次master・新規取引日・財務サマリーのオーケストレーション。日足・週次master・財務サマリー全て完了(エラー0件、DATA_COMPLETION_REPORT.md) |
| jquants_backtest_build.py | ✅ | Ver.8.7から継続。戦略B3の初回J-Quants実データバックテストの基盤。普通株式フィルタ・load_progress_dates()の不具合修正を追加 |
| jquants_strategy_b_matrix.py | ✅ **New (Ver.8.8)** | 戦略B全変種(B1/B2/B3/B4/B4c/B6/B7/B8)+相対強度・出来高・MA・ATRの追加効果比較。普通株式のみに限定(STRATEGY_B_REPORT.md) |
| strategy_a_fundamentals.py | ✅ **New (Ver.8.8)** | 会社予想比サプライズ・上方修正・前年同期比・加速判定のイベント抽出(単体テスト7件、実データ1銘柄で検証済み) |
| jquants_strategy_a_build.py | ✅ **New (Ver.8.8)、全銘柄実行完了** | 決算イベント+株価反応(初動・翌営業日・3/5営業日)の統合。全市場4,110銘柄・37,588件のイベントを抽出し、点時点ユニバースで2,712件を検証(STRATEGY_A_REPORT.md、不採用) |
| setup_credentials.ps1 | ✅ **Ver.8.8で追加確認** | .envの既存Git追跡状態も確認するチェックを追加(.gitignoreは将来の追加のみ防ぐため、別の必要条件として) |
| env_config.py | ✅ | 変更なし |
| universe.py | ✅ | Ver.8.7から継続、変更なし |
| technicals.py / breakout.py | ✅ | Ver.8.7から継続、変更なし(新規条件はjquants_strategy_b_matrix.pyから呼び出し) |
| walk_forward.py | ✅ | 変更なし |
| strategy_b_comparison.py / vcp_validation.py | ✅ | 変更なし(Yahoo Finance由来データでの既存比較、Ver.8.7で確認済み) |
| backtest.py / execution_model.py | ✅ | **Ver.8.8で変更なし**。report.py再実行で退行が無いことを確認(PF1.3556、取引数27件、不変) |
| risk_manager.py / monte_carlo.py | ✅ | 変更なし |
| earnings_momentum.py (戦略A、旧) | 🟡(実イベント8件のみ) | 変更なし。strategy_a_fundamentals.pyが実データ版の後継 |
| theme_momentum.py (戦略C) | 🟡 | 変更なし。本ラウンドでも未着手 |
| report.py | ✅ | 変更なし。再実行で結果不変を確認 |
| tests/ | ✅ | 171件、全て合格(python -m unittest discover -s tests) |
| DATA_COMPLETION_REPORT.md / DATA_QUALITY_REPORT.md / BACKTEST_V88_REPORT.md / STRATEGY_A_REPORT.md / STRATEGY_B_REPORT.md / STRATEGY_C_REPORT.md / STRATEGY_COMPARISON_REPORT.md / PAID_DATA_EVALUATION.md | ✅ **New/更新 (Ver.8.8)** | 指示書9章の成果物 |
| audit_export_b3.py | ✅ **New (Ver.8.9)** | 既存ロジック(breakout.py/backtest.py/jquants_backtest_build.py)を無変更で呼び出し、`audit_data/`(Git管理対象外)に監査用データを出力する。51取引・PF1.7592732550521997の完全一致を確認(ドリフト無し) |
| AUDIT_INPUT_MANIFEST.md / STRATEGY_C_DATA_SOURCE_REPORT.md / DATA_EXTENSION_PLAN.md | ✅ **New (Ver.8.9)** | 指示書1〜10章の成果物。戦略A・Bのロジック変更は無し |

## Ver.8.9で実施した主な変更

- Ver.8.8（f4d927e）を独立監査の基準として固定し、戦略A・Bのパラメータ・ロジックは
  一切変更していない。
- B3の取引明細・シグナル履歴・資産推移・停止ログを`audit_data/`(ローカル専用、
  `.gitignore`で除外)に出力し、Ver.8.8の結果との完全一致(ドリフト無し)を確認した。
- 週次masterの進捗ログに重複行があること(データ自体は一致、結果への影響無し)を
  発見し、報告した(修正はログ運用上の改善であり戦略ロジックではないため、
  本ラウンドでは未対応)。
- Pine Script(`GrowthEdge_Breakout_v8.pine`)とPython版B3の間に2件の不一致
  (相対出来高の当日含有、コンソリデーションフィルタの欠落)を発見したが、
  指示書の制約に従い**修正せず報告のみ**とした。
- 戦略Cのデータ源として、経産省・中小機構のRSS/Atomフィード、J-Quants自身の
  TDnetアドオン(`/v2/td/files`・`/v2/td/bulk`)を新たに特定した。
- JPX公式の新規上場・上場廃止・市場変更履歴ページのURLを特定したが、自動フェッチが
  403で拒否されるため本文は未確認(本人による直接確認を推奨)。

## Ver.8.8で実施した主な変更

- 銘柄コード正規化の規則を訂正した(「英字の有無」→「5桁目の器種区分」、実データで検証)。
- masterスナップショットを月次→週次に格上げし、**日足(487営業日)・週次master
  (117件)・財務サマリー(486取引日、全市場)の取得を全て完了した**(エラー0件)。
- キャッシュの確定判定を4段階(当日・将来日・直近訂正期間・確定済み)に再設計した。
- 戦略Bの全変種(B1/B2/B3/B4/B4c/B6/B7/B8)+追加効果をJ-Quants実データ
  (点時点ユニバース、普通株式のみ)で比較した。最大DD停止後の未取引期間を
  明示的に報告した(B1/B2/B6/B7)。
- **戦略A(会社予想比較型)を全市場の実データ(2,712件)で検証し、不採用と
  結論した**(正の期待値を示すカテゴリが見つからなかった)。
- TradingViewの利用規約を直接確認し、Ver.8.7の誤解を招く記述(「追加コスト無しで
  分足を利用できる」)を訂正した(外部Pythonへの持ち出しは規約違反)。
- 認証設定スクリプトに.envの既存Git追跡状態の確認を追加した。

## 未実施(データ不足・標本不足・時間制約のため)

- 戦略Cの統計的に十分な標本での実データバックテスト(未着手、継続課題)。
- 相対強度・カップウィズハンドル・ATR閾値のパラメータ感応度分析。
- コスト増加時の耐性検証、特定銘柄・特定期間への依存度分析。
- 値幅制限拡大(2〜4倍)・基準値段調整の正確な規則の1次資料確認(継続課題)。
- JPX公式の変更履歴ページとの照合(より正確な点時点ユニバースのため)。
