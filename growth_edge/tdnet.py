"""TDnet(適時開示情報閲覧サービス)の無料・無登録スクレイピング(Ver.8.1、指示書4章)。

`https://www.release.tdnet.info/inbs/I_list_NNN_YYYYMMDD.html` は東京証券取引所が
運営する適時開示の一覧ページで、ログイン・APIキーなしで取得できる。各開示に
公開時刻(分単位)が付いているため、決算短信・業績予想の修正の「情報公開時刻」を
実データで取得できる(DATA_AUDIT.md Ver.8.0時点では「未接続」としていた項目)。

**既知の制約(Ver.8.1調査で確認)**: 公開ページの保持期間は実測で約45日
(2026-12-02時点で2026-10-19までは取得できたが2026-10-18は空)。複数年の
決算日程の後ろ向き収集はできない。継続的に毎日蓄積すれば将来的に積み上がる
(data_accumulate.pyと同じ考え方)。

**サプライズ度(実績 vs 市場予想)は取得できない**。開示のタイトル・時刻のみで、
PDF本文中の数値(実績・予想)は構造化データとして解析していない(今回のスコープ外、
NEXT_ACTIONS.md参照)。したがって本モジュールは「決算短信/業績予想の修正が
公開された」という事実と時刻のみを提供し、サプライズ%の判定はしない。
earnings_momentum.pyのEarningsEventにはactual_value/consensus_estimateを渡せない
ため、本モジュールの出力はfundamentals.EarningsEventの代わりに「開示イベント
(DisclosureEvent)」として別に扱い、探索的検証(少数の実イベント)にのみ使う。
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, timedelta

import security_codes

LIST_URL = "https://www.release.tdnet.info/inbs/I_list_{page:03d}_{yyyymmdd}.html"

ROW_PATTERN = re.compile(
    r'kjTime"[^>]*>(\d{2}:\d{2})</td>\s*'
    r'<td[^>]*kjCode"[^>]*>(\d+)\s*</td>\s*'
    r'<td[^>]*kjName"[^>]*>([^<]*?)\s*</td>\s*'
    r'<td[^>]*kjTitle"[^>]*><a[^>]*>([^<]*)</a>',
    re.DOTALL,
)

EARNINGS_KEYWORDS = ("決算短信", "業績予想の修正", "上方修正", "下方修正", "配当予想の修正")

# Ver.8.3追加: タイトルのキーワードだけで判別できる方向性(市場予想比サプライズでは
# なく、あくまで「会社自身がどちらに修正したか」という会社予想比の方向性の代理指標)。
# これでも「決算短信」のような方向性不明なタイトルは"unknown"のままであり、
# 真のサプライズ度(数値)の代わりにはならない(DATA_AUDIT.md参照)。
UPWARD_KEYWORDS = ("上方修正", "増配", "増額")
DOWNWARD_KEYWORDS = ("下方修正", "減配", "減額")


def classify_direction(title: str) -> str:
    """タイトルのキーワードから方向性を推定する("up" | "down" | "unknown")。"""
    if any(k in title for k in DOWNWARD_KEYWORDS):
        return "down"
    if any(k in title for k in UPWARD_KEYWORDS):
        return "up"
    return "unknown"


@dataclass
class DisclosureEvent:
    disclosed_at_date: str
    disclosed_at_time: str
    tdnet_code: str
    code: str | None  # 4文字コードへ変換できた場合
    company_name: str
    title: str
    is_earnings_related: bool
    direction: str = "unknown"  # "up" | "down" | "unknown"(classify_directionの結果)


def _tdnet_code_to_security_code(tdnet_code: str) -> str | None:
    """TDnetの5桁コード(末尾1桁は器種区分)を内部共通コード(4桁の発行体コード)
    へ変換する。security_codes.to_issuer_code()に委譲する。

    **Ver.8.8での訂正**: Ver.8.7は「英字を含む5桁コード("130A0"等)は4桁に
    変換すると実在しないコードになる」という誤った理解で、数字のみの場合に
    限って4桁へ変換していた。実際には**"130A"(4桁)は実在する正式なコードであり、
    末尾の1桁が"0"(普通株式)である限り、数字・英字の区別なく4桁形式へ安全に
    変換できる**(security_codes.pyのdocstring、実データでの検証結果を参照)。
    一方、末尾が"0"以外(優先株式等の種類株式)の場合は別の銘柄のため変換しない
    (指示書「普通株式以外の種類株式等を誤って統合しないこと」)。
    """
    return security_codes.to_issuer_code(tdnet_code)


def fetch_day(yyyymmdd: str, *, max_pages: int = 10, timeout: int = 20) -> list[DisclosureEvent]:
    events: list[DisclosureEvent] = []
    for page in range(1, max_pages + 1):
        url = LIST_URL.format(page=page, yyyymmdd=yyyymmdd)
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                html = response.read().decode("utf-8", errors="ignore")
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
            break

        if "に開示された情報はありません" in html and page == 1:
            break

        rows = ROW_PATTERN.findall(html)
        if not rows:
            break
        for disclosed_time, tdnet_code, name, title in rows:
            events.append(DisclosureEvent(
                disclosed_at_date=f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:8]}",
                disclosed_at_time=disclosed_time,
                tdnet_code=tdnet_code,
                code=_tdnet_code_to_security_code(tdnet_code),
                company_name=name.strip(),
                title=title.strip(),
                is_earnings_related=any(k in title for k in EARNINGS_KEYWORDS),
                direction=classify_direction(title.strip()),
            ))
        if "次へ" not in html and f"pagerLink('I_list_{page + 1:03d}_" not in html:
            break
        time.sleep(0.3)
    return events


def fetch_range(start_date: str, end_date: str, *, sleep_sec: float = 0.5) -> list[DisclosureEvent]:
    """取得できる保持期間を超える日付は自然に空リストになる(呼び出し側で件数を確認)。"""
    all_events: list[DisclosureEvent] = []
    d = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    while d <= end:
        if d.weekday() < 5:
            events = fetch_day(d.strftime("%Y%m%d"))
            all_events.extend(events)
            time.sleep(sleep_sec)
        d += timedelta(days=1)
    return all_events


def filter_earnings_events(events: list[DisclosureEvent], universe_codes: set[str]) -> list[DisclosureEvent]:
    return [e for e in events if e.is_earnings_related and e.code in universe_codes]


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="TDnet開示イベントの取得")
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    events = fetch_range(args.start_date, args.end_date)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump([vars(e) for e in events], f, ensure_ascii=False, indent=2)
    print(f"saved {len(events)} events to {args.out}")
