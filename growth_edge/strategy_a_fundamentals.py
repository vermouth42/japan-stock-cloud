"""戦略A: 決算モメンタム(会社予想比較型)のイベント抽出(Ver.8.8、指示書4章)。

J-Quants `/v2/fins/summary`の実際のフィールド(DiscDate/DiscTime・実績
Sales/OP/OdP/NP/EPS・会社予想FSales/FOP/FOdP/FNP/FEPS、いずれも各開示時点で
公表されていた値そのもの)から、以下を定量化する。

**市場コンセンサスはEDINET・J-Quantsのいずれにも存在しないため(DATA_SOURCE_MATRIX.md、
確認済み)、本モジュールは「会社予想比較型」の単一戦略として実装する**
(指示書「市場コンセンサスが取得できない場合は、会社予想比較型として独立した
戦略にする」)。

**過去の会社予想は当時公表されていた値をそのまま使う**(指示書「訂正後の数値を
遡及適用しない」)。具体的には、ある開示時点iの実績を評価する際、その直前の
開示(i-1)が当時公表していた会社予想(FNP等)をそのまま比較対象とする。後から
修正された予想・実績を遡って適用することはしない。
"""
from __future__ import annotations

from dataclasses import dataclass

import market_calendar as mcal


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass
class EarningsEvent:
    code: str
    disc_date: str
    disc_time: str
    cur_per_type: str | None     # "1Q"/"2Q"/"3Q"/"FY"等
    cur_fy_end: str | None
    sales: float | None
    op: float | None
    np: float | None
    eps: float | None
    forecast_np_asof_prior_disclosure: float | None  # 直前開示時点で公表されていたFNP(同一FY)
    guidance_surprise_pct: float | None   # (np - forecast_np_asof_prior_disclosure) / |forecast|
    is_upward_revision: bool | None       # 直前開示と同一FYのFNPが上方修正されたか
    yoy_sales_growth_pct: float | None    # 同じCurPerTypeの前年同期比(Sales)
    yoy_op_growth_pct: float | None       # 同上(OP)
    is_revenue_and_profit_growth: bool | None  # 増収増益(Sales・NPとも前年同期比プラス)
    is_after_market_close: bool | None    # 開示時刻が取引時間後かどうか(market_calendar)


