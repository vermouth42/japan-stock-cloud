"""Ver.9.0追加監査指示書「valuationへのMktCap移行」専用の一括取得スクリプト。

`/v2/equities/bars/daily`の`MktCap`列は2026-12-28に提供終了予定であることを
公式リリースノート(jpx-jquants.com、確認日2026-12-08)で再確認した
(DECISION_LOG.md参照)。移行先の`/v2/equities/valuation`をdate単位(全銘柄一括)
で全取引日分取得する。既存のキャッシュ・レート制限・429リトライ・途中再開を
そのまま利用するため、中断後に再実行すれば取得済みの日付はスキップされる。

実行方法:
    cd growth_edge
    python jquants_valuation_bulk_fetch.py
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
    result = jbf.fetch_valuation_by_date(rng)
    print("valuation_result:", json.dumps(result, ensure_ascii=False), flush=True)
    print("ALL DONE", flush=True)
