"""Ver.9.0追加監査指示書「日次ユニバース」対応の一括取得スクリプト。

既存の週次masterスナップショット(117件)を日次(約487件)に細分化する。
週次サンプリングでは週内の新規上場・市場変更・上場廃止を取りこぼす近似だった
(Ver.8.8以来の既知の制約、NEXT_ACTIONS.md参照)。既存のキャッシュ・レート制限・
429リトライ・途中再開をそのまま利用するため、既に取得済みの週次サンプリング日は
即座にスキップされる。

実行方法:
    cd growth_edge
    python jquants_master_daily_bulk_fetch.py
"""
from __future__ import annotations

import json
from pathlib import Path

import jquants_bulk_fetch as jbf
import jquants_client as jq

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    rng = jq.get_subscription_date_range()
    print("subscription range:", rng, flush=True)
    result = jbf.fetch_master_snapshots(rng, granularity="day")
    print("master_daily_result:", json.dumps(result, ensure_ascii=False), flush=True)
    print("ALL DONE", flush=True)
