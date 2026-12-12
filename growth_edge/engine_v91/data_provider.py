"""① データ管理・時点管理(Ver.9.1エンジン再設計指示1章・2章・3章対応)。

第2回独立監査の指摘(「価格ジャンプだけによる分割推測を正式経路から排除する」
「指標計算に使用する調整株価と、実際の売買に使用する未調整株価を完全に分離する」)
に対応する。J-Quants `/equities/bars/daily` の各レコードには、生値(O/H/L/C/Vo)と
公式の分割調整済み値(AdjO/AdjH/AdjL/AdjC/AdjVo)の両方、および調整係数そのもの
(AdjFactor、その日を基準値段変更日とする分割・併合・増資等の権利調整が無ければ
1.0)が含まれる(確認日2026-12-09、cache/jquants/equities_bars_daily_*.json直接確認)。

- build_signal_bars_by_code(): 調整済み値(AdjO/AdjH/AdjL/AdjC/AdjVo)。シグナル検出
  (breakout.py、移動平均・ATR・52週高値等の連続性が必要な指標計算)専用。
- build_raw_bars_by_code(): 生値(O/H/L/C/Vo)+ AdjFactor + 値幅制限フラグ(UL/LL、
  公式の「当日ストップ高/安で張り付いた」フラグ)。約定シミュレーション・
  ポジション会計(実際の売買価格・実株数・取得原価)専用。

この2系列を明確に分離することで、将来の企業行動によってAdjO等が遡及的に改訂
されても(J-Quants公式仕様、SPLIT_ADJUSTMENT_AUDIT_REPORT.md参照)、約定・損益計算
(raw系列のみを使う)には一切影響しない(第2回独立監査の実行時反例への構造的対応)。

ネットワーク遮断の保証(指示書1章「ネットワークを遮断した再現環境を構築する」):
本モジュールの全関数はjq.CACHE_ONLY_MODEがTrueであることを呼び出し前に必須検査する
(Ver.9.0ラウンドでの環境変数設定ミスによる意図しないネットワーク接続の再発防止、
DECISION_LOG.md D80参照)。
"""
from __future__ import annotations

from collections import defaultdict

import jquants_backtest_build as jb
import jquants_client as jq

# jquants_backtest_build.pyの既存実装(点時点ユニバース判定・時価総額移行)は
# 第1回・第2回独立監査のいずれでも指摘を受けていないため、そのまま再利用する
# (指示書2章「既存モジュールの再利用は認める」)。
MARKET_CAP_MIN_JPY = jb.MARKET_CAP_MIN_JPY
MARKET_CAP_MAX_JPY = jb.MARKET_CAP_MAX_JPY
load_progress_dates = jb.load_progress_dates
build_market_cap_by_code_from_valuation = jb.build_market_cap_by_code_from_valuation
build_growth_membership_by_snapshot = jb.build_growth_membership_by_snapshot
market_cap_jpy_at_open = jb.market_cap_jpy_at_open
is_growth_as_of = jb.is_growth_as_of


class NetworkAccessBlocked(RuntimeError):
    """CACHE_ONLY_MODE=False状態でengine_v91のデータ取得関数が呼ばれたことを示す。
    指示書1章「ネットワークを遮断した再現環境を構築する」の強制(ハードフェイル)。
    """


def require_cache_only() -> None:
    if not jq.CACHE_ONLY_MODE:
        raise NetworkAccessBlocked(
            "engine_v91.data_provider はjq.CACHE_ONLY_MODE=True(ネットワーク遮断)での"
            "実行のみを許可する。呼び出し元で `import jquants_client as jq; "
            "jq.CACHE_ONLY_MODE = True` を明示的に設定すること。"
        )


def _apply_strict_valuation_market_cap(
    bars_by_code: dict[str, list[dict]],
    market_cap_by_code_from_valuation: dict[str, dict[str, float]] | None,
) -> None:
    """指示書5章(Ver.9.1.1)「正式系列ではvaluationの定義を全期間で統一する。
    valuation欠損時に旧MktCapへフォールバックしない。欠損はUNKNOWNとして記録する」
    対応。jb.build_bars_by_code/本モジュールのbuild_raw_bars_by_codeは、いずれも
    内部でbars/dailyのMktCap列への暗黒フォールバックを行う(ETF・ETN・新規上場
    直後等でvaluationがNullの場合)。正式経路ではこの関数で**上書き**し、
    valuation側に値が無い日は必ずNone(UNKNOWN)にする(bars/dailyのMktCapは
    2026-12-28提供終了予定であり、自己株式の扱いが異なる旧定義であるため、
    正式系列には混在させない。DECISION_LOG.md参照)。
    """
    if market_cap_by_code_from_valuation is None:
        for bars in bars_by_code.values():
            for b in bars:
                b["market_cap_million_jpy"] = None
        return
    for code, bars in bars_by_code.items():
        val_by_date = market_cap_by_code_from_valuation.get(code, {})
        for b in bars:
            b["market_cap_million_jpy"] = val_by_date.get(b["date"])  # None=UNKNOWN、フォールバック無し


