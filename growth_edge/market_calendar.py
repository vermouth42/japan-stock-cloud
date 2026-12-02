"""東証の取引時間(実装監査で発見した問題への対応、Ver.8.3)。

決算短信・業績予想の修正等の開示が「取引時間中」か「取引時間後」かの判定に
使う。東証は2024年11月5日から後場の取引終了を15:00から15:30に繰り下げた
(昼休みの廃止と合わせた取引時間拡大)。この変更前のデータに新しい15:30基準を
適用すると、実際には取引時間外(15:00以降)だった開示を「まだ取引時間中」と
誤判定し、反応日を1日早く見積もってしまう(未来情報の混入になりうる)。
"""
from __future__ import annotations

from datetime import date, datetime

EXTENDED_HOURS_EFFECTIVE_DATE = date(2024, 11, 5)
CLOSE_TIME_BEFORE = (15, 0)   # 2024-11-05より前: 後場は15:00引け
CLOSE_TIME_AFTER = (15, 30)   # 2024-11-05以降: 後場は15:30引け


def market_close_time(on_date: date) -> tuple[int, int]:
    return CLOSE_TIME_AFTER if on_date >= EXTENDED_HOURS_EFFECTIVE_DATE else CLOSE_TIME_BEFORE


def is_after_market_close(disclosed_date: str, disclosed_time: str) -> bool:
    """disclosed_date(YYYY-MM-DD)・disclosed_time(HH:MM)が、その日の東証引け後かどうか。
    引け後の開示は翌営業日の寄付きで反応すると仮定する(当日はもう発注できない)。
    """
    d = date.fromisoformat(disclosed_date)
    close_hour, close_minute = market_close_time(d)
    hour, minute = (int(x) for x in disclosed_time.split(":"))
    return (hour, minute) >= (close_hour, close_minute)
