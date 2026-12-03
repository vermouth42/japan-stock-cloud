# PROJECT_HANDOVER.md — ChatGPTとの引継資料(Ver.8.5、2026-12-04)

## これは何か
日本株分析 Ver.8.0〜8.5 GROWTH EDGE の実装。初期資金100万円→1,000万円を目指す
東証グロース市場の小型株短期売買分析システムを、既存Ver.7.5 CLOUD-LITE(ルートの
prices.csv等)を変更せずにgrowth_edge/内に構築した。**Ver.8.5は実データ接続・データ
蓄積・バックテストの追加監査を最優先とした回**で、本人がEDINET・J-Quantsの無料登録を
完了させたことを受け、J-Quants APIの実際の認証方式を確認し直し、バックテストエンジンの
さらなる精度向上(値幅制限ロック・含み損益・分割検証等)を実施した。

## 最初に読むべき順序
1. **API_CONNECTION_REPORT.md**(新設) — EDINET・J-Quants接続状況、J-Quants v1→v2の訂正
2. **DATA_COVERAGE_REPORT.md**(新設) — データ項目別の取得可能性、有料プラン比較
3. **BACKTEST_V85_REPORT.md**(新設) — バックテストエンジンの追加監査7項目、結果比較
4. EXECUTION_AUDIT.md(Ver.8.4) / DATA_CONNECTION_GUIDE.md(Ver.8.5で訂正) — 処理順序修正の経緯
5. VCP_VALIDATION_REPORT.md — VCP(戦略B4)の重点検証(Ver.8.5で再確認、数値変化なし)
6. BACKTEST_REPORT.md — 全体のサマリーと検証方法の正式な位置づけ
7. DATA_AUDIT.md / IMPLEMENTATION_STATUS.md / DECISION_LOG.md / NEXT_ACTIONS.md

## Ver.8.5での主な進展

- **J-Quants APIの認証方式を訂正した**: Ver.8.3〜8.4は「メール+パスワード→
  refreshToken→idToken」というv1相当の認証を想定していたが、本人の実際の登録完了を
  受けて公式クイックスタートページを直接取得した結果、**現行のv2 API
  (`https://api.jquants.com/v2`)はトークン交換を行わず、発行済みAPIキーを
  `x-api-key`ヘッダーに載せるだけの単純な方式**であることを確認した。
  `jquants_client.py`を全面書き直しし、関連ドキュメントを訂正した。
- **認証情報の安全な入力スクリプト(`setup_credentials.ps1`)を新設した**。
  画面非表示入力・git-ignore確認・既存値の上書き確認を実装し、本人が自分の
  ターミナルで実行する(Claude Codeのツール呼び出しは対話入力を受け付けられないため、
  構造的にこの方式以外では安全に実装できない)。
- **バックテストエンジンに7項目の追加監査・修正を実施した**: 値幅制限ロックの
  方向別判定(上方向=新規buy不可、下方向=決済sell不可)、新規建玉への日中ロック
  伝播、含み損益を反映した信用余力・サイジング、欠損日の直前値carry forward、
  分割比率の妥当性検証(典型比率との近さ)、ウィンドウ末尾の約定不能建玉の区別、
  カレンダー日ベースの信用金利。詳細はBACKTEST_V85_REPORT.md。
- **上記の追加修正は、正式な連続運用バックテストのheadline数値を実質的に変えなかった
  (PF1.36→1.3556、DD10.27%→10.28%、取引数27件、不変)。** これはこのデータセット・
  期間では追加修正が対象とするエッジケースがほとんど発生しなかったためであり、
  成績を良く見せるための調整を避けた正直な結果である。
- **モンテカルロの「取引回数」と「カレンダー日数相当」を明確に区別するフィールド名
  変更を行った**(`median_sessions_to_target`→`median_trades_to_target`、
  `estimated_calendar_days_to_target`を新設)。
- `vcp_validation.py`・`strategy_b_comparison.py`をVer.8.5の修正済みエンジンで
  再実行し、Ver.8.4との一致を確認した(VCP_VALIDATION_REPORT.md)。

## 一言要約(変わらず重要)

- **実際のAPI通信テストは未実施**: 本人がEDINET・J-Quantsの登録を完了させたが、
  APIキーの`.env`への設定は本人が自分のターミナルで`setup_credentials.ps1`を実行する
  必要があり、本セッションでは行えていない。次回セッションで実データ接続テストを
  行う(NEXT_ACTIONS.md最優先項目)。
- 市場コンセンサス(アナリスト予想)はEDINET・J-Quantsのいずれにも存在しない
  (有料プランでも解決しない、DATA_COVERAGE_REPORT.md)。
- **現状のロジックでの実運用は推奨しない**(暫定採用基準4項目全て未達、変更なし)。

## 既存Ver.7.5との関係
Ver.7.5は一切変更していない。

## 未統合ブランチの扱い
変更なし(DATA_AUDIT.md 1.4)。