def build_signal_bars_by_code(
    daily_dates: list[str],
    *, market_cap_by_code_from_valuation: dict[str, dict[str, float]] | None = None,
) -> dict[str, list[dict]]:
    """調整済み値系列(シグナル検出専用)。既存jb.build_bars_by_codeを再利用する
    (Adj*列を使う実装自体は第1回・第2回いずれの独立監査でも指摘を受けていない)。
    市場価値(市場cap)はjb側の内部フォールバックを無視し、
    _apply_strict_valuation_market_capで上書きする(指示書5章)。
    """
    require_cache_only()
    bars_by_code = jb.build_bars_by_code(daily_dates, market_cap_by_code_from_valuation=None)
    _apply_strict_valuation_market_cap(bars_by_code, market_cap_by_code_from_valuation)
    return bars_by_code


def build_signal_bars_by_code_legacy_mktcap_fallback(
    daily_dates: list[str],
    *, market_cap_by_code_from_valuation: dict[str, dict[str, float]] | None = None,
) -> dict[str, list[dict]]:
    """参考比較専用(指示書5章「旧定義による比較は別runに分離する」)。valuation欠損時に
    bars/dailyのMktCap(自己株式の扱いが異なる旧定義)へフォールバックする、Ver.9.1
    までの挙動そのもの。正式結果(BACKTEST_V91_REPORT.md等)には使わない。
    """
    require_cache_only()
    return jb.build_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_by_code_from_valuation)


def build_raw_bars_by_code(
    daily_dates: list[str],
    *, market_cap_by_code_from_valuation: dict[str, dict[str, float]] | None = None,
) -> dict[str, list[dict]]:
    """生値系列(約定シミュレーション・ポジション会計専用)。

    各バーに `adj_factor`(その日の公式分割調整係数、通常1.0)・`ex_rights_type`
    (ExRT、公式仕様で1=株式分割[株式無償割当を含む]・2=株式併合・3=ライツイシュー
    と確認済み、確認日2026-12-12、https://jpx-jquants.com/ja/spec/eq-bars-daily)・
    `reached_upper_limit_flag`/`reached_lower_limit_flag`(J-Quants公式のUL/LL。
    同spec「終値に基づく判定ではなく、当日の約定値段[高値/安値]が当日の制限値幅
    上限/下限に到達していれば1」。終日売買不能だったことは意味しない、第3回
    独立監査P0-01対応でフィールド名を「到達」の意味へ改名)を含める。

    第3回独立監査P0-03対応(Ver.9.1.2)「OHLC欠損でも企業行動を保存・適用する」:
    旧版はO/H/L/Cのいずれかが欠損する行(売買停止・無出来)を丸ごとスキップして
    いたため、売買停止中に発生した企業行動(AdjFactor!=1の行)がbars_by_codeに
    一切出現せず、再開時に当該企業行動が消失していた(第3回独立監査の反例)。
    本版はOHLC欠損行も`ohlc_missing=True`として保持し、O/H/L/Cはそれぞれ
    Noneのまま、adj_factor・ex_rights_type等の企業行動情報は欠損させない
    (engine_v91.engine側はohlc_missing==Trueの日を「価格として使えない日」として
    扱うが、その日のadj_factorは依然適用する、engine.py参照)。
    """
    require_cache_only()
    bars_by_code: dict[str, list[dict]] = defaultdict(list)
    for d in daily_dates:
        data = jq._get("/equities/bars/daily", {"date": d}, use_cache=True)
        for row in data.get("data", []):
            o, h, l, c = row.get("O"), row.get("H"), row.get("L"), row.get("C")
            ohlc_missing = o is None or h is None or l is None or c is None
            # 指示書5章(Ver.9.1.1)「valuation欠損時に旧MktCapへフォールバックしない。
            # 欠損はUNKNOWNとして記録する」対応。bars/dailyのMktCap列は一切参照しない
            # (正式経路。旧定義との比較が必要な場合は呼び出し元でrow.get("MktCap")を
            # 別途使うこと)。
            market_cap = (market_cap_by_code_from_valuation.get(row["Code"], {}).get(row["Date"])
                          if market_cap_by_code_from_valuation is not None else None)
            adj_factor = row.get("AdjFactor")
            ex_rights_type = row.get("ExRT")
            bars_by_code[row["Code"]].append({
                "date": row["Date"], "code": row["Code"],
                "open": float(o) if o is not None else None,
                "high": float(h) if h is not None else None,
                "low": float(l) if l is not None else None,
                "close": float(c) if c is not None else None,
                "ohlc_missing": ohlc_missing,
                "volume": float(row.get("Vo") or 0) if not ohlc_missing else None,
                "adj_factor": float(adj_factor) if adj_factor is not None else 1.0,
                "ex_rights_type": str(ex_rights_type) if ex_rights_type is not None else None,
                "reached_upper_limit_flag": str(row.get("UL")) == "1",
                "reached_lower_limit_flag": str(row.get("LL")) == "1",
                "market_cap_million_jpy": market_cap,
            })
    for code in bars_by_code:
        bars_by_code[code].sort(key=lambda b: b["date"])
    return bars_by_code


