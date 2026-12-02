"""戦略C: 国策・テーマ初動(指示書4章)。

政府発表・政策・企業IRの発表時刻を自動取得できる無料・無契約のデータ源は無い
(DATA_AUDIT.md)。企業の実事業との関連性評価も人による判断が前提。したがって
本関数は外部から MaterialEvent のリストを与えられた場合のみシグナルを生成する。
与えられなければ空リストを返す(シグナルを捏造しない)。
"""
from __future__ import annotations

from dataclasses import dataclass

import market_calendar as mcal
from fundamentals import MaterialEvent


@dataclass
class ThemeMomentumSignal:
    date: str
    code: str
    entry_price: float
    relative_volume: float
    price_change_pct: float
    theme: str
    reasons: list[str]


def detect_theme_momentum_signals(
    bars: list[dict],
    material_events: list[MaterialEvent],
    *,
    relevance_min: float = 0.5,
    relative_volume_min: float = 2.0,
    price_change_min_pct: float = 2.0,
) -> list[ThemeMomentumSignal]:
    if not material_events:
        return []

    dates_sorted = [b["date"] for b in bars]
    signals: list[ThemeMomentumSignal] = []

    for event in material_events:
        if event.business_relevance_score is None or event.business_relevance_score < relevance_min:
            continue  # 材料とテーマの関連性が低い(または未評価)ものは除外

        announced_date = event.announced_at.date().isoformat()
        try:
            idx = dates_sorted.index(announced_date)
        except ValueError:
            continue
        disclosed_time_str = f"{event.announced_at.hour:02d}:{event.announced_at.minute:02d}"
        react_idx = idx + 1 if mcal.is_after_market_close(announced_date, disclosed_time_str) else idx
        if react_idx >= len(bars) or react_idx == 0:
            continue

        today, prior = bars[react_idx], bars[react_idx - 1]
        price_change_pct = (float(today["close"]) - float(prior["close"])) / float(prior["close"]) * 100
        if price_change_pct < price_change_min_pct:
            continue

        volumes = [float(b["volume"]) for b in bars[max(0, react_idx - 25):react_idx]]
        if len(volumes) < 10:
            continue
        avg_volume = sum(volumes) / len(volumes)
        relative_volume = float(today["volume"]) / avg_volume if avg_volume > 0 else 0.0
        if relative_volume < relative_volume_min:
            continue

        signals.append(ThemeMomentumSignal(
            date=today["date"], code=today["code"], entry_price=float(today["close"]),
            relative_volume=relative_volume, price_change_pct=price_change_pct,
            theme=event.theme, reasons=["material_relevance_ok", "volume_surge", "price_up"],
        ))
    return signals
