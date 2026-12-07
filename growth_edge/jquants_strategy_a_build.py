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


def _avg(values: list[float | None]) -> float | None:
    clean = [v for v in values if v is not None]
    return sum(clean) / len(clean) if clean else None


def _summarize_group(events: list[dict]) -> dict:
    return {
        "n": len(events),
        "avg_return_pct_1_session": _avg([e["reaction"]["return_pct_1_session"] for e in events]),
        "avg_return_pct_3_sessions": _avg([e["reaction"]["return_pct_3_sessions"] for e in events]),
        "avg_return_pct_5_sessions": _avg([e["reaction"]["return_pct_5_sessions"] for e in events]),
    }


def _summarize_eligible_events(eligible: list[dict]) -> dict:
    """点時点のグロース+時価総額ユニバースに限定したイベント全体・カテゴリ別の
    平均株価反応を集計する(指示書「後から上昇銘柄だけを選んで材料を関連付け
    ることは禁止する」に従い、カテゴリは事前に定義したもののみ、結果を見てから
    新しいカテゴリを追加していない)。
    """
    with_surprise = [e for e in eligible if e["guidance_surprise_pct"] is not None]
    return {
        "all": _summarize_group(eligible),
        "positive_guidance_surprise": _summarize_group(
            [e for e in with_surprise if e["guidance_surprise_pct"] > 0]),
        "negative_or_zero_guidance_surprise": _summarize_group(
            [e for e in with_surprise if e["guidance_surprise_pct"] <= 0]),
        "upward_revision": _summarize_group([e for e in eligible if e["is_upward_revision"] is True]),
        "no_upward_revision": _summarize_group([e for e in eligible if e["is_upward_revision"] is False]),
        "revenue_and_profit_growth": _summarize_group(
            [e for e in eligible if e["is_revenue_and_profit_growth"] is True]),
        "no_revenue_and_profit_growth": _summarize_group(
            [e for e in eligible if e["is_revenue_and_profit_growth"] is False]),
        "op_accelerating": _summarize_group([e for e in eligible if e["is_op_accelerating"] is True]),
        "op_not_accelerating": _summarize_group([e for e in eligible if e["is_op_accelerating"] is False]),
    }


def main(limit_codes: int | None = None) -> dict:
    master_dates, daily_dates = jb.load_progress_dates()
    # Ver.9.0追加監査指示書「valuationへのMktCap移行」対応(DECISION_LOG.md参照)。
    market_cap_from_valuation = jb.build_market_cap_by_code_from_valuation(daily_dates)
    bars_by_code = jb.build_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)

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

    # 点時点のグロース市場+時価総額50-300億円ユニバースに限定する(戦略Bと同じ
    # 先読み・生存者バイアス排除ロジック、指示書6章)。
    membership = jb.build_growth_membership_by_snapshot(master_dates)
    eligible = []
    for e in all_events:
        if e["reaction"] is None:
            continue
        if not jb.is_growth_as_of(e["disc_date"], membership, e["code"]):
            continue
        bars = bars_by_code.get(e["code"])
        cap = jb.market_cap_jpy_at_open(bars, e["disc_date"]) if bars else None
        if cap is None or not (jb.MARKET_CAP_MIN_JPY <= cap <= jb.MARKET_CAP_MAX_JPY):
            continue
        eligible.append(e)

    summary = _summarize_eligible_events(eligible)
    print(f"eligible events (growth + cap-band): {len(eligible)}")
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))

    # 公開リポジトリに保存するのは集計結果のみとする(指示書「APIキー・ライセンス
    # 制限のある生データを公開リポジトリに保存しない」。全37,588件の個別イベントは
    # J-Quantsの財務データから導出した大量の詳細データであり、生データに近いため
    # cache/(Git管理対象外)にのみ保存し、リポジトリにコミットする結果ファイルには
    # 集計統計のみを含める)。
    out = {"fins_summary_dates": len(fins_dates), "codes_with_fins_data": len(codes),
           "total_events": len(all_events), "eligible_events_count": len(eligible),
           "summary": summary}
    (ROOT / "jquants_strategy_a_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    full_out = dict(out, events=all_events)
    (ROOT / "cache" / "jquants_strategy_a_events_full.json").write_text(
        json.dumps(full_out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


if __name__ == "__main__":
    import sys
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    main(limit_codes=limit)
