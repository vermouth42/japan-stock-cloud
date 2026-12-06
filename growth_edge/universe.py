"""東証グロース市場・小型銘柄の監視対象(ユニバース)の選定と版管理。

時価総額(50億円〜300億円)の自動判定に必要な「時価総額」そのものの無料・無契約
データ源は、本セッションの監査(DATA_AUDIT.md参照)で見つかっていない。
一方、JPX公式サイトが無料・無登録で公開している「東証上場銘柄一覧」
(https://www.jpx.co.jp/markets/statistics-equities/misc/01.html)には、
コードごとの市場区分(プライム/スタンダード/グロース)が含まれており、これは
真に自動化できる。

そのため本モジュールは以下の2段構成で運用する。
  1. 市場区分フィルタ(本物・自動): JPX公式一覧から「グロース(内国株式)」のみ抽出。
  2. 時価総額フィルタ(未接続): market_cap_jpyが外部から供人された場合のみ適用する。
     提供されない場合は is_market_cap_filter_applied=False を明示し、代わりに
     実データ(出来高×終値の売買代金)による流動性スコアで上位銘柄を選ぶ。
     これは時価総額の代替ではなく、無根拠な銘柄選定を避けるための暫定措置。

選定結果は versioned snapshot として growth_edge/universes/ に保存し、同一版の
内容変更を拒否する(過去の版を後から書き換えない)。
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

JPX_LIST_URL = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xlsx"
GROWTH_DOMESTIC_LABEL = "グロース（内国株式）"
# Ver.8.7: 旧来の4桁数字コード(JPX公式一覧、例:"1301")に加え、2024年以降のTSE
# 英数字コード改革後の5桁コード(J-Quants、例:"130A0"=英字を含む4桁issue code+
# 末尾の単位区分"0"、または"14010"のような5桁数字)も許容する。数字を1文字以上
# 含む4〜5文字の英数字(大文字)として定義する(数字を含まない純英字列は誤りとして拒否)。
CODE_PATTERN = re.compile(r"(?=[0-9A-Z]*[0-9])[0-9A-Z]{4,5}")
UNIVERSES_DIR = Path(__file__).resolve().parent / "universes"

SCHEMA_VERSION = 1


def load_jpx_growth_list(xlsx_path: str | Path) -> list[dict]:
    """JPX公式の上場銘柄一覧(xlsx)から東証グロース(内国株式)のみ抽出する。"""
    import openpyxl

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    next(rows)  # header
    entries = []
    for r in rows:
        if len(r) < 10:
            continue
        snapshot_date, code, name, segment = r[0], r[1], r[2], r[3]
        if segment != GROWTH_DOMESTIC_LABEL:
            continue
        entries.append({
            "code": str(code),
            "name": name,
            "market_segment": segment,
            "jpx_snapshot_date": str(snapshot_date)[:8],
        })
    return entries


def download_jpx_list(dest: str | Path, url: str = JPX_LIST_URL, timeout: int = 30) -> Path:
    dest = Path(dest)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        dest.write_bytes(response.read())
    return dest


def liquidity_scores(price_rows: list[dict], lookback_sessions: int = 20) -> dict[str, float]:
    """銘柄ごとに直近lookback_sessions営業日の平均売買代金(出来高×終値)を計算する。"""
    by_code: dict[str, list[dict]] = defaultdict(list)
    for row in price_rows:
        by_code[row["code"]].append(row)
    scores: dict[str, float] = {}
    for code, rows in by_code.items():
        rows_sorted = sorted(rows, key=lambda r: r["date"])
        tail = rows_sorted[-lookback_sessions:]
        if len(tail) < max(5, lookback_sessions // 2):
            continue  # データ不足銘柄は流動性評価から除外(欠損として扱う)
        turnover = [float(r["close"]) * float(r["volume"]) for r in tail]
        scores[code] = sum(turnover) / len(turnover)
    return scores


def build_candidate_universe(
    growth_list: list[dict],
    price_rows: list[dict],
    *,
    version: str,
    selection_asof: str,
    effective_from: str,
    max_symbols: int = 100,
    focus_symbols: int = 20,
    candidate_symbols: int = 5,
    market_cap_by_code: dict[str, float] | None = None,
    market_cap_min_jpy: float | None = None,
    market_cap_max_jpy: float | None = None,
) -> dict:
    """東証グロース銘柄から監視対象を選ぶ。市場区分フィルタは常に適用(実データ)。
    時価総額フィルタはmarket_cap_by_codeが与えられた場合のみ適用する(それ以外は未適用と明示)。
    """
    cap_filter_applied = market_cap_by_code is not None
    pool = growth_list
    excluded_by_cap = []
    if cap_filter_applied:
        filtered = []
        for entry in pool:
            cap = market_cap_by_code.get(entry["code"])
            if cap is None:
                excluded_by_cap.append(entry["code"])
                continue
            if market_cap_min_jpy is not None and cap < market_cap_min_jpy:
                continue
            if market_cap_max_jpy is not None and cap > market_cap_max_jpy:
                continue
            filtered.append(entry)
        pool = filtered

    scores = liquidity_scores(price_rows)
    ranked = sorted(
        (e for e in pool if e["code"] in scores),
        key=lambda e: scores[e["code"]],
        reverse=True,
    )

    codes_100 = [e["code"] for e in ranked[:max_symbols]]
    focus_20 = codes_100[:focus_symbols]
    candidates_5 = codes_100[:candidate_symbols]

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "version": version,
        "selection_asof": selection_asof,
        "effective_from": effective_from,
        "market": "東証グロース市場",
        "selection_method": (
            "市場区分(JPX公式一覧、実データ)でグロース内国株式に限定し、"
            + ("時価総額(50-300億円、提供データ)で絞込んだ後、" if cap_filter_applied
               else "時価総額フィルタは未適用(データ源未接続、DATA_AUDIT.md参照)。代わりに")
            + "直近20営業日平均売買代金(出来高×終値、実データ)で上位から選定した。"
        ),
        "is_market_cap_filter_applied": cap_filter_applied,
        "excluded_for_missing_market_cap": sorted(excluded_by_cap) if cap_filter_applied else [],
        "codes": codes_100,
        "focus_watch_codes": focus_20,
        "top_candidate_codes": candidates_5,
    }
    return manifest


def validate_universe(manifest: dict, expected: str | None = None) -> dict:
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unsupported universe schema")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", manifest.get("version", "")):
        raise ValueError("Invalid version")
    effective = date.fromisoformat(manifest["effective_from"])
    selected = date.fromisoformat(manifest["selection_asof"])
    if selected > effective:
        raise ValueError("Selection follows effective session")
    if expected is not None and effective > date.fromisoformat(expected):
        raise ValueError("Future universe")
    codes = manifest.get("codes")
    if not isinstance(codes, list) or len(codes) == 0:
        raise ValueError("Empty universe")
    if len(codes) > 100:
        raise ValueError("Expected at most 100 symbols")
    if any(not isinstance(c, str) or CODE_PATTERN.fullmatch(c) is None for c in codes):
        raise ValueError("Invalid security code")
    if len(set(codes)) != len(codes):
        raise ValueError("Duplicate symbols")
    return manifest


def universe_hash(manifest: dict) -> str:
    canonical = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def save_snapshot(manifest: dict, directory: str | Path = UNIVERSES_DIR) -> Path:
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{manifest['effective_from']}_{manifest['version']}.json"
    content = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    for prior in root.glob(f"*_{manifest['version']}.json"):
        if prior.read_text(encoding="utf-8") != content:
            raise ValueError("Refuse changing historical universe version")
    path.write_text(content, encoding="utf-8")
    return path


def load_latest_snapshot(directory: str | Path = UNIVERSES_DIR) -> dict | None:
    root = Path(directory)
    if not root.exists():
        return None
    files = sorted(root.glob("*.json"))
    if not files:
        return None
    return json.loads(files[-1].read_text(encoding="utf-8"))


def market_cap_jpy_by_code_from_daily_bars(
    daily_bars_by_code: dict[str, list],  # {"code": [jquants_client.DailyBar, ...]}
    as_of_date: str,
    *,
    max_staleness_days: int = 7,
    strictly_before: bool = False,
) -> dict[str, float]:
    """J-Quants /v2/equities/bars/daily のMktCap列(単位:百万円、Ver.8.6で実通信を
    確認済み)から、as_of_date時点の時価総額(円)を銘柄ごとに求める。

    指示書「過去時点の発行済株式数と当時の株価に基づき、今日時点の値を遡及適用
    しない」への対応として、**as_of_date以前(strictly_before=Trueならas_of_date
    より前)で最も新しいバーのみ**を使う(as_of_dateより後のバーは一切参照しない
    =先読み防止)。ちょうどその日のバーが無い場合(休場日等)は、直前の既知の値を
    使う(Ver.8.5のmark-to-market欠損日carry forwardと同じ考え方)が、
    **max_staleness_daysを超えて古い値は採用しない**(指示書「欠損時価総額の
    無期限carry forwardは禁止する」への対応。長期間売買停止・データ欠落している
    銘柄を、古い時価総額のまま無期限に対象範囲内と判定してしまう事故を防ぐ)。

    strictly_before=Trueは、ある取引日の**寄付き時点**の判断に使う場合に指定する
    (指示書「寄付き時点の判断に当日終値ベースの時価総額を使用しない」への対応。
    当日の終値はまだ確定していないため、寄付き時点ではas_of_date自身のバーを
    使ってはならない)。寄付き時点の用途には market_cap_jpy_by_code_at_open()
    を使う方が安全(下記、呼び出し忘れを防ぐため常にstrictly_before=Trueを強制する)。
    """
    from datetime import date as _date

    as_of = _date.fromisoformat(as_of_date)
    out: dict[str, float] = {}
    for code, bars in daily_bars_by_code.items():
        if strictly_before:
            candidates = [b for b in bars if b.date < as_of_date and b.market_cap_million_jpy is not None]
        else:
            candidates = [b for b in bars if b.date <= as_of_date and b.market_cap_million_jpy is not None]
        if not candidates:
            continue
        latest = max(candidates, key=lambda b: b.date)
        staleness = (as_of - _date.fromisoformat(latest.date)).days
        if staleness > max_staleness_days:
            continue  # 古すぎる値は「欠損」として扱う(無期限carry forward禁止)
        out[code] = latest.market_cap_million_jpy * 1_000_000
    return out


def market_cap_jpy_by_code_at_open(
    daily_bars_by_code: dict[str, list],
    trading_date: str,
    *,
    max_staleness_days: int = 7,
) -> dict[str, float]:
    """trading_dateの**寄付き時点**で使って良い時価総額(円)を銘柄ごとに求める。

    trading_date自身のバー(その日の終値ベースのMktCap)は、寄付き時点では未確定
    であるため絶対に使わない(strictly_before=Trueを強制)。指示書「寄付き時点の
    判断に当日終値ベースの時価総額を使用しない」への直接対応。
    """
    return market_cap_jpy_by_code_from_daily_bars(
        daily_bars_by_code, trading_date,
        max_staleness_days=max_staleness_days, strictly_before=True,
    )


def build_point_in_time_universe(
    listed_info_by_date: dict[str, list],  # {"YYYY-MM-DD": [jquants_client.ListedInfo, ...]}
    *,
    market_segment_name: str = "グロース",
) -> dict[str, list[str]]:
    """過去時点の市場区分・上場廃止を考慮した動的ユニバース(指示書2章「過去時点の
    時価総額、発行済株式数、市場区分、上場廃止銘柄を考慮した動的ユニバースを設計する」)。

    jquants_client.get_listed_info(as_of_date=...)をデータ源とする前提の変換関数。
    APIキーが無い現時点では呼び出し元でlisted_info_by_dateを用意できないため、
    本関数自体はキー取得後に実データを流し込めば動く設計だけを用意する(ダミーデータは
    使わない、テストでは手動で組み立てたListedInfoのみを使う)。

    各日付について、市場区分がmarket_segment_nameに一致し、かつ上場廃止
    (is_delisted)でない銘柄コードの一覧を返す。これにより「2024年時点ではグロース
    市場に在籍していたが、2026年には上場廃止・市場変更していた銘柄」を正しく
    2024年時点のユニバースに含める(生存者バイアスの解消)ことができる。
    """
    out: dict[str, list[str]] = {}
    for as_of_date, listed_info in listed_info_by_date.items():
        out[as_of_date] = sorted({
            info.code for info in listed_info
            if not info.is_delisted and info.market_code_name == market_segment_name
        })
    return out


def diff_master_snapshots(
    earlier_codes: set[str],
    later_codes: set[str],
    *,
    earlier_fetch_ok: bool = True,
    later_fetch_ok: bool = True,
) -> dict:
    """2つの時点のmasterスナップショット(ある市場区分の銘柄コード集合)を比較し、
    新規上場・上場廃止(または市場変更によるセグメント離脱)の候補を求める
    (指示書「当時の市場区分、上場廃止、新規上場、市場変更を反映する」)。

    **指示書「マスタからの消失を単純に上場廃止と断定せず、取得欠損と区別する」**
    への対応として、earlier_fetch_ok/later_fetch_okのいずれかがFalse
    (そのスナップショット自体の取得が失敗・不完全だった)場合は、消失/新規出現を
    一切断定せず、`status="fetch_incomplete"`として候補リストを空のまま返す。
    取得が両方成功していた場合のみ、消失=上場廃止・市場変更の**候補**
    (確定ではない、EDINET等の開示で裏付けが望ましい)、新規出現=新規上場・
    市場変更の**候補**として報告する。
    """
    if not earlier_fetch_ok or not later_fetch_ok:
        return {
            "status": "fetch_incomplete",
            "delisted_or_moved_out_candidates": [],
            "newly_listed_or_moved_in_candidates": [],
            "note": "いずれかのスナップショット取得が不完全なため、差分を判定しない"
                    "(取得欠損を上場廃止と誤判定しないため)。",
        }
    return {
        "status": "ok",
        "delisted_or_moved_out_candidates": sorted(earlier_codes - later_codes),
        "newly_listed_or_moved_in_candidates": sorted(later_codes - earlier_codes),
        "unchanged_count": len(earlier_codes & later_codes),
    }