def raw_adjusted_ratio(raw_bar: dict | None, adjusted_bar: dict | None) -> float | None:
    """同一日・同一銘柄の生値終値÷調整済み終値。シグナル生成時点(調整済み系列)で
    決まった価格水準(stop_price等)を、約定シミュレーション(生値系列)に換算する
    唯一の変換(signal_engine.translate_signal_to_raw参照)。両系列は同じCumAdj
    (その日以降の累積調整係数)で生値をスケールしたものである(J-Quants公式仕様、
    SPLIT_ADJUSTMENT_AUDIT_REPORT.md)ため、この比はその日の値として安定している
    (過去に遡って変わるのはAdjC側のみであり、ここではシグナル生成時点のスナップショット
    1回分の比を使うため、取得後に将来の調整が入っても本比の計算自体はそのスナップ
    ショット内で閉じている)。
    """
    if raw_bar is None or adjusted_bar is None:
        return None
    adj_close = float(adjusted_bar["close"])
    if adj_close == 0:
        return None
    return float(raw_bar["close"]) / adj_close


def rebase_indicator_window_as_of(
    raw_bars_sorted: list[dict], as_of_date: str, *, lookback_bars: int = 200,
) -> list[dict] | None:
    """第3回独立監査P0-06対応(Ver.9.1.2)「生値＋シグナル時点までの企業行動から
    指標履歴を再構成する」。

    問題: build_signal_bars_by_code()が返す調整済み系列(AdjO/AdjH/AdjL/AdjC)は、
    J-Quants公式仕様上「キャッシュ取得時点(=最新日)までの全企業行動」を累積した
    比率で遡及的に再計算され、かつ丸め済みで公開される。そのため、シグナル発行日
    より**後**に発生した将来の分割がキャッシュへ反映されると、同じシグナル日の
    ATR・ストップが(丸め誤差程度とはいえ)変化しうる(反例
    `future_adjusted_rounding`: raw stop98→98.005928854)。

    初版(Ver.9.1.2設計時)はAdj*/raw比の除算(`cum_to_end[i]/cum_to_end[s]`)で
    将来分を代数的に相殺する方式を採った。これは「iとsの間に実在の企業行動が
    ある」ケースでは正しく機能するが、Adj*自体が既に1回丸め済みの公開値である
    ため、丸めそのものに起因する残存ノイズ(除算では相殺できない)が残ることを
    回帰反例(future_adjusted_rounding)の再現時に確認した。

    本版は、Adj*/raw比を一切使わず、各バー自身が持つ生のadj_factor(その日1回
    だけ記録される、特定の企業行動の比率そのもの。将来の別の企業行動によって
    再計算されない、J-Quants公式仕様上の一次情報)だけを直接積み重ねて
    「as_of_date基準の累積調整係数」をゼロから計算する。これにより、
    as_of_dateより後に何が起きても(将来の分割が追加されても、APIの公開丸め値が
    再計算されても)、as_of_date以前のadj_factor列が変わらない限りこの窓の値は
    一切変化しない(キャッシュのAdj*列への依存を完全に除去)。

    ATR等の指標再計算専用。パターン検出(スイング高安・コンソリデーション)自体は
    性能上の理由から従来通りグローバル調整済み系列で行う残存の近似
    (DECISION_LOG.md参照)。`as_of_date`当日の生値バーが無い、またはOHLC欠損の
    場合はNoneを返す(測定不能、捏造しない)。
    """
    window_raw = [b for b in raw_bars_sorted if not b.get("ohlc_missing") and b["date"] <= as_of_date]
    window_raw = window_raw[-lookback_bars:]
    if not window_raw or window_raw[-1]["date"] != as_of_date:
        return None
    n = len(window_raw)
    cum = [1.0] * n
    running = 1.0
    for k in range(n - 1, -1, -1):
        cum[k] = running
        running *= float(window_raw[k].get("adj_factor", 1.0) or 1.0)
    out: list[dict] = []
    for k, b in enumerate(window_raw):
        f = cum[k]
        out.append({
            "date": b["date"], "code": b["code"],
            "open": float(b["open"]) * f, "high": float(b["high"]) * f,
            "low": float(b["low"]) * f, "close": float(b["close"]) * f,
            "volume": b.get("volume"),
            "market_cap_million_jpy": b.get("market_cap_million_jpy"),
        })
    return out
