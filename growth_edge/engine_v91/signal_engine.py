"""② シグナル生成(Ver.9.1エンジン再設計指示2章・3章対応)。

既存breakout.pyのパターン検出ロジックは再利用する(指示書2章「既存モジュールの
再利用は認める」)。breakout.detect_breakout_signals()は調整済み価格系列
(data_provider.build_signal_bars_by_code)に対して呼び出し、連続性が必要な指標
(52週高値・移動平均・ATR等)の計算を変えない。

得られたシグナル(entry_price/stop_price/atr_at_entryが調整済み価格の単位)は、
約定シミュレーション(④execution_sim、生値系列)に渡す前に、このモジュールの
translate_signal_to_raw()で生値の単位に変換する。これが第2回独立監査の実行時
反例(将来の分割が過去の確定利益を変える)への構造的対応そのものである: 変換後の
RawSignalは、その銘柄・その日の生値終値÷調整済み終値という1回限りの比で
固定されるため、キャッシュ取得後にAdj*列が遡及的に改訂されても、過去に発行済みの
RawSignal・それに基づく発注計画・約定結果には一切影響しない。
"""
from __future__ import annotations

from dataclasses import dataclass

import breakout as bo
import technicals as tech

from . import data_provider as dp

ATR_PERIOD = 14  # breakout.detect_breakout_signals内部のtech.atr(bars, period=14)と同じ値


@dataclass
class RawSignal:
    """生値domainに変換済みのシグナル(execution_sim/order_plannerが消費する唯一の形)。"""
    date: str
    code: str
    stop_price: float
    atr_at_entry: float | None
    reasons: list[str]
    adjusted_entry_price_at_signal: float  # 参考値(監査ログ用。発注計画には使わない)


def translate_signal_to_raw(
    sig: bo.BreakoutSignal,
    adj_bar_lookup: dict[str, dict],
    raw_bar_lookup: dict[str, dict],
) -> RawSignal | None:
    """シグナル発行日(sig.date)のraw/adjusted比でstop_price・atr_at_entryを変換する。
    その日の生値バーが欠けている(売買停止等)場合はNone(変換不能、測定不能として
    呼び出し元が除外する。捏造しない)。
    """
    adj_bar = adj_bar_lookup.get(sig.date)
    raw_bar = raw_bar_lookup.get(sig.date)
    ratio = dp.raw_adjusted_ratio(raw_bar, adj_bar)
    if ratio is None:
        return None
    return RawSignal(
        date=sig.date, code=sig.code,
        stop_price=sig.stop_price * ratio,
        atr_at_entry=(sig.atr_at_entry * ratio) if sig.atr_at_entry is not None else None,
        reasons=sig.reasons,
        adjusted_entry_price_at_signal=sig.entry_price,
    )


def _recompute_point_in_time_stop(
    sig: bo.BreakoutSignal, raw_bars_sorted: list[dict],
    raw_lookup: dict[str, dict], variant_params: dict,
) -> tuple[float, float | None] | None:
    """第3回独立監査P0-06対応(Ver.9.1.2)。sig.stop_price/atr_at_entryは
    detect_breakout_signals()がグローバルな調整済み系列(将来の企業行動まで
    累積済みのAdjO/AdjH/AdjL/AdjC)から計算したものであり、キャッシュ取得後に
    シグナル日より後の分割が反映される度に丸め誤差程度(反例
    `future_adjusted_rounding`)で変動しうる。本関数はdp.rebase_indicator_window_as_of
    (生値のみを使い、シグナル日までの企業行動だけでリベースする)で再構成した
    局所窓からATR・ストップを再計算し、生値domainのstop_price・atr_at_entryを
    直接返す(呼び出し元はtranslate_signal_to_raw側の比率変換を経由しない)。

    窓が構成できない(直近の履歴が不足)場合はNoneを返し、呼び出し元は従来の
    比率変換(近似、将来情報の影響を受けうる)へフォールバックする。
    """
    window = dp.rebase_indicator_window_as_of(raw_bars_sorted, sig.date, lookback_bars=200)
    if window is None or len(window) < ATR_PERIOD + 1:
        return None
    atr_series = tech.atr(window, period=ATR_PERIOD)
    atr_rebased = atr_series[-1] if atr_series else None
    raw_bar_at_sig = raw_lookup.get(sig.date)
    if raw_bar_at_sig is None:
        return None
    entry_price_raw = float(raw_bar_at_sig["close"])
    stop_price_raw = bo._compute_stop(
        entry_price_raw, atr_rebased,
        stop_mode=variant_params.get("stop_mode", "atr"),
        atr_stop_multiple=variant_params.get("atr_stop_multiple", 1.5),
        fixed_stop_pct=variant_params.get("fixed_stop_pct", 8.0),
    )
    if stop_price_raw is None or stop_price_raw >= entry_price_raw:
        return None
    return stop_price_raw, atr_rebased


def generate_raw_signals(
    signal_bars_by_code: dict[str, list[dict]],
    raw_bars_by_code: dict[str, list[dict]],
    variant_params: dict,
) -> list[RawSignal]:
    """1変種分のシグナルを、調整済み系列で検出し生値domainに変換して返す。
    生値バーが存在しない日(変換不能)のシグナルは静かに除外する(件数は
    呼び出し元がraw_signals/translated_signalsの差分として記録できる)。

    候補の検出(スイング高安・コンソリデーション・トレンド整列等のパターン判定)
    自体は性能上の理由から従来通りグローバルな調整済み系列で行う残存の近似だが
    (P0-06への完全対応ではない、THIRD_AUDIT_PRECHECK_REPORT.md参照)、実際の
    リスク管理・株数決定に使うstop_price・atr_at_entryは
    `_recompute_point_in_time_stop`でシグナル日までの企業行動のみを使い再計算する
    (可能な場合。不可能な場合は従来の比率変換へフォールバックし、その旨を
    `pit_recompute_fallback`としてreasonsへ記録する)。
    """
    out: list[RawSignal] = []
    for code, adj_bars in signal_bars_by_code.items():
        sigs = bo.detect_breakout_signals(adj_bars, **variant_params)
        if not sigs:
            continue
        adj_lookup = {b["date"]: b for b in adj_bars}
        raw_bars_sorted = raw_bars_by_code.get(code, [])
        raw_lookup = {b["date"]: b for b in raw_bars_sorted if not b.get("ohlc_missing")}
        for sig in sigs:
            recomputed = _recompute_point_in_time_stop(
                sig, raw_bars_sorted, raw_lookup, variant_params)
            if recomputed is not None:
                stop_price_raw, atr_raw = recomputed
                raw_bar_at_sig = raw_lookup[sig.date]
                out.append(RawSignal(
                    date=sig.date, code=sig.code, stop_price=stop_price_raw,
                    atr_at_entry=atr_raw, reasons=sig.reasons,
                    adjusted_entry_price_at_signal=sig.entry_price,
                ))
                continue
            translated = translate_signal_to_raw(sig, adj_lookup, raw_lookup)
            if translated is not None:
                translated.reasons = list(translated.reasons) + ["pit_recompute_fallback_ratio_translation"]
                out.append(translated)
    return out
