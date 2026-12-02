# NEXT_ACTIONS.md — 本人の登録・判断が必要な項目(2026-12-03、Ver.8.4更新)

## 登録が必要な項目(最重要、本人のみ可能・本セッションでは未実施)

1. **EDINET APIキー登録**(無料、実名+SMS認証)。
   `https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1`。
   手順の詳細はDATA_CONNECTION_GUIDE.md 1章。
2. **J-Quantsアカウント登録**(無料プランでも登録必須)。`https://jpx-jquants.com/`。
   同上、DATA_CONNECTION_GUIDE.md 1章。
3. 取得したAPIキーは`growth_edge/.env`(Git管理対象外)に保存する
   (`EDINET_API_KEY=...`、`JQUANTS_ID_TOKEN=...`)。

## 登録後に確認すべきこと(DATA_CONNECTION_GUIDE.md 4章に詳細)

4. 実際のAPIレスポンス形式がテンプレートの想定と一致するか確認する。
5. J-Quants無料プランの「直近12週エンバーゴ」の正確な起点を確認する。
6. EDINETのXBRLタグ名(発行済株式数等)を実際の書類で確認し、パーサーを完成させる。

## 未確認の制度詳細(本人による1次資料確認を推奨)

7. **値幅制限拡大(2〜4倍)の正確な規則**。
   `execution_model.expanded_price_limit_band()`は「2日連続ストップなら4倍」という
   簡略化した規則のみを実装しており、backtest.pyの本体にはまだ統合していない
   (EXECUTION_AUDIT.md 4.1節)。正確な倍率表を確認後、統合するかどうかを判断する。
8. **信用取引の保証金率・制度信用/一般信用の区別**。
   margin_multiple=3.3は暫定値であり、SBI証券の実際の規制とは区別する
   (指示書の指摘通り)。実際の契約プランに合わせて更新する。
9. **基準値段の変更(分割・増資)の正確な調整方法**。
   `execution_model.detect_price_reset_ratio()`は価格の跳躍から比率を逆算する近似。

## 検証方法・結果に関する判断

10. **B4c(VCP+20日高値ブレイク)は探索的診断で最も有望(PF1.95、20取引)だが、
    標本不足のため採用していない。** より長期間のデータ取得後に再検証する価値がある
    (VCP_VALIDATION_REPORT.md)。
11. **戦略Bの正式な連続運用バックテストはPF1.36まで改善したが依然未達。**
    (EXECUTION_AUDIT.md 3章)。
12. B2(60日高値ブレイク)は優先度を下げたまま維持している(削除していない)。

## TradingView Premiumに関する操作(本人のみ可能、継続)

13. `growth_edge/pine/GrowthEdge_Breakout_v8.pine`をTradingViewに追加する。

## 実装の継続

14. バックテスト採用基準(PF1.5以上等)を満たしていないため、**現状のロジックでの
    実運用は推奨しない**。
15. 戦略Cの政府・政策発表データ源は依然未確定(DATA_AUDIT.md 1.5c)。
16. finance.yahoo.co.jpからの時価総額取得は16.8%で停滞したまま
    (これ以上の連続アクセスは推奨しない)。
