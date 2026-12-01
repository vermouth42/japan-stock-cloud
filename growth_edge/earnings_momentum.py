"""戦略A: 決算サプライズ・モメンタム(指示書4章)。

決算発表日時・市場予想データが無料・無契約では自動取得できない(DATA_AUDIT.md)ため、
本関数は外部から EarningsEvent のリストを与えられた場合のみシグナルを生成する。
与えられなければ空リストを返す(シグナルを捏造しない)。したがって本戦略の
「実データによる正式バックテスト」は現時点では実施できず、IMPLEMENTATION_STATUS.md
に「データ未接続」として明記する。関数自体はデータが接続されれば動作する。

VWAPは分足データが無い(日足のみ)ため、代表値(高値+安値+終値)/3を日次近似として
用いる。厳密なVWAPではないことを明示する。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fundamentals import EarningsEvent


@dataclass
class EarningsMomentumSignal:
    date: str
    code: str
    entry_price: float
    gap_pct: float
    relative_volume: float
    surprise_pct: float
    reasons: list[str]


def _typical_price(bar: dict) -> float:
    return (float(bar["high"]) + float(bar["low"]) + float(bar["close"])) / 3


def detect_earnings_momentum_signals(
    bars: list[dict],
    earnings_events: list[EarningsEvent],
    *,
    surprise_threshold_pct: float = 20.0,
    gap_min_pct: float = 3.0,
    gap_max_pct: float = 15.0,
    relative_volume_min: float = 3.0,
) -> list[EarningsMomentumSignal]:
    if not earnings_events:
        return []

    by_date = {b["date"]: b for b in bars}
    dates_sorted = [b["date"] for b in bars]
    signals: list[EarningsMomentumSignal] = []

    for event in earnings_events:
        surprise = event.surprise_pct_vs_consensus()
        basis_ok = surprise is not None and surprise >= surprise_threshold_pct
        if not basis_ok:
            surprise = event.surprise_pct_vs_guidance()
            basis_ok = surprise is not None and surprise >= surprise_threshold_pct
        if not basis_ok:
            continue

        announced_date = event.announced_at.date().isoformat()
        # 発表翌営業日(発表が引け後なら翌営業日、前なら当日)に反応すると仮定。
        try:
            idx = dates_sorted.index(announced_date)
        except ValueError:
            continue
        react_idx = idx + 1 if event.announced_at.hour >= 15 else idx
        if react_idx >= len(bars) or react_idx == 0:
            continue

        today, prior = bars[react_idx], bars[react_idx - 1]
        gap_pct = (float(today["open"]) - float(prior["close"])) / float(prior["close"]) * 100
        if not (gap_min_pct <= gap_pct <= gap_max_pct):
            continue

        volumes = [float(b["volume"]) for b in bars[max(0, react_idx - 25):react_idx]]
        if len(volumes) < 10:
            continue
        avg_volume = sum(volumes) / len(volumes)
        relative_volume = float(today["volume"]) / avg_volume if avg_volume > 0 else 0.0
        if relative_volume < relative_volume_min:
            continue

        signals.append(EarningsMomentumSignal(
            date=today["date"], code=today["code"], entry_price=float(today["close"]),
            gap_pct=gap_pct, relative_volume=relative_volume, surprise_pct=surprise,
            reasons=["earnings_surprise_ok", "gap_in_range", "relative_volume_ok"],
        ))
    return signals
