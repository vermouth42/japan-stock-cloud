# RISK_STATE_AUDIT_REPORT.md — 満席/リスク停止の分離と影響測定(2026-12-07、Ver.9.0追加監査)

## 2026-12-08追記(開発続行指示、最終再検証との関係)

本報告書3節の具体的な停止日数(248/246/276/276日等)は、株式分割調整係数・
valuation MktCap移行・日次ユニバース化(開発続行指示の残存修正)を反映する
**前**のデータに基づく。これらの修正後の最終的な停止日数・停止理由別の内訳は
`BUG_IMPACT_DECOMPOSITION_REPORT.md`の`halt_days_breakdown`(9状態比較)に
置き換わっており、そちらを最終版として参照する(例: `full_dd_none`でのB1の
停止日数は244日・DD理由225日)。**本報告書が確立した構造的な結論(満席/リスク
停止の分離の仕組み・6状態の分類・回帰テスト10項目・「満席分離単独の効果は
ゼロ、DD回復の実質的な原因はDD解除条件」という訂正)自体は、入力データの
更新によって変わらない。** 以下の節はVer.9.0追加監査時点の記録として保持する。

## これは何か
「GROWTH EDGE Ver.9.0 追加修正・開発続行指示」2〜4章への対応。
`risk_manager.check_trading_halt()`が「単に同時保有上限に達している(通常運用)」
状態と「本当のリスク停止」を同一フラグで扱っていたバグを分離し、その修正単独の
影響を、他の未修正バグ(寄付き発注の先読み・期末未決済建玉の確定損益混入)から
切り離して測定した。測定は`backtest.py`に追加した`legacy_*`引数(既定False、
現在の修正済み挙動。詳細はbacktest.pyのdocstring参照)で、**同一コードベース上で
3つの状態(旧実装/中間/全修正後)を再構成**して行った。これは`git checkout`等に
よる歴史的な再現より厳密である(環境差異が一切発生しない)。再構成が正しいことは
`legacy_lookahead_sizing=True, legacy_window_end_settles_pnl=True,
legacy_capacity_risk_conflation=True`の3つ全てをTrueにした場合にB3が
committed JSON(取引数51、PF1.7592732550521997)と完全一致することで検証済み。

## 1. 分離した6状態

| 状態 | 意味 | 翌日に持ち越すか |
|---|---|---|
| RISK_HALT | 日次/週次損失制限・最大DD | 日次/週次損失は時限的(翌日/翌週に自然解消)。DDは時間ベースのクールダウン(暫定20営業日)で解除 |
| CAPACITY_FULL | 同時保有上限(2銘柄)に到達 | **持ち越さない**(当日③側ループが都度len(open_positions)で再評価) |
| INSUFFICIENT_FUNDS | 合計予定リスク(4%)・信用余力超過 | **持ち越さない**(当日③側ループが都度再評価) |
| DATA_INVALID | 発注日のバー欠損・前日終値が無い | 個別候補ごと、翌日には影響しない |
| EXECUTION_BLOCKED | ストップ高/安張り付きで約定不能 | 個別候補ごと、翌日には影響しない |
| SIGNAL_REJECTED | 同一銘柄の重複建玉 | 個別候補ごと、翌日には影響しない |

実装: `risk_manager.TradingHaltCheck`に`risk_halt`/`capacity_full`/
`insufficient_funds`/`drawdown_halt_active`/`daily_or_weekly_loss_halt`を追加。
`backtest.py`の`REASON_CATEGORY`辞書が、個別候補レベルの棄却理由
(`unfilled_reason`)をDATA_INVALID/EXECUTION_BLOCKED/SIGNAL_REJECTED/
CAPACITY_FULL/INSUFFICIENT_FUNDSに正規化し、`audit_log`の各行に`category`列を
自動付与する。満席到達以降の全候補は(breakで打ち切っても)個別にCAPACITY_FULLで
記録し、台帳から欠落させない(Ver.8.9時点で既に対応済み)。

## 2. 回帰テスト(指示書3章の10項目)

`tests/test_backtest.py::RiskStateSeparationRegressionTests`(6件、新設)+
既存テストで10項目をカバーした:

| # | シナリオ | テスト |
|---|---|---|
| 1 | 前日満席、翌日決済なし | `test_capacity_full_yesterday_no_settlement_today_stays_blocked` |
| 2 | 前日満席、翌日寄付き決済成立 | `test_capacity_freed_by_successful_gap_settlement_allows_same_day_entry`(反例付き) |
| 3 | 前日満席、翌日寄付き決済不能 | `test_capacity_stays_full_when_gap_settlement_is_unfillable` |
| 4 | 保有枠が空いたがDD停止中 | `test_drawdown_halt_releases_after_cooldown_not_permanently_stuck`(既存) |
| 5 | 保有枠が空いたが信用余力不足 | `test_rejects_entry_exceeding_margin_capacity`(既存) |
| 6 | 日次・週次損失制限への到達 | `test_gap_loss_at_open_blocks_same_day_new_entries`(既存、日次) |
| 7 | 複数銘柄が同時刻にシグナル発生 | `test_multiple_same_day_signals_are_all_logged_not_silently_dropped` |
| 8 | データ欠損時の停止 | `test_missing_bar_on_entry_date_is_categorized_data_invalid` |
| 9 | 寄付き決済資金の先読み防止 | `test_new_entry_sizing_excludes_same_day_later_close_based_exit`(既存) |
| 10 | 同一始値で高安終値のみ変更した場合の数量不変性 | `test_same_open_different_intraday_range_does_not_change_entry_decision` |

