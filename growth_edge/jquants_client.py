"""J-Quants API 接続テンプレート(Ver.8.3、指示書2章)。

**本人のアカウント登録(無料プランでも登録自体は必要)が必要。本セッションでは
登録していない。** 無料プランの制約(DATA_SOURCE_MATRIX.md、調査で確認済み):
  - レート制限: 約5リクエスト/分
  - 直近12週間の実行履(最新データ)が遅延(エンバーゴ)される
  - 履歴は2年分(有料プランでLight=5年、Standard=10年、Premium=全期間)

**本バックテストにとっては重要な点**: 12週遅延は「過去の確定済みデータ」の取得には
影響しない(遅延するのは直近分のみ)。つまり無料プランでも、2年より前を除く期間の
「その時点の市場区分」「上場廃止情報」は`/listed_info`から取得できる可能性が高い
(date引数で過去の一覧を取得できる設計)。これはuniverse.pyの動的・点時点ユニバース
構築に直接使える(DATA_SOURCE_MATRIX.md参照)。市場予想(アナリストコンセンサス)は
J-Quantsのどのプランにも含まれない(確認済み)。

APIキー(リフレッシュトークン/IDトークン)は環境変数から読む(ハードコード禁止)。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

import env_config

env_config.load_local_env()  # growth_edge/.env (gitignore済み)があれば読み込む

BASE_URL = "https://api.jquants.com/v1"


class JQuantsAuthMissing(RuntimeError):
    pass


def _id_token() -> str:
    token = os.environ.get("JQUANTS_ID_TOKEN")
    if not token:
        raise JQuantsAuthMissing(
            "JQUANTS_ID_TOKEN が設定されていません。無料プランでもアカウント登録(本人操作)が"
            "必要です。https://jpx-jquants.com/ を参照してください。"
        )
    return token


@dataclass
class ListedInfo:
    code: str
    company_name: str
    market_code: str | None       # 市場区分コード
    market_code_name: str | None  # 例: プライム/スタンダード/グロース
    is_delisted: bool             # 市場区分コードが廃止を示す場合True


def get_listed_info(*, as_of_date: str | None = None, code: str | None = None,
                     timeout: int = 20) -> list[ListedInfo]:
    """指定日時点(as_of_date、YYYY-MM-DD)の上場銘柄一覧(市場区分含む)を取得する。
    as_of_dateを過去日にすれば、その時点の市場区分(点時点データ)が取得できる想定
    (無料プランでも2年以内かつエンバーゴ対象外の過去日であれば取得可能と推定、
    実機では未検証)。
    """
    token = _id_token()
    params = []
    if as_of_date:
        params.append(f"date={as_of_date}")
    if code:
        params.append(f"code={code}")
    url = BASE_URL + "/listed/info" + ("?" + "&".join(params) if params else "")
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
        raise RuntimeError(f"J-Quants listed_info request failed: {error}") from error

    out = []
    for item in data.get("info", []):
        market_code = item.get("MarketCode")
        out.append(ListedInfo(
            code=item.get("Code"), company_name=item.get("CompanyName"),
            market_code=market_code, market_code_name=item.get("MarketCodeName"),
            is_delisted=(market_code == "9"),  # J-Quants: 廃止銘柄は市場区分コード"9"
        ))
    return out


def get_financial_statements(code: str, *, timeout: int = 20) -> dict:
    """fins/statementsから実績・会社予想(修正含む)を取得する。市場コンセンサスは
    含まれない(常に会社予想ベース)。
    """
    token = _id_token()
    url = BASE_URL + f"/fins/statements?code={code}"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
        raise RuntimeError(f"J-Quants fins/statements request failed: {error}") from error


if __name__ == "__main__":
    try:
        info = get_listed_info(as_of_date="2024-06-28")
        print(f"{len(info)} listed companies")
    except JQuantsAuthMissing as error:
        print(f"SKIPPED (no credentials): {error}")
