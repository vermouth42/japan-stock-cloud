"""需給分析スコア(指示書5章、40点)。

実データ(日足OHLCV)から自動計算できるのは「売買代金」と「出来高倍率(相対出来高)」のみ。
浮動株数・浮動株時価総額・浮動株回転率・信用買残・売残・空売り残高・ロックアップ・増資は、
DATA_AUDIT.mdで確認した通り無料・無契約の自動データ源が無いため、与えられた場合のみ
計算し、無い場合は欠損として明示する(捏造しない)。

「同時刻比較の相対出来高」は本来イントラデイ(分足)が必要だが、Yahoo Finance無料APIの
分足は直近55〜60日程度しか遡れず(DATA_AUDIT.md参照)、複数年バックテストには使えない。
そのため本バックテストでは日足ベースの相対出来高(technicals.relative_volume)で代替し、
「同時刻」の厳密な比較ではないことを明示する。
"""
from __future__ import annotations

from dataclasses import dataclass

import technicals as tech
from fundamentals import ComponentScore


@dataclass
class FloatData:
    float_shares: float | None = None
    float_market_cap_jpy: float | None = None
    margin_buy_balance: float | None = None
    margin_sell_balance: float | None = None
    short_interest_shares: float | None = None
    lockup_active: bool | None = None
    recent_equity_issuance: bool | None = None


def turnover_value_score(bars: list[dict], *, max_points: float, lookback: int = 20,
                          high_turnover_jpy: float = 300_000_000) -> ComponentScore:
    """直近lookback営業日の平均売買代金が高いほど加点(高流動性ほど約定しやすい)。"""
    if len(bars) < lookback:
        return ComponentScore("turnover_value", max_points, None, "missing_data", "日数不足")
    window = bars[-lookback:]
    avg_turnover = sum(float(b["close"]) * float(b["volume"]) for b in window) / lookback
    ratio = min(avg_turnover / high_turnover_jpy, 1.0)
    return ComponentScore("turnover_value", max_points, max_points * ratio, "computed",
                           f"avg_turnover_jpy={avg_turnover:,.0f}")


def relative_volume_score(bars: list[dict], *, max_points: float,
                           strong_ratio: float = 3.0) -> ComponentScore:
    rel_vol = tech.relative_volume(bars, lookback=25)
    latest = rel_vol[-1] if rel_vol else None
    if latest is None:
        return ComponentScore("relative_volume", max_points, None, "missing_data", "日数不足")
    ratio = min(latest / strong_ratio, 1.0)
    return ComponentScore("relative_volume", max_points, max_points * ratio, "computed",
                           f"relative_volume={latest:.2f}x (日足ベース、同時刻比較ではない)")


def float_turnover_score(float_data: FloatData | None, bars: list[dict], *,
                          max_points: float) -> ComponentScore:
    if float_data is None or float_data.float_shares is None:
        return ComponentScore("float_turnover", max_points, None, "missing_data",
                               "浮動株データ未接続")
    volume = float(bars[-1]["volume"]) if bars else 0.0
    ratio = min(volume / float_data.float_shares, 1.0) if float_data.float_shares else 0.0
    return ComponentScore("float_turnover", max_points, max_points * ratio, "computed")


def margin_and_short_score(float_data: FloatData | None, *, max_points: float) -> ComponentScore:
    if float_data is None or float_data.margin_buy_balance is None:
        return ComponentScore("margin_and_short", max_points, None, "missing_data",
                               "信用残・空売りデータ未接続")
    # 信用買残が売残に対して過大だと将来の売り圧力(逆日歩・利益確定売り)リスクが高い。
    buy, sell = float_data.margin_buy_balance, float_data.margin_sell_balance or 0.0
    if buy + sell == 0:
        return ComponentScore("margin_and_short", max_points, max_points, "computed")
    buy_ratio = buy / (buy + sell)
    score = max_points * (1 - buy_ratio)  # 買残比率が高いほど減点
    return ComponentScore("margin_and_short", max_points, score, "computed")


def dilution_and_lockup_score(float_data: FloatData | None, *, max_points: float) -> ComponentScore:
    if float_data is None or float_data.lockup_active is None:
        return ComponentScore("dilution_and_lockup", max_points, None, "missing_data",
                               "ロックアップ・増資データ未接続")
    penalty = 0.0
    if float_data.lockup_active:
        penalty += 0.5
    if float_data.recent_equity_issuance:
        penalty += 0.5
    return ComponentScore("dilution_and_lockup", max_points, max_points * (1 - min(penalty, 1.0)),
                           "computed")


def supply_demand_score(bars: list[dict], float_data: FloatData | None = None, *,
                         total_points: float = 40.0) -> list[ComponentScore]:
    """40点を5要素に配分する。実データで計算できるのはturnover_valueとrelative_volume
    のみなので、この2要素に高い配点を置き、残りはfloat_dataが与えられたときのみ計算する。
    """
    real_data_points = total_points * 0.5
    missing_data_points = total_points - real_data_points
    return [
        turnover_value_score(bars, max_points=real_data_points / 2),
        relative_volume_score(bars, max_points=real_data_points / 2),
        float_turnover_score(float_data, bars, max_points=missing_data_points / 3),
        margin_and_short_score(float_data, max_points=missing_data_points / 3),
        dilution_and_lockup_score(float_data, max_points=missing_data_points / 3),
    ]
