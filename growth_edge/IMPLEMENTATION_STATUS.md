# IMPLEMENTATION_STATUS.md — 実装状況(2026-12-02、Ver.8.3)

凡例: ✅実データで動作 / 🟡実装済みだがデータ未接続または標本不足 / ⬜未実装

| ファイル | 状態 | 備考 |
|---|---|---|
| config.yaml | ✅ | 指示書の暫定値をそのまま転記 |
| data_fetch.py | ✅ | Ver.7.5とは独立の長期日足取得(589/590銘柄) |
| data_accumulate.py | ✅ | 日足差分更新・分足継続蓄積。定期自動実行は未設定(本人判断) |
| market_cap.py | ✅(今日時点のみ、取得率16.8%で停滞) | finance.yahoo.co.jpから時価総額・発行済株式数を取得。**Ver.8.3でアトミック書込み+cp932クラッシュ修正** |
| tdnet.py | ✅(直近約45日のみ) **Ver.8.3で拡張** | 開示タイトルからの方向性判定(`classify_direction`、上方修正/下方修正等のキーワード)を追加 |
| market_calendar.py | ✅ **New (Ver.8.3)** | 東証の引け時刻(2024-11-05に15:00→15:30変更)を日付に応じて正しく判定 |
| edinet_client.py | ✅(テンプレート、キー未接続) **New (Ver.8.3)** | APIキー無しでも例外処理まで動作確認済み。登録後に接続する前提 |
| jquants_client.py | ✅(テンプレート、認証未接続) **New (Ver.8.3)** | 同上。point-in-time市場区分取得の変換関数(universe.build_point_in_time_universe)と連携 |
| universe.py | ✅(今日時点の実時価総額まで対応) **Ver.8.3で拡張** | `build_point_in_time_universe`を追加(J-Quants接続後の生存者バイアス解消用スキーマ) |
| data_audit.py | ✅ | 実行可能なデータ監査(python data_audit.py) |
| sensitivity_analysis.py | ✅(Ver.8.1〜8.2の遺産、正式判定には使わない) | 静的ホールドアウト分割は再利用せず、プールされたウォークフォワード(strategy_b_comparison.py)が正式な検証方法 |
| strategy_b_comparison.py | ✅ **New (Ver.8.3)** | B1〜B5の比較、ダウ理論・地合い(2指数)・支持線の個別検証、停止あり/なし比較、資金稼働率・二重ベンチマークを一括実行 |
| technicals.py | ✅ **Ver.8.3で拡張** | VCP値幅収縮スコア(`volatility_contraction_score`)、VWAP日次近似(`daily_vwap_proxy`)を追加 |
| breakout.py (戦略B) | ✅ **Ver.8.3で拡張** | VCPフィルタ(`require_vcp`)・支持線フィルタ(`require_near_support`)・VWAP近似押し目(`pullback_target`)を追加 |
| backtest.py | ✅ **Ver.8.3で大幅修正** | トレーリングストップの未来情報混入を修正、mark-to-market資産曲線、信用余力チェック、正式値幅制限テーブルとの連携、ダウ理論フィルタ、プールされたウォークフォワード用の軽量化 |
| execution_model.py | ✅ **Ver.8.3で大幅修正** | 東証の正式な価格帯別値幅制限テーブルを実装(近似ヒューリスティックから置き換え)、ギャップダウンの値幅制限下限クランプ |
| earnings_momentum.py (戦略A) | 🟡(実イベント6件のみ、方向性考慮後も結果不変) | market_calendar.py連携、方向性考慮フィルタ(exclude_downward)を追加。結果は変わらず全敗(標本中の下方修正は1件のみで、ギャップ条件を満たしていなかった) |
| theme_momentum.py (戦略C) | 🟡 | market_calendar.py連携のみ。公式材料発表時刻データは依然未接続 |
| fundamentals.py | 🟡 | 変更なし。会社予想比/市場予想比の区別は元から分離済み(surprise_pct_vs_guidance/consensus) |
| supply_demand.py | 🟡 | 変更なし |
| scoring.py | ✅(欠損明示) | 変更なし |
| risk_manager.py | ✅ **Ver.8.3で拡張** | `margin_multiple`(信用余力上限)を追加 |
| walk_forward.py | ✅ **Ver.8.3で拡張** | `pool_metrics`(複数窓の取引をプールした統計)を追加。正式な検証方法として格上げ |
| monte_carlo.py | ✅ **Ver.8.3で拡張** | ブロックブートストラップ(`block_size`)、ギャップリスク・ストレステスト(`gap_risk_prob`)を追加 |
| report.py | ✅ | パイプライン一括実行(探索的検証、backtest_report_autogen.mdへ出力) |
| tests/ | ✅ | 75件、全て合格(python -m unittest discover -s tests) |
| pine/ | 🟡 | 変更なし。TradingViewへの追加は本人操作が必要 |

## Ver.8.3実装監査で見つかった問題と対処(BACKTEST_REPORT.md 1章に詳細)

- トレーリングストップの未来情報混入(修正済み)
- 東証引け時刻の歴史的変更への対応漏れ(修正済み)
- 値幅制限が近似ヒューリスティックだった(正式テーブルに置き換え済み)
- mark-to-market資産曲線が無く最大DDを過小評価していた(修正済み)
- 信用余力チェックが無かった(追加済み)
- チェックポイント保存が非アトミックだった(修正済み)
- 回路遮断器の警告メッセージがcp932環境でクラッシュする潜在バグ(修正済み)
- HTTP 500をIPブロックと断定していた過大な推測(表現を修正)

## 未実施(データ不足・標本不足のため)

- 戦略A・Cの統計的に十分な標本での実データバックテスト
- 時価総額(50-300億円)フィルタの**過去時点**への適用、および全銘柄カバレッジ
- 分足(1分・5分・15分)バックテスト、複数時間軸比較
- 需給分析あり・なしの比較(需給の大半の要素が未接続)
- B4(VCP)・ダウ理論・支持線フィルタの統計的に十分な標本での検証(いずれも標本極小)
- EDINET・J-Quantsの実データ接続(登録が本人判断待ち)