全181件(既存171+Ver.9.0追加10件)成功。

### 反例(項目2、満席分離の核心)
前日(A・B)で満席(2/2)。翌日Aが寄付きでストップ割れ決済(損失は日次/週次/DD
いずれのしきい値にも達しない小さなもの)、枠が1つ空く。同日中にCの新規発注シグナル
がある場合:
- **修正後**: Cは同日中に発注される(枠が空いた分だけ新規発注できる)。
- **旧実装(legacy_capacity_risk_conflation=True)**: 前日満席だった事実を
  `halted_for_today`として翌日に持ち越すため、**Cは発注されない**(反例として確認)。

## 3. 単独影響測定(8変種、同一入力・同一設定)

既存の`jquants_strategy_b_matrix.VARIANTS`の8変種(B1/B2/B3/B4/B4c/B6/B7/B8)を
`audit_strategy_comparison_v9.py`で3状態(旧実装/中間=満席分離のみ/全修正後)で
再検証した(`v9_audit_data/strategy_before_after_v9.json`、ローカル専用)。

**中間結果(満席とリスク停止の分離だけを適用)には、未修正の寄付き先読みバグと
期末未決済建玉バグが残っている。指示書の明示的な制約により、この中間結果は
戦略採用判断に使用しない。** 詳細な数値表は`STRATEGY_BEFORE_AFTER_COMPARISON.md`参照。

### 主な発見: B1/B2/B6/B7の「10.5〜13か月停止」の再集計

| 変種 | 旧実装: 全停止日数(overall halted日数) | 旧実装での大まかな分類(粗い文字列判定) | 中間(分離後): 全停止日数 | 中間での満席のみ日数 | 中間でのDDクールダウン日数 | 中間での日次/週次停止日数 |
|---|---|---|---|---|---|---|
| B1 | 248 | 満席のみ30・真のリスク停止218 | 177 | 65 | 80 | 1 |
| B2 | 246 | 満席のみ29・真のリスク停止217 | 215 | 49 | 144 | 0 |
| B6 | 276 | 満席のみ9・真のリスク停止267 | 189 | 40 | 62 | 0 |
| B7 | 276 | 満席のみ9・真のリスク停止267 | 250 | 46 | 120 | 0 |

**解釈**: 旧実装の「真のリスク停止」日数(B6/B7で267日、全期間487営業日の過半)は、
文字列上は「drawdown」等を含むため一見本当のDD停止に見えるが、**実際には
「解除条件が存在しないため、一度でも最大DDを超えた後は停止が永久に継続した」
ことによる見かけ上の長期化**である(DECISION_LOG.md D63参照)。満席とDD停止を
分離し、時間ベースのクールダウン(暫定20営業日)を導入した「中間」状態では、
B6/B7の日次/週次停止は0日になり、DD停止はクールダウンにより60〜120日
(複数回のブレイクを含む)に収まる。**つまり旧報告の「10.5〜13か月停止」は、
「満席バグ」単独ではなく、主に「DD停止に解除条件が無く永久停止していたこと」
が原因だった(両方のバグが絡んでいたが、B6/B7では解除条件の欠落がより大きな
要因)。** B1については満席のみの日数(旧30→中間65、むしろ増えている点に注意
=翌日に持ち越さなくなった結果、当日③側ループで毎日正しく満席判定されるようになり、
総停止日数自体は248→177に減少した)。

**この再集計はさらに未修正の寄付き先読み・期末建玉バグの影響を含む「中間」
状態に基づくため、最終的な停止日数の内訳は`STRATEGY_BEFORE_AFTER_COMPARISON.md`
の「全修正後」列で再確認する必要がある(本報告書の分類は満席/DD分離の効果を
切り出すためのものであり、確定値ではない)。**

### 訂正(2026-12-08、独立監査の追加指示「修正要因の分離」への対応)
上記「中間」状態は、**満席とリスク停止の分離**と**DD停止の解除条件(クールダウン)
の追加**という2つの修正を同時に適用したものだった。`BUG_IMPACT_DECOMPOSITION_
REPORT.md`でこの2つを個別に分離して測定した結果、**B1/B2/B6/B7では「満席と
リスク停止の分離」単独の効果はゼロだった(`capacity_separation_only`は`old`と
完全に同一の取引数・PF・最大DD・総利益率になった)。** B6/B7のPF0.114→1.12〜1.37
という回復は、**満席分離ではなく、DD停止の解除条件(クールダウン)を追加した
ことそのものに起因する。** 上記の「両方のバグが絡んでいたが、B6/B7では解除
条件の欠落がより大きな要因だった」という記述は不正確であり、**正しくは
「満席分離単独の効果はこのデータセットでは無く、回復の実質的な原因はDD解除
条件の追加である」**に訂正する。詳細はBUG_IMPACT_DECOMPOSITION_REPORT.md参照。

## 4. 禁止事項の遵守確認
- リスク停止の無断解除・DD基準の緩和は行っていない(しきい値10%・4%・6%は
  config.yaml通り、変更なし)。
- 寄付き決済によって空いた枠・資金を、既に発注締切(前日終値)を過ぎた同一寄付き
  注文に遡及利用する変更は行っていない(数量決定は依然planning_price基準で固定、
  上記の修正は「次の候補が枠を使えるか」の判定のみ)。
- legacy_*引数は測定専用であり、本番運用コード(`jquants_backtest_build.py`・
  `jquants_strategy_b_matrix.main()`)の呼び出しは全て既定値(False)のまま
  変更していない。
