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

    第2回独立監査準備指示3章対応: `eligible`は訂正開示(is_correction=True)を
    事前に除外した集合を渡すこと(main()側で除外する。同一決算期を二重に数える
    ことを防ぐため)。guidance_surprise_pctは期間が一致する場合のみ算出済み
    (strategy_a_fundamentals.build_earnings_events参照、FY実績vsFY予想・
    2Q実績vs2Q予想のみ。1Q・3Qは常にNone=データ不足)。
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


def _period_breakdown(all_events: list[dict]) -> dict:
    """第2回独立監査準備指示3章「期間別欠損数と有効標本数の記録」への対応。
    CurPerType別に、総数・実績開示数・訂正数・サプライズ算出可否・前年同期比
    除外理由を集計する(捏造しない。算出できない理由をそのまま記録する)。
    """
    by_period: dict[str, dict] = {}
    for e in all_events:
        key = e["cur_per_type"] or "unknown"
        b = by_period.setdefault(key, {
            "total_disclosures": 0, "actual_disclosures": 0, "corrections": 0,
            "guidance_surprise_available": 0, "guidance_surprise_basis_counts": {},
            "guidance_surprise_missing_data_insufficient": 0,
            "yoy_available": 0, "yoy_excluded_reasons": {}, "yoy_no_prior_year": 0,
        })
        b["total_disclosures"] += 1
        if e["is_actual_disclosure"]:
            b["actual_disclosures"] += 1
        if e["is_correction"]:
            b["corrections"] += 1
        if e["guidance_surprise_pct"] is not None:
            b["guidance_surprise_available"] += 1
            basis = e["guidance_surprise_basis"] or "unknown"
            b["guidance_surprise_basis_counts"][basis] = b["guidance_surprise_basis_counts"].get(basis, 0) + 1
        elif e["is_actual_disclosure"]:
            b["guidance_surprise_missing_data_insufficient"] += 1
        if e["yoy_sales_growth_pct"] is not None:
            b["yoy_available"] += 1
        elif e["yoy_excluded_reason"] is not None:
            reason = e["yoy_excluded_reason"]
            b["yoy_excluded_reasons"][reason] = b["yoy_excluded_reasons"].get(reason, 0) + 1
        elif e["is_actual_disclosure"]:
            b["yoy_no_prior_year"] += 1
    return by_period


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
                "doc_type": ev.doc_type, "is_actual_disclosure": ev.is_actual_disclosure,
                "is_correction": ev.is_correction,
                "cur_per_type": ev.cur_per_type,
                "guidance_surprise_pct": ev.guidance_surprise_pct,
                "guidance_surprise_basis": ev.guidance_surprise_basis,
                "fy_progress_ratio_pct": ev.fy_progress_ratio_pct,
                "is_upward_revision": ev.is_upward_revision,
                "yoy_sales_growth_pct": ev.yoy_sales_growth_pct,
                "yoy_op_growth_pct": ev.yoy_op_growth_pct,
                "is_revenue_and_profit_growth": ev.is_revenue_and_profit_growth,
                "yoy_excluded_reason": ev.yoy_excluded_reason,
                "is_op_accelerating": saf.is_op_accelerating(events, i),
                "is_after_market_close": ev.is_after_market_close,
                "disc_time_known": ev.disc_time_known,
                "retrospective_restatement": ev.retrospective_restatement,
                "reaction": reaction,
            })

    period_breakdown = _period_breakdown(all_events)

    print(f"codes checked: {len(codes)}, total earnings events: {len(all_events)}")

    # 点時点のグロース市場+時価総額50-300億円ユニバースに限定する(戦略Bと同じ
    # 先読み・生存者バイアス排除ロジック、指示書6章)。
    membership = jb.build_growth_membership_by_snapshot(master_dates)
    eligible = []
    eligible_including_corrections = []
    corrections_excluded_count = 0
    for e in all_events:
        if e["reaction"] is None:
            continue
        if not jb.is_growth_as_of(e["disc_date"], membership, e["code"]):
            continue
        bars = bars_by_code.get(e["code"])
        cap = jb.market_cap_jpy_at_open(bars, e["disc_date"]) if bars else None
        if cap is None or not (jb.MARKET_CAP_MIN_JPY <= cap <= jb.MARKET_CAP_MAX_JPY):
            continue
        eligible_including_corrections.append(e)
        # 第2回独立監査準備指示3章対応: 訂正開示は主要集計から除外する(同一決算期の
        # 原開示と訂正の両方を別個の「新規の決算サプライズ」として二重に数えない)。
        # 除外件数はeligible_events_corrections_excluded_countとして別途記録する。
        if e["is_correction"]:
            corrections_excluded_count += 1
            continue
        eligible.append(e)

    summary = _summarize_eligible_events(eligible)
    print(f"eligible events (growth + cap-band, excl. corrections): {len(eligible)}")
    print(f"  of which corrections excluded: {corrections_excluded_count}")
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))

    # 公開リポジトリに保存するのは集計結果のみとする(指示書「APIキー・ライセンス
    # 制限のある生データを公開リポジトリに保存しない」。全37,588件の個別イベントは
    # J-Quantsの財務データから導出した大量の詳細データであり、生データに近いため
    # cache/(Git管理対象外)にのみ保存し、リポジトリにコミットする結果ファイルには
    # 集計統計のみを含める)。
    out = {"fins_summary_dates": len(fins_dates), "codes_with_fins_data": len(codes),
           "total_events": len(all_events),
           "eligible_events_count": len(eligible),
           "eligible_events_including_corrections_count": len(eligible_including_corrections),
           "eligible_events_corrections_excluded_count": corrections_excluded_count,
           "period_breakdown": period_breakdown,
           "summary": summary}
    (ROOT / "jquants_strategy_a_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    full_out = dict(out, events=all_events)
    (ROOT / "cache" / "jquants_strategy_a_events_full.json").write_text(
        json.dumps(full_out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


if __name__ == "__main__":
    import sys
    # 第2回独立監査準備指示の再検証は既存キャッシュのみで行う(指示書8章
    # 「無断の追加データ取得」禁止・監査スクリプトの既存パターン[audit_reproduce_v9.py
    # 等]に合わせる)。ネット取得が必要になった場合は例外で明示的に停止する
    # (黙ってフォールバックしない)。
    jq.CACHE_ONLY_MODE = True
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    main(limit_codes=limit)
