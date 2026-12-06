"""Ver.8.8追加取得: 週次masterスナップショット・新規取引日・財務サマリー一括取得。

jquants_bulk_fetch.pyの既存関数をまとめて呼ぶオーケストレーション専用スクリプト
(指示書1章「無料プランで取得可能な全期間を取得する」「日足・銘柄マスタ・財務
サマリーを取得する」への対応)。既存のキャッシュ・レート制限・429リトライ・
途中再開をそのまま利用する。
"""
from __future__ import annotations

import json
from pathlib import Path

import jquants_bulk_fetch as jbf
import jquants_backtest_build as jb
import jquants_client as jq

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    rng = jq.get_subscription_date_range()
    print("subscription range:", rng, flush=True)

    # 1. 新規に取引可能になった日(ローリングウィンドウの先端)を含め、全取引日の日足を取得する。
    daily_result = jbf.fetch_all_daily_bars(rng)
    print("daily_result:", json.dumps(daily_result, ensure_ascii=False), flush=True)

    # 2. masterスナップショットを週次粒度に細分化する(月次から変更)。
    master_result = jbf.fetch_master_snapshots(rng, granularity="week")
    print("master_result:", json.dumps(master_result, ensure_ascii=False), flush=True)

    # 3. 取引カレンダーとの照合(取得漏れ確認)。
    master_dates, daily_dates = jb.load_progress_dates()
    calendar_check = jbf.cross_check_trading_calendar(daily_dates, rng)
    print("calendar_check:", json.dumps(calendar_check, ensure_ascii=False), flush=True)

    # 4. 財務サマリーをdate単位(全市場)で取得する(Ver.8.8で発見: codeを指定しない
    #    date単独指定で、その日に開示された全市場の決算短信が1回の応答で返る。
    #    事前に銘柄を限定する必要がなく、呼び出し数も全取引日数に収まる)。
    fins_result = jbf.fetch_financial_summaries_by_date(rng)
    print("fins_result:", json.dumps(fins_result, ensure_ascii=False), flush=True)

    print("ALL DONE", flush=True)
