"""J-Quants API 接続テンプレート(Ver.8.3でv1想定で作成、Ver.8.5でv2に移行)。

**重要な訂正(Ver.8.5)**: Ver.8.3〜8.4は「メール+パスワード→refreshToken→idToken」
というv1方式を実装していたが、J-Quants公式サイト(`https://jpx-jquants.com/en/spec/`
配下、確認日2026-12-04)を直接取得して確認した結果、**現在の公式ドキュメントは
v2 API(`https://api.jquants.com/v2/...`)のみを説明しており、認証方式も
`x-api-key`ヘッダーを使う単純な方式に変わっていた**(`/en/spec/migration-v1-v2`
という移行ガイドページが存在することからも、v1→v2移行が公式に案内されていることを
確認した)。本バージョンはv2のエンドポイント・認証方式に全面移行した。

**未解決**: v1方式(email/password→token)の「J-Quants」と、x-api-key方式の
エンドポイント群が同一アカウント・同一登録で使えるのか、別契約(「J-Quants Pro」等)
が必要なのかは、ドキュメントの断片的な記述だけでは確定できなかった。本人が実際に
APIキーを発行できるか(ダッシュボード`/en/dashboard`にログインして確認)で判断する
必要がある(API_CONNECTION_REPORT.md参照)。

無料プランの制約(DATA_SOURCE_MATRIX.md・本ファイルのコメント、確認日2026-12-04):
  - 履歴は約2年分、直近12週間はエンバーゴ(遅延)される
  - レート制限の詳細は`/en/spec/rate-limits`に記載があるが本セッションでは数値を
    確定できていない。実際のAPI応答(HTTPステータス429等)で経験的に確認する。

v2で確認したエンドポイント(確認日2026-12-04、`jpx-jquants.com/en/spec/`配下):
  - `/v2/equities/master`            銘柄マスタ(市場区分等)
  - `/v2/equities/bars/daily`        日足OHLCV
  - `/v2/equities/valuation`         バリュエーション(時価総額を含むと推定、未検証)
  - `/v2/fins/summary`               決算短信サマリー(売上・利益・EPS・会社予想)
  - `/v2/fins/earnings-date`         決算発表予定日
  - `/v2/markets/margin-interest`    信用取引残高
  - `/v2/markets/short-sale-report`  空売り報告

各エンドポイントが無料プランで実際に使えるか(HTTPステータス200か402/403か)は
本人のAPIキー発行後に実機で確認する(API_CONNECTION_REPORT.md)。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

import env_config

env_config.load_local_env()  # growth_edge/.env (gitignore済み)があれば読み込む

BASE_URL = "https://api.jquants.com/v2"


class JQuantsAuthMissing(RuntimeError):
    pass


def _api_key() -> str:
    key = os.environ.get("JQUANTS_API_KEY")
    if not key:
        raise JQuantsAuthMissing(
            "JQUANTS_API_KEY が設定されていません。https://jpx-jquants.com/en/dashboard "
            "でAPIキーを発行し、growth_edge/setup_credentials.ps1 で設定してください。"
        )
    return key


def _get(path: str, params: dict | None = None, *, timeout: int = 20) -> dict:
    key = _api_key()
    query = ""
    if params:
        query = "?" + "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
    url = BASE_URL + path + query
    request = urllib.request.Request(url, headers={"x-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        # ステータスコードを呼び出し側で判定できるよう保持する(API_CONNECTION_REPORT.md用)。
        raise RuntimeError(f"J-Quants request failed: HTTP {error.code} for {path}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise RuntimeError(f"J-Quants request failed: {error} for {path}") from error


@dataclass
class ListedInfo:
    code: str
    company_name: str
    market_code: str | None       # 市場区分コード
    market_code_name: str | None  # 例: プライム/スタンダード/グロース
    is_delisted: bool             # 市場区分コードが廃止を示す場合True


def get_listed_info(*, as_of_date: str | None = None, code: str | None = None) -> list[ListedInfo]:
    """銘柄マスタ(/v2/equities/master)。as_of_dateでの点時点取得が可能かは未検証。"""
    data = _get("/equities/master", {"date": as_of_date, "code": code})
    out = []
    for item in data.get("data", data.get("info", [])):
        market_code = item.get("MarketCode")
        out.append(ListedInfo(
            code=item.get("Code"), company_name=item.get("CompanyName"),
            market_code=market_code, market_code_name=item.get("MarketCodeName"),
            is_delisted=(market_code == "9"),
        ))
    return out


def get_financial_statements(code: str) -> dict:
    """決算短信サマリー(/v2/fins/summary)。実績・会社予想(修正含む)。
    市場コンセンサスは含まれない(常に会社予想ベース)。
    """
    return _get("/fins/summary", {"code": code})


def get_earnings_date(code: str | None = None, date: str | None = None) -> dict:
    """決算発表予定日(/v2/fins/earnings-date、Ver.8.5追加)。"""
    return _get("/fins/earnings-date", {"code": code, "date": date})


def get_daily_quotes(code: str, *, from_date: str | None = None, to_date: str | None = None) -> dict:
    """日足OHLCV(/v2/equities/bars/daily)。"""
    return _get("/equities/bars/daily", {"code": code, "from": from_date, "to": to_date})


def get_valuation(code: str, *, date: str | None = None) -> dict:
    """バリュエーション(/v2/equities/valuation、Ver.8.5追加)。時価総額を含むか未検証。"""
    return _get("/equities/valuation", {"code": code, "date": date})


def get_margin_interest(code: str, *, from_date: str | None = None, to_date: str | None = None) -> dict:
    """信用取引残高(/v2/markets/margin-interest、Ver.8.5追加)。"""
    return _get("/markets/margin-interest", {"code": code, "from": from_date, "to": to_date})


def get_short_sale_report(code: str, *, date: str | None = None) -> dict:
    """空売り報告(/v2/markets/short-sale-report、Ver.8.5追加)。"""
    return _get("/markets/short-sale-report", {"code": code, "date": date})


if __name__ == "__main__":
    try:
        info = get_listed_info(as_of_date="2024-06-28")
        print(f"{len(info)} listed companies")
    except JQuantsAuthMissing as error:
        print(f"SKIPPED (no credentials): {error}")
