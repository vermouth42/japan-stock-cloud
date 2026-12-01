"""データ監査(指示書9章)の実行可能版。DATA_AUDIT.mdの記述を機械的に検証する。

「取得不能なデータを捏造しない」ことを保証するため、各データ項目について
実際に値が入っているかどうかを確認し、欠損を欠損のまま報告する。本スクリプトは
判定結果をJSONで返す。人間向けの説明文はDATA_AUDIT.mdに記載しているため、
ここでは機械的に検査可能な事実のみを扱う。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def audit_ver75_rolling_window() -> dict:
    """Ver.7.5(ルートのprices.csv)のローリングウィンドウの実際の長さを確認する。"""
    path = ROOT.parent / "prices.csv"
    if not path.exists():
        return {"available": False, "reason": "prices.csv not found"}
    dates_by_code: dict[str, set[str]] = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            dates_by_code.setdefault(row["コード"], set()).add(row["日付"])
    counts = [len(v) for v in dates_by_code.values()]
    return {
        "available": True,
        "codes": len(dates_by_code),
        "min_sessions_per_code": min(counts) if counts else 0,
        "max_sessions_per_code": max(counts) if counts else 0,
        "note": "毎回フルリフレッシュのローリングウィンドウであり、カレンダー上で蓄積はしない",
    }


def audit_growth_edge_cache() -> dict:
    """growth_edge独自取得(data_fetch.py)のキャッシュの実際の長さを確認する。"""
    path = ROOT / "cache" / "growth_daily.csv"
    if not path.exists():
        return {"available": False, "reason": "cache/growth_daily.csv not found. "
                                                "data_fetch.pyを実行してください。"}
    dates_by_code: dict[str, list[str]] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            dates_by_code.setdefault(row["code"], []).append(row["date"])
    counts = [len(v) for v in dates_by_code.values()]
    all_dates = sorted({d for v in dates_by_code.values() for d in v})
    return {
        "available": True,
        "codes": len(dates_by_code),
        "min_sessions_per_code": min(counts) if counts else 0,
        "max_sessions_per_code": max(counts) if counts else 0,
        "date_range": [all_dates[0], all_dates[-1]] if all_dates else None,
    }


def audit_missing_fields() -> dict:
    """スコアリング・各戦略が実際に使っているデータソースのうち、
    自動取得できていない項目を明示する(DATA_AUDIT.mdの要約を機械的に再掲)。
    """
    return {
        "market_cap_jpy_timeseries": "未接続(無料・無契約データ源が無い)",
        "float_shares": "未接続",
        "margin_balance_and_short_interest": "未接続",
        "earnings_calendar_and_consensus": "未接続(人による入力が前提)",
        "official_announcement_timestamps": "未接続(人による入力が前提)",
        "intraday_1_5_15min_bars_multi_year": "未接続(無料APIは1分≒6日、5-15分≒55-60日が上限)",
        "market_segment_growth_domestic": "接続済み(JPX公式一覧、無料・無登録)",
        "daily_ohlcv_long_history": "接続済み(Yahoo Finance無料API、独自取得、約4年)",
    }


def run_full_audit() -> dict:
    return {
        "ver75_rolling_window": audit_ver75_rolling_window(),
        "growth_edge_cache": audit_growth_edge_cache(),
        "missing_fields": audit_missing_fields(),
    }


if __name__ == "__main__":
    print(json.dumps(run_full_audit(), ensure_ascii=False, indent=2))
