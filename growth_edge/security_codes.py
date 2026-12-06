"""銘柄コードの内部共通表現と相互変換(Ver.8.8、指示書2章「銘柄コード」)。

**Ver.8.7の誤り(訂正)**: Ver.8.7は「英字を含む5桁コードは実在しない4桁コードに
切り詰めてはならない」と判断し、"130A0"のような英字を含むコードは常に5桁のまま
扱うよう実装した。しかし実際には**"130A"(4桁)は実在する正式な証券コードであり、
"130A0"はJ-Quants/TDnet等が使う5桁の局所コード(末尾に器種区分を1桁追加した表記)
にすぎない**。両者は同じ銘柄を指す(Ver.8.8指示書で訂正)。

**実データで確認した正しい規則(J-Quantsの実際のmasterレスポンスで検証済み、
確認日2026-12-07)**:
  - 5桁コードの末尾1桁は「器種区分」であり、**"0"=普通株式(その発行体の
    メインの上場株式)**を意味する。末尾が"0"の5桁コードは、先頭4桁が
    そのまま4桁形式のコードと同一銘柄を指すため、安全に相互変換できる
    (例: "130A0"⇔"130A"、"14010"⇔"1401")。
  - **末尾が"0"以外の5桁コードは、同じ発行体の別の有価証券(種類株式等)を
    指し、普通株式とは異なる別の銘柄として扱わなければならない。**
    実際に東証プライム市場の全銘柄で検証した結果、以下の6組で確認された
    (いずれも優先株式):
    2593/25935(伊藤園)、5076/50765(インフロニア)、7550/75505(ゼンショー)、
    9201/92015(日本航空)、9202/92025(ANA)、9434/94345・94346(ソフトバンク)。
    これらを末尾0のコードと同一銘柄として統合してはならない
    (指示書「普通株式以外の種類株式等を誤って統合しないこと」)。

本モジュールは「4桁(または英数字4文字)の発行体コード」を内部共通コードとし、
器種区分が"0"(普通株式)である場合のみ、5桁表記との相互変換を提供する。
器種区分が"0"以外の5桁コードは、変換せずそのまま独立したコードとして扱う
(統合しない)。
"""
from __future__ import annotations

import re

# JPXの発行体コード(4文字、数字のみ or 2024年以降の英数字混在)。
_ISSUER_CODE_PATTERN = re.compile(r"(?=[0-9A-Z]*[0-9])[0-9A-Z]{4}")


def is_common_stock_suffix(suffix_digit: str) -> bool:
    """5桁コードの末尾1桁が普通株式(メイン上場株式)を示すか。"0"のみがTrue。"""
    return suffix_digit == "0"


def to_issuer_code(code: str) -> str | None:
    """J-Quants/TDnet形式の5桁コード、またはJPX/Yahoo Finance/TradingView形式の
    4桁コードを受け取り、内部共通コード(4桁の発行体コード)を返す。

    5桁コードの末尾が"0"(普通株式)でない場合は、別の有価証券(種類株式等)を
    指すため**変換しない(Noneを返す)**。呼び出し側はこの場合、元の5桁コードを
    そのまま独立した識別子として扱うこと(普通株式と統合しない)。

    4桁コードはそのまま発行体コードとして返す(JPX公式一覧・Yahoo Finance・
    TradingViewはいずれも4桁形式を使う、DATA_ACQUISITION_REPORT.md参照)。
    """
    if len(code) == 4 and _ISSUER_CODE_PATTERN.fullmatch(code):
        return code
    if len(code) == 5 and _ISSUER_CODE_PATTERN.fullmatch(code[:4]):
        if is_common_stock_suffix(code[4]):
            return code[:4]
        return None  # 種類株式等、別の有価証券(統合しない)
    return None


def to_jquants_form(issuer_code: str) -> str:
    """内部共通コード(4桁の発行体コード、普通株式)をJ-Quants/TDnet形式の5桁
    コード(末尾"0")に変換する。"""
    if len(issuer_code) != 4:
        raise ValueError(f"issuer_code must be 4 characters: {issuer_code!r}")
    return issuer_code + "0"


def to_yahoo_ticker(issuer_code: str) -> str:
    """内部共通コードをYahoo Finance形式("1301.T")に変換する。"""
    return issuer_code + ".T"


def to_tradingview_symbol(issuer_code: str, exchange: str = "TSE") -> str:
    """内部共通コードをTradingView形式("TSE:1301")に変換する。
    TradingViewのシンボル表記は取引所プレフィックスを含む(本モジュールでは
    確定仕様として断定せず、一般的に使われる形式の近似として提供する)。
    """
    return f"{exchange}:{issuer_code}"


def codes_refer_to_same_security(code_a: str, code_b: str) -> bool:
    """2つのコード(異なるデータ源の表記でもよい)が同一銘柄(普通株式)を指すかを
    判定する。いずれかが種類株式等(末尾0以外の5桁)の場合は、たとえ発行体コードが
    一致していても**同一銘柄とは判定しない**(指示書「種類株式等を誤って統合
    しないこと」)。
    """
    issuer_a, issuer_b = to_issuer_code(code_a), to_issuer_code(code_b)
    if issuer_a is None or issuer_b is None:
        return False
    return issuer_a == issuer_b
