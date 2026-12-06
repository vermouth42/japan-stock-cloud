"""J-Quants一括取得(Ver.8.7、指示書2章「銘柄単位取得と日付単位の全銘柄取得を比較する」)。

比較結果: `/v2/equities/bars/daily`は`date`のみ(codeを指定しない)で、その日の
全市場(約4,447銘柄)の四本値・出来高・時価総額を1回の呼び出しで返すことを実通信で
確認した。一方、1銘柄のcode+from/toでは1銘柄の全履行期間(無料プランで約486営業日)
を1回で返す。無料プランの取得可能期間(約486営業日)に対して必要な呼び出し数は、
date単位なら約486回(全市場分、1回で全銘柄を取得)、code単位なら597回
(グロース銘柄のみに限定しても)であり、**date単位の方が呼び出し回数が少なく、
かつ銘柄一覧を別途持たなくても全市場を横断的にカバーできる**(本モジュールが
この方式を採用する理由)。

市場区分(グロース/プライム等)の判定は`/v2/equities/master`でのみ分かるため、
セグメント変化の頻度が低いことを踏まえ、月初の取引日ごとに`master`のスナップショットを
別途取得する(日次取得は呼び出し数の浪費になるため)。

本スクリプトは`jquants_client._get()`の既存のキャッシュ・レート制限・429リトライを
そのまま利用するため、**中断後に再実行すれば取得済みの日付はキャッシュから即座に
スキップされ、未取得の日付のみネットワークに接続する**(指示書「途中再開」への対応)。
取得統計(呼び出し回数・処理時間・取得件数・欠損率)は`jquants_client.stats`に蓄積される。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import jquants_client as jq
import market_calendar as mcal

ROOT = Path(__file__).resolve().parent
PROGRESS_LOG = ROOT / "cache" / "jquants_bulk_fetch_progress.jsonl"


def trading_days(start: str, end: str) -> list[str]:
    d0 = date.fromisoformat(start)
    d1 = date.fromisoformat(end)
    out = []
    d = d0
    while d <= d1:
        if not mcal.is_market_holiday(d):
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def month_start_trading_days(days: list[str]) -> list[str]:
    """各年月の最初の取引日のみを抽出する(masterスナップショット取得用、
    呼び出し数を抑えるため月次サンプリングとする)。"""
    seen_months = set()
    out = []
    for d in days:
        ym = d[:7]
        if ym not in seen_months:
            seen_months.add(ym)
            out.append(d)
    return out


def _append_progress(record: dict) -> None:
    PROGRESS_LOG.parent.mkdir(parents=True, exist_ok=True)
    with PROGRESS_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def fetch_all_daily_bars(rng: tuple[str, str], *, limit: int | None = None) -> dict:
    """無料プランの取得可能期間の全取引日について、全市場の日足を取得する
    (date単位、codeは指定しない)。既に取得済みの日付はキャッシュから即座に
    スキップされる(途中再開)。limitを指定すると先頭limit件のみ処理する
    (動作確認・時間制約時の部分実行用)。
    """
    days = trading_days(rng[0], rng[1])
    if limit is not None:
        days = days[:limit]

    print(f"subscription range: {rng}, trading days to process: {len(days)}", flush=True)

    succeeded, failed, cache_hits_before = 0, 0, jq.stats.cache_hits
    start_time = time.time()
    for i, d in enumerate(days):
        calls_before = jq.stats.calls_made
        hits_before = jq.stats.cache_hits
        t0 = time.monotonic()
        try:
            data = jq._get("/equities/bars/daily", {"date": d}, use_cache=True)
            row_count = len(data.get("data", []))
            succeeded += 1
            was_cache_hit = jq.stats.cache_hits > hits_before
            _append_progress({
                "date": d, "status": "ok", "rows": row_count,
                "cache_hit": was_cache_hit, "elapsed_s": round(time.monotonic() - t0, 2),
            })
        except Exception as error:  # 1日分の失敗で全体を止めない。失敗を記録して続行する。
            failed += 1
            _append_progress({"date": d, "status": "error", "error": str(error)[:300]})
        if (i + 1) % 20 == 0 or (i + 1) == len(days):
            elapsed = time.time() - start_time
            print(f"[{i+1}/{len(days)}] ok={succeeded} failed={failed} "
                  f"calls_made={jq.stats.calls_made} cache_hits={jq.stats.cache_hits} "
                  f"elapsed={elapsed:.0f}s", flush=True)

    return {
        "trading_days_total": len(days), "succeeded": succeeded, "failed": failed,
        "stats": jq.stats.as_dict(),
    }


def fetch_monthly_master_snapshots(rng: tuple[str, str], *, limit: int | None = None) -> dict:
    days = trading_days(rng[0], rng[1])
    month_days = month_start_trading_days(days)
    if limit is not None:
        month_days = month_days[:limit]

    print(f"master snapshots to fetch (monthly): {len(month_days)}", flush=True)
    succeeded, failed = 0, 0
    for i, d in enumerate(month_days):
        try:
            data = jq._get("/equities/master", {"date": d}, use_cache=True)
            row_count = len(data.get("data", []))
            succeeded += 1
            _append_progress({"date": d, "status": "ok", "rows": row_count, "kind": "master"})
        except Exception as error:
            failed += 1
            _append_progress({"date": d, "status": "error", "error": str(error)[:300], "kind": "master"})
        print(f"[master {i+1}/{len(month_days)}] {d} ok={succeeded} failed={failed}", flush=True)

    return {"months_total": len(month_days), "succeeded": succeeded, "failed": failed}


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    rng = jq.get_subscription_date_range()
    if rng is None:
        raise RuntimeError("could not determine subscription date range")
    master_result = fetch_monthly_master_snapshots(rng, limit=limit and max(limit // 20, 1))
    daily_result = fetch_all_daily_bars(rng, limit=limit)
    print(json.dumps({"master": master_result, "daily": daily_result}, indent=2, ensure_ascii=False))
