"""時価総額(現在値のみ)の無料取得。Ver.8.1追加。

DATA_AUDIT.md(Ver.8.0時点)では、Yahoo Financeの公式quote系API(v7/finance/quote,
quoteSummary)が401 Unauthorizedで使えず、時価総額の自動取得ができないと記録した。

Ver.8.1でfinance.yahoo.co.jp(日本語版、米国query1.finance.yahoo.comとは別サイト)の
株価ページに、サーバーサイドレンダリングされたJSON状態として「時価総額」
(JSONキー: totalPrice、単位:百万円)と「発行済株式数」(JSONキー: sharesIssued)が
無料・無登録で埋め込まれていることを確認した。本モジュールはこれを取得する。

**重要な限界**: これは「今日時点」の値のみであり、過去の時点(株式分割・増資・
自己株式取得前)の時価総額は取得できない。過去のバックテストに当時の時価総額を
厳密に使うには、EDINETの有価証券報告書XBRL(無料だがAPI v2利用には無料アカウント
登録が必要)等への接続が別途必要(NEXT_ACTIONS.md参照)。したがって本モジュールで
得た時価総額を使うバックテストは「現在の時価総額で選んだ銘柄群を遡って検証する」
近似であり、真の点時点(point-in-time)検証ではないことを明示して使うこと。
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))

QUOTE_URL = "https://finance.yahoo.co.jp/quote/{ticker}"
CAP_PATTERN = re.compile(
    r'\\"totalPrice\\":\{\\"name\\":\\"時価総額\\",\\"value\\":\\"([\d,]+)\\"[^}]*?'
    r'\\"updateDateMeta\\":\\"([^\\"]+)\\"[^}]*?\\"suffix\\":\\"([^\\"]+)\\"'
)
SHARES_PATTERN = re.compile(r'\\"sharesIssued\\":\{\\"name\\":\\"発行済株式数\\",\\"value\\":\\"([\d,]+)\\"')

SUFFIX_MULTIPLIER = {"百万円": 1_000_000, "億円": 100_000_000, "円": 1}


@dataclass
class MarketCapSnapshot:
    code: str
    market_cap_jpy: float | None
    shares_issued: int | None
    as_of: str | None  # Yahoo!ファイナンスが示す更新時刻(今日時点)
    error: str | None = None


def fetch_one(code: str, timeout: int = 20, max_retries: int = 3, retry_wait_sec: float = 8.0) -> MarketCapSnapshot:
    """finance.yahoo.co.jpは短時間に連続アクセスすると500を返す(レート制限と推測)。
    リトライ+待機で回復することを確認済み(Ver.8.1調査)。
    """
    url = QUOTE_URL.format(ticker=code + ".T")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    last_error = None
    for attempt in range(max_retries):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                html = response.read().decode("utf-8", errors="ignore")
            break
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
            last_error = error
            if attempt < max_retries - 1:
                time.sleep(retry_wait_sec)
    else:
        return MarketCapSnapshot(code, None, None, None, error=str(last_error))

    cap_match = CAP_PATTERN.search(html)
    shares_match = SHARES_PATTERN.search(html)

    market_cap_jpy = None
    as_of = None
    if cap_match:
        value_str, as_of, suffix = cap_match.groups()
        multiplier = SUFFIX_MULTIPLIER.get(suffix)
        if multiplier is not None:
            market_cap_jpy = float(value_str.replace(",", "")) * multiplier

    shares_issued = int(shares_match.group(1).replace(",", "")) if shares_match else None

    if market_cap_jpy is None and shares_issued is None:
        return MarketCapSnapshot(code, None, None, None, error="market cap fields not found in page")
    return MarketCapSnapshot(code, market_cap_jpy, shares_issued, as_of)


def fetch_many(codes: list[str], sleep_sec: float = 0.3) -> dict[str, MarketCapSnapshot]:
    results: dict[str, MarketCapSnapshot] = {}
    total = len(codes)
    for i, code in enumerate(codes, start=1):
        snap = fetch_one(code)
        results[code] = snap
        status = "OK" if snap.market_cap_jpy is not None else f"FAILED({snap.error})"
        print(f"[{i}/{total}] {status} {code}")
        time.sleep(sleep_sec)
    return results


def as_market_cap_by_code(snapshots: dict[str, MarketCapSnapshot]) -> dict[str, float]:
    """universe.build_candidate_universe の market_cap_by_code に渡せる形に変換する。
    取得できなかった銘柄は含めない(欠損として扱う。捏造しない)。
    """
    return {code: s.market_cap_jpy for code, s in snapshots.items() if s.market_cap_jpy is not None}


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description="時価総額(現在値)の無料取得")
    parser.add_argument("--codes-file", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--sleep-sec", type=float, default=1.5)
    parser.add_argument("--merge-with", help="既存のスナップショットJSONを読み込み、"
                                              "成功済みの銘柄は再取得せず引き継ぐ")
    args = parser.parse_args()

    raw = json.loads(Path(args.codes_file).read_text(encoding="utf-8"))
    codes = [r["code"] if isinstance(r, dict) else r for r in raw]

    previous: dict[str, dict] = {}
    if args.merge_with and Path(args.merge_with).exists():
        previous = json.loads(Path(args.merge_with).read_text(encoding="utf-8")).get("snapshots", {})

    already_ok = {c for c, s in previous.items() if s.get("market_cap_jpy") is not None}
    to_fetch = [c for c in codes if c not in already_ok]
    print(f"skip {len(already_ok)} already-ok codes, fetching {len(to_fetch)} remaining")

    snapshots = fetch_many(to_fetch, sleep_sec=args.sleep_sec)
    merged = dict(previous)
    for code, s in snapshots.items():
        merged[code] = {
            "market_cap_jpy": s.market_cap_jpy, "shares_issued": s.shares_issued,
            "as_of": s.as_of, "error": s.error,
        }

    out = {
        "fetched_at_jst": datetime.now(JST).isoformat(timespec="seconds"),
        "source": "finance.yahoo.co.jp (無料・無登録、今日時点のみ、過去の時価総額ではない)",
        "snapshots": merged,
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {args.out}")
