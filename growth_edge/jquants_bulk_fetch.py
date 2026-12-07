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


def week_start_trading_days(days: list[str]) -> list[str]:
    """各ISO週の最初の取引日のみを抽出する(Ver.8.8、指示書2章「点時点ユニバース」
    への対応。月次サンプリングでは月中の新規上場・市場変更・上場廃止を取り
    こぼす可能性があるため、週次に細分化する。これも近似であり、週内の変更は
    依然反映されないことを明示する)。"""
    seen_weeks = set()
    out = []
    for d in days:
        iso_year, iso_week, _ = date.fromisoformat(d).isocalendar()
        key = (iso_year, iso_week)
        if key not in seen_weeks:
            seen_weeks.add(key)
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


def fetch_master_snapshots(rng: tuple[str, str], *, granularity: str = "week",
                            limit: int | None = None) -> dict:
    """masterスナップショットを指定粒度(既定: 週次)で取得する(Ver.8.8で月次から
    週次に変更、指示書「月次マスタのみでは月中の変更を反映できない」への対応)。
    既に取得済みの日付(Ver.8.7の月次サンプリング含む)はキャッシュから即座に
    返るため、追加で必要なのは新しく増えた週次サンプリング日のみ。

    Ver.9.0追加監査指示書「日次ユニバース」対応: granularity="day"で全取引日
    (約487回)を取得し、週次サンプリング(週内の新規上場・市場変更・上場廃止を
    取りこぼす近似)を解消する。既に取得済みの週次サンプリング日はキャッシュから
    即座にスキップされるため、追加で必要なのは新しく増えた日次分のみ。
    """
    days = trading_days(rng[0], rng[1])
    if granularity == "day":
        sample_days = days
    elif granularity == "week":
        sample_days = week_start_trading_days(days)
    else:
        sample_days = month_start_trading_days(days)
    if limit is not None:
        sample_days = sample_days[:limit]

    print(f"master snapshots to fetch ({granularity}): {len(sample_days)}", flush=True)
    succeeded, failed = 0, 0
    for i, d in enumerate(sample_days):
        try:
            data = jq._get("/equities/master", {"date": d}, use_cache=True)
            row_count = len(data.get("data", []))
            succeeded += 1
            _append_progress({"date": d, "status": "ok", "rows": row_count, "kind": "master"})
        except Exception as error:
            failed += 1
            _append_progress({"date": d, "status": "error", "error": str(error)[:300], "kind": "master"})
        if (i + 1) % 10 == 0 or (i + 1) == len(sample_days):
            print(f"[master {i+1}/{len(sample_days)}] {d} ok={succeeded} failed={failed}", flush=True)

    return {"snapshots_total": len(sample_days), "succeeded": succeeded, "failed": failed,
            "granularity": granularity}


def fetch_financial_summaries(codes: list[str], *, limit: int | None = None) -> dict:
    """[旧方式、Ver.8.8前半] グロース市場銘柄の決算短信サマリー(/v2/fins/summary)を
    銘柄単位で取得する。**Ver.8.8で`/fins/summary`も`date`単独指定の一括取得方式
    (fetch_financial_summaries_by_date参照)に対応していることが判明したため、
    こちらは非推奨(呼び出し回数がdate単位より多く、対象を事前に選んだ676銘柄に
    限定してしまう)。後方互換のため残す。**
    """
    target_codes = codes[:limit] if limit is not None else codes
    print(f"financial summaries to fetch (code-by-code, legacy): {len(target_codes)}", flush=True)
    succeeded, failed = 0, 0
    for i, code in enumerate(target_codes):
        try:
            rows = jq.get_financial_statements(code, use_cache=True)
            succeeded += 1
            _append_progress({"code": code, "status": "ok", "rows": len(rows), "kind": "fins_summary"})
        except Exception as error:
            failed += 1
            _append_progress({"code": code, "status": "error", "error": str(error)[:300], "kind": "fins_summary"})
        if (i + 1) % 20 == 0 or (i + 1) == len(target_codes):
            print(f"[fins_summary {i+1}/{len(target_codes)}] ok={succeeded} failed={failed}", flush=True)

    return {"codes_total": len(target_codes), "succeeded": succeeded, "failed": failed}


