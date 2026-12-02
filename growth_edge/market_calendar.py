"""東証の取引時間(実装監査で発見した問題への対応、Ver.8.3/8.4)。

決算短信・業績予想の修正等の開示が「取引時間中」か「取引時間後」かの判定に
使う。東証は2024年11月5日から後場の取引終了を15:00から15:30に繰り下げた。
この変更前のデータに新しい15:30基準を適用すると、実際には取引時間外(15:00以降)
だった開示を「まだ取引時間中」と誤判定し、反応日を1日早く見積もってしまう
(未来情報の混入になりうる)。

**Ver.8.4訂正**: Ver.8.3の本モジュールの説明文に「昼休みの廃止と合わせた取引時間
拡大」という誤った記述があった。前場・後場の間の昼休み(11:30-12:30)は2024年
11月5日以降も存在しており、廃止されていない。変更されたのは後場の引け時刻
(15:00→15:30)のみである。本モジュールの判定ロジック自体(発表が「引け後」か
どうかの二値判定)は昼休みの存在に影響されない(昼休み中の発表も「引け前」扱いで
正しい)ため、ロジックの修正は不要だったが、説明文の誤りを訂正した。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

EXTENDED_HOURS_EFFECTIVE_DATE = date(2024, 11, 5)
CLOSE_TIME_BEFORE = (15, 0)   # 2024-11-05より前: 後場は15:00引け
CLOSE_TIME_AFTER = (15, 30)   # 2024-11-05以降: 後場は15:30引け
MORNING_OPEN = (9, 0)
LUNCH_BREAK_START = (11, 30)  # 前場引け(昼休み開始)。2024-11-05以降も変更なし。
LUNCH_BREAK_END = (12, 30)    # 後場寄付き(昼休み終了)。変更なし。

_holidays_cache = None


def _jp_holidays(years: list[int]):
    global _holidays_cache
    import holidays as holidays_lib
    if _holidays_cache is None:
        _holidays_cache = holidays_lib.country_holidays("JP", years=years)
    return _holidays_cache


def is_market_holiday(d: date) -> bool:
    """土日・日本の祝日・年末年始休場(12/31, 1/2, 1/3)を休場日として判定する。
    Ver.7.5(main.yml)と同じholidaysライブラリ・同じ年末年始ルールを使う。
    """
    jp_holidays = _jp_holidays([d.year - 1, d.year, d.year + 1])
    if d.weekday() >= 5 or d in jp_holidays:
        return True
    if d.month == 12 and d.day == 31:
        return True
    if d.month == 1 and d.day in (2, 3):
        return True
    return False


def market_close_time(on_date: date) -> tuple[int, int]:
    return CLOSE_TIME_AFTER if on_date >= EXTENDED_HOURS_EFFECTIVE_DATE else CLOSE_TIME_BEFORE


def is_after_market_close(disclosed_date: str, disclosed_time: str) -> bool:
    """disclosed_date(YYYY-MM-DD)・disclosed_time(HH:MM)が、その日の東証引け後かどうか。
    引け後の開示は翌営業日の寄付きで反応すると仮定する(当日はもう発注できない)。
    休場日は「引け後」として扱う(その日は取引が無いため、翌営業日に反応するという
    結論は同じになる。休場日の判定自体はis_market_holidayで別途行う)。
    """
    d = date.fromisoformat(disclosed_date)
    if is_market_holiday(d):
        return True
    close_hour, close_minute = market_close_time(d)
    hour, minute = (int(x) for x in disclosed_time.split(":"))
    return (hour, minute) >= (close_hour, close_minute)


def session_at(on_date: date, time_str: str) -> str:
    """指示書「休場日・昼休み・取引時間外の材料発表も正しく扱う」への対応。
    発表時刻がどの区分に当たるかを返す:
    "holiday" | "pre_market" | "morning_session" | "lunch_break" |
    "afternoon_session" | "after_hours"
    """
    if is_market_holiday(on_date):
        return "holiday"
    hour, minute = (int(x) for x in time_str.split(":"))
    t = (hour, minute)
    close = market_close_time(on_date)
    if t < MORNING_OPEN:
        return "pre_market"
    if t < LUNCH_BREAK_START:
        return "morning_session"
    if t < LUNCH_BREAK_END:
        return "lunch_break"
    if t < close:
        return "afternoon_session"
    return "after_hours"


def next_trading_day(d: date) -> date:
    nxt = d + timedelta(days=1)
    while is_market_holiday(nxt):
        nxt += timedelta(days=1)
    return nxt
