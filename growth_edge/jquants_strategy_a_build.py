"""戦略A: 決算モメンタム(会社予想比較型)の実データ検証(Ver.8.8、指示書4章)。

jquants_bulk_fetch_v88.pyが取得したfins/summaryキャッシュ(date単位、全市場)と、
既存のbars_by_code(日足、jquants_backtest_build.py)を組み合わせ、決算イベント
ごとの株価反応(初動・翌営業日・3営業日・5営業日)を計算する。

**開示前の約定は禁止する**(指示書6章)。開示日時から見て、翌営業日の寄付きが
最初の約定可能日である(strategy_a_fundamentals.first_tradeable_session)。
場中発表・引け後発表を区別し(is_after_market_close)、どちらも「開示日の次の
営業日」が最初の新規発注可能日である点は同じだが、場中発表の場合はその日の
引けにかけての動きに既に反応が含まれている可能性がある(日足では区別できない
ため、本モジュールは「次の営業日の寄付き以降」のみを約定可能とみなす保守的な
前提を置く)。
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import jquants_backtest_build as jb
import jquants_client as jq
import strategy_a_fundamentals as saf

ROOT = Path(__file__).resolve().parent


def load_fins_summary_dates() -> list[str]:
    """進捗ログからfins_summary_by_date(date単位、全市場)の取得済み日付を読む。"""
    lines = [json.loads(l) for l in (ROOT / "cache" / "jquants_bulk_fetch_progress.jsonl")
             .read_text(encoding="utf-8").splitlines()]
    return sorted({l["date"] for l in lines
                   if l.get("kind") == "fins_summary_by_date" and l.get("status") == "ok"})


def build_fins_summary_by_code(fins_dates: list[str]) -> dict[str, list[dict]]:
    """date単位のfins/summaryレスポンス(キャッシュ済み)をcode単位に再構成する。"""
    by_code: dict[str, list[dict]] = defaultdict(list)
    for d in fins_dates:
        data = jq._get("/fins/summary", {"date": d}, use_cache=True)
        for row in data.get("data", []):
            code = row.get("Code")
            if code:
                by_code[code].append(row)
    return by_code


def compute_price_reaction(bars: list[dict], disc_date: str, disc_time: str) -> dict | None:
    """開示後の株価反応(初動・翌営業日寄付き起点の3・5営業日リターン)を計算する。
    データが無い場合はNone(捏造しない)。
    """
    dates = [b["date"] for b in bars]
    entry_date = saf.first_tradeable_session(disc_date, disc_time, dates)
    if entry_date is None:
        return None
    by_date = {b["date"]: b for b in bars}
    idx = dates.index(entry_date)
    entry_bar = by_date[entry_date]
    entry_open = entry_bar["open"]

    def return_pct(sessions_ahead: int) -> float | None:
        target_idx = idx + sessions_ahead - 1
        if target_idx >= len(dates):
            return None
        target_close = by_date[dates[target_idx]]["close"]
        if entry_open == 0:
            return None
        return (target_close - entry_open) / entry_open * 100

    prior_idx = idx - 1
    prior_close = by_date[dates[prior_idx]]["close"] if prior_idx >= 0 else None
    gap_pct = ((entry_open - prior_close) / prior_close * 100) if prior_close else None

    return {
        "entry_date": entry_date,
        "gap_pct_at_open": gap_pct,
        "return_pct_1_session": return_pct(1),
        "return_pct_3_sessions": return_pct(3),
        "return_pct_5_sessions": return_pct(5),
    }


def main(limit_codes: int | None = None) -> dict:
    master_dates, daily_dates = jb.load_progress_dates()
    bars_by_code = jb.build_bars_by_code(daily_dates)

    fins_dates = load_fins_summary_dates()
    print(f"fins/summary dates available: {len(fins_dates)}")
    fins_by_code = build_fins_summary_by_code(fins_dates)
    print(f"codes with at least one disclosure in range: {len(fins_by_code)}")

    codes = sorted(fins_by_code.keys())
    if limit_codes:
        codes = codes[:limit_codes]

    all_events = []
    for code in codes:
        rows = fins_by_code[code]
        events = saf.build_earnings_events(code, rows)
        bars = bars_by_code.get(code)
        for i, ev in enumerate(events):
            reaction = compute_price_reaction(bars, ev.disc_date, ev.disc_time) if bars else None
            all_events.append({
                "code": code, "disc_date": ev.disc_date, "disc_time": ev.disc_time,
                "cur_per_type": ev.cur_per_type,
                "guidance_surprise_pct": ev.guidance_surprise_pct,
                "is_upward_revision": ev.is_upward_revision,
                "yoy_sales_growth_pct": ev.yoy_sales_growth_pct,
                "yoy_op_growth_pct": ev.yoy_op_growth_pct,
                "is_revenue_and_profit_growth": ev.is_revenue_and_profit_growth,
                "is_op_accelerating": saf.is_op_accelerating(events, i),
                "is_after_market_close": ev.is_after_market_close,
                "reaction": reaction,
            })

    print(f"codes checked: {len(codes)}, total earnings events: {len(all_events)}")

    out = {"fins_summary_dates": len(fins_dates), "codes_with_fins_data": len(codes),
           "total_events": len(all_events), "events": all_events}
    (ROOT / "jquants_strategy_a_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


if __name__ == "__main__":
    import sys
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    main(limit_codes=limit)
