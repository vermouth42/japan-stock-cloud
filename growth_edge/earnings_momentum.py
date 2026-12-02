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

import technicals as tech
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


@dataclass
class RealDisclosureReactionSignal:
    date: str
    code: str
    entry_price: float
    stop_price: float
    gap_pct: float
    relative_volume: float
    disclosed_at_time: str
    reasons: list[str]


def detect_real_disclosure_reaction_signals(
    bars: list[dict],
    disclosure_dates: list[tuple[str, str]],  # [(disclosed_date, disclosed_time), ...]
    *,
    gap_min_pct: float = 3.0,
    gap_max_pct: float = 15.0,
    relative_volume_min: float = 3.0,
    atr_stop_multiple: float = 1.5,
) -> list[RealDisclosureReactionSignal]:
    """Ver.8.1追加: TDnetで実際に取得した決算短信・業績予想修正の公開時刻(実データ)を
    使った探索的バックテスト用。市場予想データが無いため「サプライズ%20以上」の判定は
    行わず、公開翌営業日(15時以降公開は翌営業日、それ以前は当日)の寄付きギャップと
    相対出来高のみで判定する。指示書本来の基準より緩い簡易版であり、正式検証ではない
    (IMPLEMENTATION_STATUS.md参照)。

    Ver.8.2で修正: 同一銘柄・同一日に複数件の開示(例: 決算短信と業績予想の修正が
    同時刻に別々に公開される)があると同じ取引機会が重複してシグナル化され、資金管理の
    同時保有枠を一つの銘柄で二重に消費してしまうバグが見つかった(実装監査で発見)。
    同一日付は1件に統合する(最も早い公開時刻を採用)。
    """
    dates_sorted = [b["date"] for b in bars]
    atr_series = tech.atr(bars, period=14)
    signals: list[RealDisclosureReactionSignal] = []

    deduped: dict[str, str] = {}
    for disclosed_date, disclosed_time in disclosure_dates:
        if disclosed_date not in deduped or disclosed_time < deduped[disclosed_date]:
            deduped[disclosed_date] = disclosed_time

    for disclosed_date, disclosed_time in sorted(deduped.items()):
        try:
            idx = dates_sorted.index(disclosed_date)
        except ValueError:
            continue
        hour = int(disclosed_time.split(":")[0])
        react_idx = idx + 1 if hour >= 15 else idx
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

        atr_value = atr_series[react_idx]
        if atr_value is None or atr_value <= 0:
            continue
        entry_price = float(today["close"])
        stop_price = entry_price - atr_value * atr_stop_multiple
        if stop_price >= entry_price:
            continue

        signals.append(RealDisclosureReactionSignal(
            date=today["date"], code=today["code"], entry_price=entry_price, stop_price=stop_price,
            gap_pct=gap_pct, relative_volume=relative_volume, disclosed_at_time=disclosed_time,
            reasons=["real_tdnet_disclosure", "gap_in_range", "relative_volume_ok"],
        ))
    return signals
