"""データ蓄積機能(Ver.8.1、指示書5章)。Ver.7.5とは完全に独立。

目的: 2種類の蓄積を行う。
  1. 日足の差分更新: 既存キャッシュ(cache/growth_daily.csv)の各銘柄の最新日付以降だけを
     追加取得し、フル再取得(data_fetch.py)を避ける。
  2. 分足の継続蓄積: Yahoo Finance無料APIの分足は直近5〜60日程度しか遡れない
     (DATA_AUDIT.md 1.6)。これを「毎日実行して積み重ねる」ことで、APIのローリング
     ウィンドウから消える前のバーを恒久的に保存し、将来的に複数年分の分足を
     自前で蓄積できるようにする(今日時点では過去分は取得できない。今後の蓄積分のみ)。

**本モジュールはスクリプトを提供するだけで、定期実行の自動化(GitHub Actionsの新規
cronワークフロー等)はここでは行わない。** 新しい自動実行ジョブを作ることは「自動化
された継続処理」であり、本人の判断を要するためNEXT_ACTIONS.mdに委ねる。
"""
from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

import data_fetch as fetch

CACHE_DIR = Path(__file__).resolve().parent / "cache"


def _read_existing(path: Path) -> dict[str, list[dict]]:
    if not path.exists():
        return {}
    by_code: dict[str, list[dict]] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            by_code.setdefault(row["code"], []).append(row)
    return by_code


def accumulate_daily(codes: list[str], cache_name: str = "growth_daily.csv",
                      overlap_days: int = 10, sleep_sec: float = 0.25) -> dict:
    """各銘柄の最新日付以降(overlap_daysだけ重複させて取りこぼしを防ぐ)を追加取得する。"""
    path = CACHE_DIR / cache_name
    existing = _read_existing(path)

    latest_by_code = {code: max(r["date"] for r in rows) for code, rows in existing.items()}
    today = date.today()

    all_rows: list[dict] = []
    for rows in existing.values():
        all_rows.extend(rows)

    failed = []
    for i, code in enumerate(codes, start=1):
        latest = latest_by_code.get(code)
        if latest is not None:
            days_since = (today - date.fromisoformat(latest)).days
            lookback = max(days_since + overlap_days, overlap_days)
        else:
            lookback = 1400  # 初回(既存データが無い銘柄)はdata_fetch.pyと同じ既定値
        result = fetch.fetch_daily_bars(code, lookback_days=lookback)
        if result.error:
            failed.append({"code": code, "error": result.error})
            continue
        existing_dates = {r["date"] for r in existing.get(code, [])}
        new_rows = [r for r in result.rows if r["date"] not in existing_dates]
        all_rows.extend(new_rows)
        print(f"[{i}/{len(codes)}] {code}: +{len(new_rows)} rows")
        import time
        time.sleep(sleep_sec)

    path_out = fetch.save_cache(all_rows, failed, cache_name)
    return {"path": str(path_out), "total_rows": len(all_rows), "failed": failed}


def accumulate_intraday(codes: list[str], interval: str, *, sleep_sec: float = 0.25) -> dict:
    """分足を日次実行で積み重ねる。cache/intraday_{interval}/{code}.csv に銘柄別保存。
    初回実行時点でAPIから取れる最大窓(interval次第で約5〜60日)がベースラインになる。
    それより前の過去分は取得できない(データ監査の既知の制約)。
    """
    interval_days = {"1m": 6, "5m": 58, "15m": 55}.get(interval)
    if interval_days is None:
        raise ValueError(f"unsupported interval: {interval}")

    out_dir = CACHE_DIR / f"intraday_{interval}"
    out_dir.mkdir(parents=True, exist_ok=True)

    import urllib.parse
    import time
    from datetime import datetime, timedelta as _td, timezone

    saved = {}
    for i, code in enumerate(codes, start=1):
        out_path = out_dir / f"{code}.csv"
        existing_rows = []
        existing_timestamps = set()
        if out_path.exists():
            with out_path.open(encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    existing_rows.append(row)
                    existing_timestamps.add(row["timestamp"])

        now = datetime.now(timezone.utc)
        start = now - _td(days=interval_days)
        url = (
            fetch.CHART_URL.format(ticker=urllib.parse.quote(code + ".T"))
            + "?period1=" + str(int(start.timestamp()))
            + "&period2=" + str(int(now.timestamp()))
            + "&interval=" + interval + "&events=history"
        )
        try:
            data = fetch._download_json(url)
        except Exception as error:  # noqa: BLE001 - 分足APIは失敗が多いため広く捕捉し記録する
            print(f"[{i}/{len(codes)}] {code}: FAILED {error}")
            time.sleep(sleep_sec)
            continue

        result_list = data.get("chart", {}).get("result")
        if not result_list:
            time.sleep(sleep_sec)
            continue
        result = result_list[0]
        timestamps = result.get("timestamp") or []
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        new_count = 0
        for idx, ts in enumerate(timestamps):
            key = str(ts)
            if key in existing_timestamps:
                continue
            closes = quote.get("close") or []
            if idx >= len(closes) or closes[idx] is None:
                continue
            existing_rows.append({
                "timestamp": key,
                "datetime_jst": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
                "open": (quote.get("open") or [None])[idx],
                "high": (quote.get("high") or [None])[idx],
                "low": (quote.get("low") or [None])[idx],
                "close": closes[idx],
                "volume": (quote.get("volume") or [None])[idx] or 0,
            })
            existing_timestamps.add(key)
            new_count += 1

        existing_rows.sort(key=lambda r: r["timestamp"])
        with out_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["timestamp", "datetime_jst", "open", "high",
                                                     "low", "close", "volume"])
            writer.writeheader()
            writer.writerows(existing_rows)
        saved[code] = len(existing_rows)
        print(f"[{i}/{len(codes)}] {code}: +{new_count} new, {len(existing_rows)} total")
        time.sleep(sleep_sec)

    return {"interval": interval, "codes_saved": len(saved), "out_dir": str(out_dir)}


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="データ蓄積(日足差分更新 / 分足継続蓄積)")
    parser.add_argument("--mode", choices=["daily", "intraday"], required=True)
    parser.add_argument("--codes-file", required=True)
    parser.add_argument("--interval", choices=["1m", "5m", "15m"], default="5m")
    parser.add_argument("--sleep-sec", type=float, default=0.25)
    args = parser.parse_args()

    raw = json.loads(Path(args.codes_file).read_text(encoding="utf-8"))
    codes = [r["code"] if isinstance(r, dict) else r for r in raw]

    if args.mode == "daily":
        result = accumulate_daily(codes, sleep_sec=args.sleep_sec)
    else:
        result = accumulate_intraday(codes, args.interval, sleep_sec=args.sleep_sec)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
