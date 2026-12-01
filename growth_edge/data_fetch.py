"""Ver.7.5とは独立した、長期日足OHLCVの取得。

Ver.7.5 CLOUD-LITE(ルートの prices.csv)は実行時点から遡る約160営業日分のみを
ローリング取得しており、複数年バックテストには不足する。本モジュールはVer.7.5の
ファイルを一切変更せず、同じ無料の非公式Yahoo Financeチャート取得APIから、
任意の銘柄コード集合について長期日足を独自に取得し growth_edge/cache/ に保存する。

このAPIは無認証で叩けるが契約・利用規約上の保証はない。失敗銘柄は飛ばして記録する。
"""
from __future__ import annotations

import csv
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
CACHE_DIR = Path(__file__).resolve().parent / "cache"


@dataclass
class FetchResult:
    code: str
    rows: list[dict]
    error: str | None = None


def _download_json(url: str, timeout: int = 20) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_daily_bars(code: str, lookback_days: int = 1100, index: bool = False) -> FetchResult:
    """1銘柄の日足OHLCVを取得する。indexがTrueならTOPIX/日経平均等の指数コード扱い。"""
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=lookback_days)
    ticker = code if index else code + ".T"
    url = (
        CHART_URL.format(ticker=urllib.parse.quote(ticker))
        + "?period1=" + str(int(start.timestamp()))
        + "&period2=" + str(int(now.timestamp()))
        + "&interval=1d&events=history&includeAdjustedClose=true"
    )
    try:
        data = _download_json(url)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
        return FetchResult(code=code, rows=[], error=str(error))

    result_list = data.get("chart", {}).get("result")
    if not result_list:
        return FetchResult(code=code, rows=[], error="no result")

    result = result_list[0]
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    rows = []
    for i, ts in enumerate(timestamps):
        if i >= len(closes):
            continue
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        if o is None or h is None or l is None or c is None:
            continue
        date = datetime.fromtimestamp(ts, timezone.utc).astimezone(JST).date().isoformat()
        v = volumes[i] if i < len(volumes) and volumes[i] is not None else 0
        rows.append({
            "date": date, "code": code,
            "open": float(o), "high": float(h), "low": float(l), "close": float(c),
            "volume": int(v),
        })
    return FetchResult(code=code, rows=rows)


def fetch_many(codes: list[str], lookback_days: int = 1100, sleep_sec: float = 0.25,
               index: bool = False) -> tuple[list[dict], list[dict]]:
    """複数銘柄を直列取得する。(全行, 失敗一覧)を返す。"""
    all_rows: list[dict] = []
    failed: list[dict] = []
    total = len(codes)
    for i, code in enumerate(codes, start=1):
        result = fetch_daily_bars(code, lookback_days=lookback_days, index=index)
        if result.error or len(result.rows) < 30:
            failed.append({"code": code, "error": result.error or "insufficient rows"})
            print(f"[{i}/{total}] FAILED {code}: {result.error or 'insufficient rows'}")
        else:
            all_rows.extend(result.rows)
            print(f"[{i}/{total}] OK {code} {len(result.rows)} rows")
        time.sleep(sleep_sec)
    return all_rows, failed


def save_cache(rows: list[dict], failed: list[dict], out_name: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CACHE_DIR / out_name
    rows_sorted = sorted(rows, key=lambda r: (r["code"], r["date"]))
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "code", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        writer.writerows(rows_sorted)
    meta = {
        "fetched_at_jst": datetime.now(JST).isoformat(timespec="seconds"),
        "rows": len(rows_sorted),
        "codes_success": len({r["code"] for r in rows_sorted}),
        "codes_failed": len(failed),
        "failed": failed,
        "source": "Yahoo Finance public chart API (unofficial, no auth, no contract)",
    }
    (CACHE_DIR / (out_name + ".meta.json")).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="長期日足OHLCVの独自取得")
    parser.add_argument("--codes-file", required=True, help="JSON配列([{\"code\": ...}] または [\"code\", ...])")
    parser.add_argument("--lookback-days", type=int, default=1100)
    parser.add_argument("--sleep-sec", type=float, default=0.25)
    parser.add_argument("--out", required=True)
    parser.add_argument("--index", action="store_true", help="指数コード(^N225等)として取得")
    args = parser.parse_args()

    raw = json.loads(Path(args.codes_file).read_text(encoding="utf-8"))
    codes = [r["code"] if isinstance(r, dict) else r for r in raw]

    rows, failed = fetch_many(codes, lookback_days=args.lookback_days,
                               sleep_sec=args.sleep_sec, index=args.index)
    path = save_cache(rows, failed, args.out)
    print(f"saved {path} rows={len(rows)} failed={len(failed)}")
