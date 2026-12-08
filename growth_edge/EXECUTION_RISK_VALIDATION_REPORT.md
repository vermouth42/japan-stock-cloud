# EXECUTION_RISK_VALIDATION_REPORT.md — 寄付き発注の追加監査(2026-12-08、Ver.9.0)

独立監査の追加指示「前日終値で株数を決定しただけでは、翌朝のギャップによる
予定リスク超過を防止できない」への対応報告。検証ブランチ`audit-fix-v9`。

## 1. 問題の整理

寄付き前発注型(market-on-open)の数量決定はP0修正(先読み排除)により前営業日
終値(`planning_price`)基準になったが、ストップ価格はシグナル発生時点の絶対値
(技術的な安値等)で固定されているため、実際の寄付き(`actual_entry_price`)が
`planning_price`より高くギャップアップした場合、約定後の実際のストップ距離
(`actual_entry_price - stop_price`)は計画時の距離より大きくなる。株数は
`planning_price`基準で既に確定しているため、**ストップに掛かった場合の実現
損失が計画の2%予算を超過しうる。** これは実装バグではなく、寄付き前に数量を
確定する実務上避けられない制約であり、P0修正報告(AUDIT_FIX_REPORT.md)でも
既に指摘していたが、本ラウンドでは具体的な防止策を実装した。

## 2. 実装した3つの修正(`backtest.py`、いずれも既定で有効)

### 2.1 コスト込み予定リスク予算
想定手数料(エントリー・エグジット往復)・信用金利(最低1日分、`risk_cfg.
allow_margin`時のみ)を予定リスクに含め、2%予算を超える場合は100株単位
(`risk_cfg.lot_size`)で株数を切り下げる。極端にストップ距離が狭い(ストップ
までが数%未満)ケースほど、コストが予算の大きな割合を占めるため株数の
切り下げが大きくなる(`tests/test_backtest.py::
test_fees_and_margin_interest_are_included_in_planned_risk_budget`)。

### 2.2 寄付き前に確定した買付上限価格
2.1で確定した株数・ストップ価格から導かれる買付上限価格
(`stop_price + (予算 - コスト) / 株数`)を超える寄付きのギャップアップは
見送る(高い価格を追いかけて約定しない)。この上限価格はコストがゼロの場合、
`planning_price`とほぼ一致する(株数が`planning_price`基準の予算を使い切る
ように決まっているため)。つまり**ゼロコストに近い条件では、寄付きが
`planning_price`からわずかでも上にギャップすると見送りになりうる**
(`tests/test_backtest.py::test_gap_up_beyond_preopen_max_buy_price_is_skipped_not_chased`、
`test_gap_up_within_preopen_max_buy_price_still_fills`)。

**重要な留保**: B3等のブレイクアウト戦略は、寄付きのギャップアップそのものが
「狙い通り強く動いた」結果であることが多い。この修正は、そうした強いブレイク
ほど見送りになりやすいという、戦略の取引数・成績に対して大きな下振れ方向の
影響を持つ。**独立監査の明示的な指示に従い、この影響を緩和する目的での
調整(上限価格に任意の許容幅を加える等)は行っていない。** 実測の影響は
BUG_IMPACT_DECOMPOSITION_REPORT.mdの`preopen_cost_price_cap_fix_only`列を参照。

### 2.3 同一寄付きの決済資金を発注前の利用可能資金として扱わない
新規発注の数量決定・予定リスク判定(`equity_for_sizing`)は前営業日終値時点の
equityのみを使う。当日②(寄付きでの既存建玉のギャップ決済)で生じた現金は、
発注の意思決定時点では未確定だったものとして扱い、同日③の数量決定には使わない
(`legacy_same_open_settlement_funds_available=True`で旧実装を再現できる)。
一方、ギャップ決済による建玉数の減少(枠=capacity、構造的事実)自体は、既存の
Ver.9.0追加指示書2章シナリオ2(「昨日満席、今日のギャップ決済が成功」)の通り
そのまま③に反映する(資金の額とは別の判断軸であるため)。
(`tests/test_backtest.py::
test_same_open_gap_settlement_cash_not_available_for_same_day_new_order_sizing`)

## 3. 寄付き確認後発注方式(別戦略)は引き続き測定不能

「寄付きの実際の始値を確認した後に数量を決定する」という発注方式は、その後の
約定可能価格を検証するために日中の分足データが必要だが、現在のキャッシュは
日足のみである。**推測で補完せず、引き続き測定不能として記録する。** 分足
データ取得(J-Quants分足アドオン)の契約是非は本人判断(NEXT_ACTIONS.md項目28、
既存PAID_DATA_EVALUATION.md参照、無断課金は行っていない)。

## 4. 回帰テスト

`tests/test_backtest.py::PreopenOrderExecutionAuditTests`(4件、本ラウンド新設):
`test_gap_up_beyond_preopen_max_buy_price_is_skipped_not_chased`・
`test_gap_up_within_preopen_max_buy_price_still_fills`・
`test_fees_and_margin_interest_are_included_in_planned_risk_budget`・
`test_same_open_gap_settlement_cash_not_available_for_same_day_new_order_sizing`。
全てVer.9.0修正前の挙動なら失敗する反例形式。

## 5. B3実データでの影響(一例)

全修正適用後(`dd_release_policy="none"`含む)のB3で、本ラウンドの3修正に
直接起因する見送りは小さい(残りの差分は主にDD停止の自動解除廃止に起因する。
BUG_IMPACT_DECOMPOSITION_REPORT.md参照)。寄付き発注監査単独の影響としては
変種間で差があり、B4では`preopen_cost_price_cap_fix_only`単独で取引数が
12→11、PFが1.091→1.348に改善する一方、B1では30→31・PF0.544→0.721に改善する
など、必ずしも取引数を大きく減らす方向にのみ働くわけではない(個別の
影響量はBUG_IMPACT_DECOMPOSITION_REPORT.mdの`preopen_cost_price_cap_fix_only`・
`settlement_funds_fix_only`列の最終数値を参照。2026-12-08、株式分割調整係数
移行等の反映後の数値に更新)。
