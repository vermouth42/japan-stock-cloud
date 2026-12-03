# NEXT_ACTIONS.md — 本人の登録・判断が必要な項目(2026-12-04、Ver.8.5更新)

## 最優先・今すぐ本人のみ可能な操作

1. **`growth_edge/setup_credentials.ps1`を本人のPowerShellターミナルで実行する。**
   EDINET・J-Quantsの登録は既に完了しているため、残っているのは発行済みのAPIキーを
   このプロジェクトの`.env`に安全に保存する作業のみ。
   ```
   cd growth_edge
   powershell -ExecutionPolicy Bypass -File .\setup_credentials.ps1
   ```
   `EDINET_API_KEY`(EDINETのサブスクリプションキー)と`JQUANTS_API_KEY`
   (J-QuantsのAPIキー)を聞かれたら貼り付ける(画面には表示されない)。
   詳細はDATA_CONNECTION_GUIDE.md 1章、API_CONNECTION_REPORT.md 2章・5章。
2. 実行後、Claude Codeに「`.env`を設定した」と伝えること。次回セッションで
   実際のAPI通信テスト(HTTPステータス・件数・カバー期間・欠損率の記録、
   DATA_COVERAGE_REPORT.mdの実測列の更新)を行う。

## 登録後に確認すべきこと(API_CONNECTION_REPORT.md 6章に詳細)

3. 実際のAPIレスポンス形式がテンプレートの想定と一致するか確認する。
4. **「J-Quants」と「J-Quants Pro」が同一登録・同一キーで使える同じ製品か、別契約か**を
   ダッシュボード(`https://jpx-jquants.com/en/dashboard`)で確認する
   (本セッションでは公式資料だけでは完全に確認できなかった未解決事項)。
5. J-Quants無料プランの「直近12週エンバーゴ」の正確な起点を確認する。
6. EDINETのXBRLタグ名(発行済株式数等)を実際の書類で確認し、パーサーを完成させる。

## 未確認の制度詳細(本人による1次資料確認を推奨、Ver.8.4から継続)

7. **値幅制限拡大(2〜4倍)の正確な規則**。
   `execution_model.expanded_price_limit_band()`は「2日連続ストップなら4倍」という
   簡略化した規則のみを実装しており、backtest.pyの本体にはまだ統合していない。
8. **信用取引の保証金率・制度信用/一般信用の区別**。
   margin_multiple=3.3は暫定値であり、SBI証券の実際の規制とは区別する。
9. **基準値段の変更(分割・増資)の正確な調整方法**。
   `execution_model.detect_price_reset_ratio()`は価格の跳躍から比率を逆算する近似
   (Ver.8.5で典型比率との妥当性検証`is_plausible_split_ratio`を追加したが、実際の
   権利確定日データには接続していない)。

## 検証方法・結果に関する判断

10. **戦略Bの正式な連続運用バックテストはPF1.3556(Ver.8.5の追加監査後も変化なし)、
    依然未達。**(BACKTEST_V85_REPORT.md)
11. B4c(VCP+20日高値ブレイク)は探索的診断で最も有望(PF1.95、20取引)だが、
    標本不足のため採用していない。より長期間のデータ取得後に再検証する価値がある。
12. B2(60日高値ブレイク)は優先度を下げたまま維持している(削除していない)。

## TradingView Premiumに関する操作(本人のみ可能、継続)

13. `growth_edge/pine/GrowthEdge_Breakout_v8.pine`をTradingViewに追加する。

## 実装の継続

14. バックテスト採用基準(PF1.5以上等)を満たしていないため、**現状のロジックでの
    実運用は推奨しない**。
15. 戦略Cの政府・政策発表データ源は依然未確定(DATA_AUDIT.md 1.5c)。
16. finance.yahoo.co.jpからの時価総額取得は16.8%で停滞したまま
    (これ以上の連続アクセスは推奨しない)。
17. **有料プランの要否は本人判断待ち**(DATA_COVERAGE_REPORT.mdの比較表参照、
    J-Quants Light以上・TDnetDBS等)。無断契約・課金は行わない。
