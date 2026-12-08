"""J-Quants実データ(全期間蓄積済み)から、点時点のグロース市場×時価総額50-300億円
ユニバースを構築し、戦略Bをバックテストする(Ver.8.7、指示書4章・5章)。

jquants_bulk_fetch.pyが蓄積したキャッシュ(date単位の全市場日足492日分、月次
masterスナップショット27件)を読み込み、以下を行う:

1. 日付単位の日足レスポンスをコード単位のbars_by_code(backtest.py/breakout.pyが
   期待する既存の辞書形式: date/code/open/high/low/close/volume)に再構成する。
2. 月次masterスナップショットから、各日付時点で「直近(その日以前)のスナップショットで
   グロース市場に属していたか」を判定する関数を作る(先読み防止、月次サンプリングの
   粒度を明示する)。
3. 市場区分と時価総額(50-300億円、寄付き時点の未来情報を使わないuniverse.
   market_cap_jpy_by_code_at_open)の両方を満たす日のみ、その銘柄をシグナル対象として
   有効とみなす(指示書「先読み・生存者バイアスを排除する」)。
4. 戦略B3(52週高値ブレイク、既存の最良ベースライン)のシグナルを生成し、点時点
   有効性でフィルタし、backtest.run_backtestで単一の連続run(正式な検証方法と同じ
   設計)を実行する。

**本スクリプトの結果は、既存の正式バックテスト(report.py、Yahoo Finance由来の
growth_daily.csv)とは別の、J-Quants由来データでの初回の本格検証である。**
データ源が異なるため、report.pyの結果を置き換えるものではなく、別途
BACKTEST_V87_REPORT.mdに両方を並べて報告する。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import breakout as bo
import backtest as bt
import execution_model as em
import jquants_client as jq
import monte_carlo as mc
import risk_manager as rm
import security_codes as sc
import walk_forward as wf
import yaml

ROOT = Path(__file__).resolve().parent
MARKET_CAP_MIN_JPY = 5_000_000_000
MARKET_CAP_MAX_JPY = 30_000_000_000


def load_progress_dates() -> tuple[list[str], list[str]]:
    """jquants_bulk_fetch.pyの進捗ログから、取得済みの日足日付・masterスナップショット
    日付を読む(ネットワークには接続しない、キャッシュから即時取得する前提)。

    Ver.8.8で発見・修正: 進捗ログにはmaster("date"キー)・日足("date"キー、kind無し)
    に加えてfins_summary("code"キー、"date"キーを持たない)・
    fins_summary_by_date("date"キーを持つ)のログ行も混在するようになった。
    日足日付の抽出条件が`kind != "master"`のみだったため、fins_summaryの
    ログ行まで日足として扱おうとしてKeyErrorになっていた。日足(kindキー自体を
    持たない)は、master・fins_summary・fins_summary_by_dateのいずれでもない
    行として判定する。

    Ver.9.0開発続行指示で発見・修正: valuation一括取得(kind="valuation_by_date")を
    追加した際、この関数の除外リストに加えていなかったため、valuationのみ取得済み
    (bars/dailyは未取得)の日付までdaily_datesに混入し、`build_bars_by_code`が
    その日付でCacheOnlyMissを送出する不具合があった(自己発見、2026-12-08)。
    """
    lines = [json.loads(l) for l in (ROOT / "cache" / "jquants_bulk_fetch_progress.jsonl")
             .read_text(encoding="utf-8").splitlines()]
    non_daily_kinds = ("master", "fins_summary", "fins_summary_by_date", "valuation_by_date")
    master_dates = sorted({l["date"] for l in lines if l.get("kind") == "master" and l.get("status") == "ok"})
    daily_dates = sorted({l["date"] for l in lines
                          if l.get("kind") not in non_daily_kinds and l.get("status") == "ok"})
    return master_dates, daily_dates


def build_market_cap_by_code_from_valuation(daily_dates: list[str]) -> dict[str, dict[str, float]]:
    """Ver.9.0追加監査指示書「valuationへのMktCap移行」対応。bars/dailyのMktCap列は
    2026-12-28に提供終了予定であることを公式リリースノート(jpx-jquants.com、
    確認日2026-12-08)で再確認した(DECISION_LOG.md参照)。移行先の
    `/v2/equities/valuation`をdate単位で取得し、code→date→時価総額(百万円)の
    辞書を返す(bars/dailyのMktCapと同じ単位)。

    valuation側のMktCapは自己株式を除いた株式数×終値で計算されており、bars/daily
    (自己株式を含む株式数)とは定義が異なるため厳密には一致しない(公式仕様で
    確認済み)。ETF・ETN・新規上場直後(初回決算前)の銘柄はvaluation側がNullになる
    ことがあるため、呼び出し側(build_bars_by_code)でbars/dailyのMktCapに
    フォールバックする設計とする。

    bars/dailyとvaluationは異なる時点で一括取得したため、無料プランのローリング
    ウィンドウの前進により、bars/dailyの取得範囲の方がvaluationより数日分
    広い(古い)場合がある(自己発見、2026-12-08)。valuation側にキャッシュが無い
    日付はCacheOnlyMiss(CACHE_ONLY_MODE中)を無視してスキップする(その日付の
    全銘柄がbars/dailyのMktCapへフォールバックする、呼び出し側の設計通り)。
    """
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for d in daily_dates:
        try:
            data = jq._get("/equities/valuation", {"date": d}, use_cache=True)
        except jq.CacheOnlyMiss:
            continue
        for row in data.get("data", []):
            code = row.get("Code")
            mktcap = row.get("MktCap")
            row_date = row.get("Date") or d
            if code and mktcap is not None:
                out[code][row_date] = mktcap
    return out


def build_bars_by_code(daily_dates: list[str], *,
                        market_cap_by_code_from_valuation: dict[str, dict[str, float]] | None = None
                        ) -> dict[str, list[dict]]:
    """date単位の日足レスポンス(キャッシュ済み)をcode単位のbars_by_codeに変換する。
    既存のbreakout.py/backtest.pyが期待する辞書キー(date/code/open/high/low/close/volume)
    に合わせる。MktCapも保持する(時価総額スクリーニングに使う)。

    Ver.9.0追加監査指示書「株式分割・併合の公式調整係数への移行」対応。open/high/
    low/close/volumeキーには、生値(O/H/L/C/Vo)ではなく公式の分割調整済み値
    (AdjO/AdjH/AdjL/AdjC/AdjVo、J-QuantsのAdjFactorに基づき連続的に調整済み)を
    使う。これにより、backtest.py側で分割・併合を価格ジャンプから推測する従来の
    ヒューリスティック(em.detect_price_reset_ratio/is_plausible_split_ratio)が
    実質的に不要になる(真の分割では調整済み価格が連続するため、ジャンプ自体が
    発生しない。ヒューリスティックはフォールバックの安全網としてコードに残す)。
    全キャッシュ(2,055,809行)を走査し、生値が存在する行で調整済み値が欠損している
    例は0件であることを確認済み(DECISION_LOG.md参照)。
    """
    bars_by_code: dict[str, list[dict]] = defaultdict(list)
    for d in daily_dates:
        data = jq._get("/equities/bars/daily", {"date": d}, use_cache=True)
        for row in data.get("data", []):
            o, h, l, c = row.get("O"), row.get("H"), row.get("L"), row.get("C")
            if o is None or h is None or l is None or c is None:
                continue  # 売買停止・欠損日(捏造しない、スキップする)
            ao, ah, al, ac = row.get("AdjO"), row.get("AdjH"), row.get("AdjL"), row.get("AdjC")
            avo = row.get("AdjVo")
            if ao is None or ah is None or al is None or ac is None:
                # 生値はあるが調整済み値が無い(未確認の想定外ケース)。捏造せず、
                # 生値をそのまま使う(分割調整なしの保守的フォールバック)よう残すが、
                # 監査ログで追跡できるようにeventとして記録はしない(本関数は
                # audit_log非対応のため)。NEXT_ACTIONS.mdで引き続き監視する。
                ao, ah, al, ac = o, h, l, c
                avo = row.get("Vo")
            # Ver.9.0追加監査指示書「valuationへのMktCap移行」対応。指定時は
            # valuationエンドポイント由来の時価総額を優先し、該当日が無い場合
            # (ETF・ETN・新規上場直後等)はbars/dailyのMktCapにフォールバックする
            # (bars/dailyのMktCapは2026-12-28提供終了予定、DECISION_LOG.md参照)。
            market_cap = row.get("MktCap")
            if market_cap_by_code_from_valuation is not None:
                valuation_cap = market_cap_by_code_from_valuation.get(row["Code"], {}).get(row["Date"])
                if valuation_cap is not None:
                    market_cap = valuation_cap
            bars_by_code[row["Code"]].append({
                "date": row["Date"], "code": row["Code"],
                "open": float(ao), "high": float(ah), "low": float(al), "close": float(ac),
                "volume": float(avo or 0),
                "market_cap_million_jpy": market_cap,
            })
    for code in bars_by_code:
        bars_by_code[code].sort(key=lambda b: b["date"])
    return bars_by_code


def build_growth_membership_by_snapshot(master_dates: list[str]) -> list[tuple[str, set[str]]]:
    """月次masterスナップショットごとの、グロース市場銘柄コード集合を返す
    (スナップショット日付の昇順)。キャッシュ済みデータのみを使う。"""
    out = []
    for d in master_dates:
        info = jq.get_listed_info(as_of_date=d, use_cache=True)
        growth_codes = {i.code for i in info if i.market_code_name == "グロース"}
        out.append((d, growth_codes))
    return out


def market_cap_jpy_at_open(bars: list[dict], trading_date: str, *, max_staleness_days: int = 7) -> float | None:
    """universe.market_cap_jpy_by_code_at_open()と同じロジック(寄付き時点の未来情報
    防止・無期限carry forward禁止)を、本スクリプトのdict形式のbars(jquants_client.
    DailyBarオブジェクトではない)に対して適用する。"""
    as_of = _date.fromisoformat(trading_date)
    candidates = [b for b in bars if b["date"] < trading_date and b.get("market_cap_million_jpy") is not None]
    if not candidates:
        return None
    latest = max(candidates, key=lambda b: b["date"])
    staleness = (as_of - _date.fromisoformat(latest["date"])).days
    if staleness > max_staleness_days:
        return None
    return latest["market_cap_million_jpy"] * 1_000_000


def is_growth_as_of(date_str: str, membership: list[tuple[str, set[str]]], code: str) -> bool:
    """date_str時点で直近(それ以前)のmasterスナップショットにおいて、codeがグロース
    市場に属していたか。date_str以降のスナップショットは一切参照しない(先読み防止)。
    月次サンプリングのため、月内の市場変更(稀)は反映されない近似であることを明示する。
    """
    applicable = [codes for d, codes in membership if d <= date_str]
    if not applicable:
        return False
    return code in applicable[-1]


def main(limit_codes: int | None = None) -> dict:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    master_dates, daily_dates = load_progress_dates()
    print(f"master snapshots: {len(master_dates)}, daily dates: {len(daily_dates)}")

    # Ver.9.0追加監査指示書「valuationへのMktCap移行」対応(DECISION_LOG.md参照)。
    market_cap_from_valuation = build_market_cap_by_code_from_valuation(daily_dates)
    bars_by_code = build_bars_by_code(
        daily_dates, market_cap_by_code_from_valuation=market_cap_from_valuation)
    # 普通株式以外(優先株式等、security_codes.is_common_stock_suffixがFalseになる
    # もの)を候補から除外する(指示書「種類株式等を誤って統合しないこと」)。
    # Ver.8.8で確認済み: 本データセットでは優先株式は全て東証プライムの大型株
    # であり、グロース市場+時価総額50-300億円の条件では元々0件だった(影響なし)。
    # それでも将来のデータでは混入する可能性があるため、明示的に除外しておく。
    bars_by_code = {code: bars for code, bars in bars_by_code.items()
                    if sc.is_common_stock_suffix(code[4])}
    print(f"codes with bars (common stock only): {len(bars_by_code)}")

    membership = build_growth_membership_by_snapshot(master_dates)

    candidate_codes = sorted(bars_by_code.keys())
    if limit_codes:
        candidate_codes = candidate_codes[:limit_codes]
    candidate_bars = {c: bars_by_code[c] for c in candidate_codes}

    signals = []
    for code, bars in candidate_bars.items():
        signals.extend(bo.detect_breakout_signals(bars, breakout_lookback=252))
    print(f"raw B3 signals (all codes, before eligibility filter): {len(signals)}")

    eligible_signals = []
    for sig in signals:
        if not is_growth_as_of(sig.date, membership, sig.code):
            continue
        cap = market_cap_jpy_at_open(candidate_bars[sig.code], sig.date)
        if cap is None or not (MARKET_CAP_MIN_JPY <= cap <= MARKET_CAP_MAX_JPY):
            continue
        eligible_signals.append(sig)
    print(f"eligible signals (growth + 50-300oku at signal date): {len(eligible_signals)}")

    risk_cfg = rm.RiskConfig.from_config(cfg)
    exec_cfg = em.ExecutionConfig()
    result = bt.run_backtest(eligible_signals, candidate_bars, risk_cfg=risk_cfg, exec_cfg=exec_cfg)
    metrics = bt.compute_metrics(result.trades, result.equity_curve,
                                  initial_capital_jpy=risk_cfg.initial_capital_jpy)
    print("metrics:", json.dumps(metrics, ensure_ascii=False, indent=2, default=str))

    # ウォークフォワード(探索的診断、3か月窓でリセット)で、連続runの結果が
    # 特定の期間に依存していないかを確認する(指示書8章)。
    wf_windows = wf.run_walk_forward(eligible_signals, candidate_bars, risk_cfg=risk_cfg,
                                      exec_cfg=exec_cfg, window_months=3)
    wf_pooled = wf.pool_metrics(wf_windows, initial_capital_jpy=risk_cfg.initial_capital_jpy)
    print("walk-forward pooled:", json.dumps(wf_pooled, ensure_ascii=False, indent=2, default=str))

    # モンテカルロ(複利モデル、R倍率ベース)。取引数51件は300件の目標に遠く及ばない
    # ため、trade_count_warning=Trueとなり確定的な推定値として報告しない(指示書
    # 「標本不足を隠さない」)。
    r_multiples = [t.r_multiple for t in result.trades if t.r_multiple is not None]
    mc_result = mc.run_monte_carlo_compounding(
        r_multiples, initial_capital_jpy=cfg["capital"]["initial_jpy"],
        target_capital_jpy=cfg["capital"]["target_jpy"],
        risk_per_trade_pct=cfg["capital"]["risk_per_trade_pct"],
    )
    print("monte carlo (compounding):", vars(mc_result))

    out = {
        "data_source": "J-Quants (jquants_bulk_fetch.py cache)",
        "master_snapshots_used": len(master_dates),
        "daily_dates_used": len(daily_dates),
        "codes_with_bars": len(bars_by_code),
        "candidate_codes_used": len(candidate_codes),
        "walk_forward_pooled": wf_pooled,
        "walk_forward_windows": len(wf_windows),
        "monte_carlo_compounding": vars(mc_result),
        "raw_signals": len(signals),
        "eligible_signals": len(eligible_signals),
        "metrics": metrics,
    }
    (ROOT / "jquants_backtest_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


if __name__ == "__main__":
    import sys
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    main(limit_codes=limit)