def build_earnings_events(code: str, rows: list[dict]) -> list[EarningsEvent]:
    """1銘柄分のfins/summary応答(古い順でなくてもよい)から、開示順に並べた
    EarningsEventの列を構築する。各フィールドが計算できない場合はNoneとし、
    欠損を捏造しない。
    """
    sorted_rows = sorted(rows, key=lambda r: (r.get("DiscDate") or "", r.get("DiscTime") or ""))

    events: list[EarningsEvent] = []
    for i, row in enumerate(sorted_rows):
        disc_date = row.get("DiscDate") or ""
        disc_time = row.get("DiscTime") or ""
        cur_per_type = row.get("CurPerType") or None
        cur_fy_end = row.get("CurFYEn") or None
        sales = _to_float(row.get("Sales"))
        op = _to_float(row.get("OP"))
        np_ = _to_float(row.get("NP"))
        eps = _to_float(row.get("EPS"))

        # --- 会社予想比サプライズ(直前開示が当時公表していた同一FYのFNPと比較) ---
        forecast_np_prior = None
        is_upward_revision = None
        prior = sorted_rows[i - 1] if i > 0 else None
        if prior is not None and prior.get("CurFYEn") == cur_fy_end:
            forecast_np_prior = _to_float(prior.get("FNP"))
            cur_fnp = _to_float(row.get("FNP"))
            if forecast_np_prior is not None and cur_fnp is not None:
                is_upward_revision = cur_fnp > forecast_np_prior

        guidance_surprise_pct = None
        if forecast_np_prior is not None and np_ is not None and forecast_np_prior != 0:
            guidance_surprise_pct = (np_ - forecast_np_prior) / abs(forecast_np_prior) * 100

        # --- 前年同期比(同じCurPerTypeかつ、対象期間の開始年(CurPerSt)が
        # ちょうど1年前の開示を探す)。DiscDateの近さだけで判定すると、同じ
        # 決算期について数か月後に出る訂正版・別形式の開示(例: 短信と有報で
        # 同じCurPerType="FY"が近接する)を誤って「前年同期」と判定してしまう
        # ため、CurPerStの年を厳密に比較する。
        yoy_sales_growth = yoy_op_growth = None
        same_type_prior = None
        cur_per_st = row.get("CurPerSt") or ""
        cur_year = cur_per_st[:4] if len(cur_per_st) >= 4 and cur_per_st[:4].isdigit() else None
        if cur_year is not None:
            target_year = str(int(cur_year) - 1)
            for j in range(i - 1, -1, -1):
                candidate = sorted_rows[j]
                cand_per_st = candidate.get("CurPerSt") or ""
                if (candidate.get("CurPerType") == cur_per_type
                        and cand_per_st[:4] == target_year):
                    same_type_prior = candidate
                    break
        if same_type_prior is not None:
            prior_sales = _to_float(same_type_prior.get("Sales"))
            prior_op = _to_float(same_type_prior.get("OP"))
            if prior_sales not in (None, 0) and sales is not None:
                yoy_sales_growth = (sales - prior_sales) / abs(prior_sales) * 100
            if prior_op not in (None, 0) and op is not None:
                yoy_op_growth = (op - prior_op) / abs(prior_op) * 100

        is_revenue_and_profit_growth = None
        if yoy_sales_growth is not None and np_ is not None and same_type_prior is not None:
            prior_np = _to_float(same_type_prior.get("NP"))
            if prior_np is not None:
                is_revenue_and_profit_growth = (yoy_sales_growth > 0) and (np_ > prior_np)

        is_after_close = None
        if disc_date and disc_time:
            try:
                # J-QuantsのDiscTimeは"HH:MM:SS"だが、is_after_market_closeは
                # "HH:MM"を期待する("HH:MM:SS"のままだとsplit(":")が3要素になり
                # 2変数へのunpackでValueErrorになっていた、Ver.8.8で修正)。
                is_after_close = mcal.is_after_market_close(disc_date, disc_time[:5])
            except (ValueError, TypeError):
                is_after_close = None

        events.append(EarningsEvent(
            code=code, disc_date=disc_date, disc_time=disc_time,
            cur_per_type=cur_per_type, cur_fy_end=cur_fy_end,
            sales=sales, op=op, np=np_, eps=eps,
            forecast_np_asof_prior_disclosure=forecast_np_prior,
            guidance_surprise_pct=guidance_surprise_pct,
            is_upward_revision=is_upward_revision,
            yoy_sales_growth_pct=yoy_sales_growth, yoy_op_growth_pct=yoy_op_growth,
            is_revenue_and_profit_growth=is_revenue_and_profit_growth,
            is_after_market_close=is_after_close,
        ))
    return events


def is_op_accelerating(events: list[EarningsEvent], index: int) -> bool | None:
    """営業利益の加速(同じCurPerTypeの前回のYoY成長率より今回のYoY成長率が高いか)。
    判定できない場合はNoneを返す(捏造しない)。
    """
    current = events[index]
    if current.yoy_op_growth_pct is None:
        return None
    for j in range(index - 1, -1, -1):
        if events[j].cur_per_type == current.cur_per_type:
            if events[j].yoy_op_growth_pct is None:
                return None
            return current.yoy_op_growth_pct > events[j].yoy_op_growth_pct
    return None


def first_tradeable_session(disc_date: str, disc_time: str, trading_dates: list[str]) -> str | None:
    """開示日時から見て、最初に新規の情報で取引できる営業日を返す(指示書
    「開示前の約定は禁止する」「引け後発表と場中発表を区別する」への対応)。

    場中発表(引け前)なら、その開示日の大引け後の反応として翌営業日の寄付きから
    取引可能(=反応はdisc_date自体の引けの後、次の営業日)。引け後発表なら、
    その開示日の次の営業日の寄付きから取引可能。いずれも「開示日の次の営業日」が
    最初の約定可能日である(日足ベースでは当日の引け後の情報を当日中には使えない
    ため、場中発表か引け後発表かで最初の約定可能日自体は変わらないが、場中発表の
    場合は当日の「引けにかけての動き」が既に反応を含みうる点が異なる。本関数は
    「新規発注が可能な最初の営業日」のみを返し、場中の反応を取り込むかどうかは
    呼び出し側の責任とする)。
    """
    later = [d for d in trading_dates if d > disc_date]
    return later[0] if later else None