def fetch_valuation_by_date(rng: tuple[str, str], *, limit: int | None = None) -> dict:
    """バリュエーション指標(/v2/equities/valuation)をdate単位(codeを指定しない)で
    取得する(Ver.9.0追加監査指示書「valuationへのMktCap移行」対応)。bars/daily・
    fins/summaryと同様、dateのみでその日の全上場銘柄分が1回の応答で返ることを
    公式仕様(jpx-jquants.com/en/spec/eq-valuation、確認日2026-12-08)で確認した。
    銘柄単位(1銘柄ずつcode指定、約2,740〜4,639回)よりdate単位(約486回、全取引日)
    の方が呼び出し回数が少なく、かつ事前に対象銘柄を選ぶ必要がなく全市場を
    横断的にカバーできる(bars/dailyで採用した方式と同じ理由)。
    """
    days = trading_days(rng[0], rng[1])
    if limit is not None:
        days = days[:limit]

    print(f"valuation to fetch (date-sliced): {len(days)} trading days", flush=True)
    succeeded, failed = 0, 0
    start_time = time.time()
    for i, d in enumerate(days):
        try:
            data = jq._get("/equities/valuation", {"date": d}, use_cache=True)
            row_count = len(data.get("data", []))
            succeeded += 1
            _append_progress({"date": d, "status": "ok", "rows": row_count, "kind": "valuation_by_date"})
        except Exception as error:
            failed += 1
            _append_progress({"date": d, "status": "error", "error": str(error)[:300], "kind": "valuation_by_date"})
        if (i + 1) % 20 == 0 or (i + 1) == len(days):
            elapsed = time.time() - start_time
            print(f"[valuation_by_date {i+1}/{len(days)}] ok={succeeded} failed={failed} "
                  f"calls_made={jq.stats.calls_made} cache_hits={jq.stats.cache_hits} "
                  f"elapsed={elapsed:.0f}s", flush=True)

    return {"trading_days_total": len(days), "succeeded": succeeded, "failed": failed,
            "stats": jq.stats.as_dict()}


def fetch_financial_summaries_by_date(rng: tuple[str, str], *, limit: int | None = None) -> dict:
    """決算短信サマリー(/v2/fins/summary)をdate単位(codeを指定しない)で取得する
    (Ver.8.8で発見: bars/dailyと同様、dateのみでその日に開示された全市場の
    決算短信が1回の応答で返ることを実通信で確認した)。銘柄を事前に676社に
    限定する必要がなく、全市場の開示を取り逃さない。呼び出し数も全取引日数
    (約486回)に収まり、旧方式(銘柄ごとに676回)より少ない。
    """
    days = trading_days(rng[0], rng[1])
    if limit is not None:
        days = days[:limit]

    print(f"financial summaries to fetch (date-sliced): {len(days)} trading days", flush=True)
    succeeded, failed = 0, 0
    start_time = time.time()
    for i, d in enumerate(days):
        try:
            data = jq._get("/fins/summary", {"date": d}, use_cache=True)
            row_count = len(data.get("data", []))
            succeeded += 1
            _append_progress({"date": d, "status": "ok", "rows": row_count, "kind": "fins_summary_by_date"})
        except Exception as error:
            failed += 1
            _append_progress({"date": d, "status": "error", "error": str(error)[:300], "kind": "fins_summary_by_date"})
        if (i + 1) % 20 == 0 or (i + 1) == len(days):
            elapsed = time.time() - start_time
            print(f"[fins_summary_by_date {i+1}/{len(days)}] ok={succeeded} failed={failed} "
                  f"elapsed={elapsed:.0f}s", flush=True)

    return {"trading_days_total": len(days), "succeeded": succeeded, "failed": failed}


def cross_check_trading_calendar(daily_dates: list[str], rng: tuple[str, str]) -> dict:
    """holidaysライブラリ(market_calendar.is_market_holiday)で予測した取引日と、
    実際にJ-Quantsから空でない応答が返った日を比較する(指示書「JPX営業日
    カレンダーと照合し、取得漏れを確認する」)。
    """
    expected = set(trading_days(rng[0], rng[1]))
    actual = set(daily_dates)
    missing_from_actual = sorted(expected - actual)  # 取引日と予測したが未取得
    unexpected_in_actual = sorted(actual - expected)  # 休場日と予測したが取得できた
    return {
        "expected_trading_days": len(expected),
        "actual_fetched_days": len(actual),
        "missing_from_actual": missing_from_actual,
        "unexpected_extra_days": unexpected_in_actual,
    }


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    rng = jq.get_subscription_date_range()
    if rng is None:
        raise RuntimeError("could not determine subscription date range")
    master_result = fetch_master_snapshots(rng, granularity="week", limit=limit and max(limit // 5, 1))
    daily_result = fetch_all_daily_bars(rng, limit=limit)
    print(json.dumps({"master": master_result, "daily": daily_result}, indent=2, ensure_ascii=False))
