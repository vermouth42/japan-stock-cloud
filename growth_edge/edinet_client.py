"""EDINET API v2 接続テンプレート(Ver.8.3、指示書2章)。

**本人のAPIキー登録が必要。本セッションでは登録していない。** 無料だが、
氏名・メールアドレス・SMS認証付き電話番号による本人確認が必要な、実名に紐づく
登録であることを確認した(DATA_SOURCE_MATRIX.md参照)。登録方法:
https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1

APIキーは環境変数 EDINET_API_KEY から読む(コード中にハードコードしない。
GitHubにキーを一切含めない)。キー未設定でもモジュールのimport・関数呼び出しの
シグネチャ検証はできるが、実際の通信はEDINET_API_KEY_MISSINGエラーになる
(テストで確認済み、ネットワークは叩かない)。

**市場コンセンサス(アナリスト予想)はEDINETには存在しない**(DATA_SOURCE_MATRIX.md、
調査で確認済み)。取得できるのは企業自身の実績・会社予想(修正後含む)のみであり、
本モジュールの出力はfundamentals.EarningsEventの
surprise_pct_vs_guidance()(会社予想比)にのみ使う。surprise_pct_vs_consensus()
(市場予想比)は別のデータ源が無い限り常にNoneになることを前提とする
(指示書「市場コンセンサス取得を前提にしない」への対応)。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

import env_config

env_config.load_local_env()  # growth_edge/.env (gitignore済み)があれば読み込む

DOCUMENTS_LIST_URL = "https://disclosure.edinet-fsa.go.jp/api/v2/documents.json"
DOCUMENT_URL = "https://disclosure.edinet-fsa.go.jp/api/v2/documents/{doc_id}"


class EdinetApiKeyMissing(RuntimeError):
    pass


def _api_key() -> str:
    key = os.environ.get("EDINET_API_KEY")
    if not key:
        raise EdinetApiKeyMissing(
            "EDINET_API_KEY が設定されていません。無料アカウント登録(本人操作)が必要です。"
            "https://api.edinet-fsa.go.jp/api/auth/index.aspx?mode=1 を参照してください。"
        )
    return key


@dataclass
class EdinetDocument:
    doc_id: str
    edinet_code: str | None
    sec_code: str | None  # 4桁の証券コード(取得できる場合)
    filer_name: str | None
    doc_type_code: str | None  # 120=有価証券報告書, 350=臨時報告書(業績予想の修正等)
    submit_datetime: str | None
    period_end: str | None


def list_documents_for_date(target_date: str, *, doc_type: int = 2, timeout: int = 20) -> list[EdinetDocument]:
    """指定日(YYYY-MM-DD)に提出された書類一覧を取得する。doc_type=2は提出書類一覧+
    メタデータ(1は一覧のみ)。

    Raises:
        EdinetApiKeyMissing: EDINET_API_KEY未設定時。
    """
    key = _api_key()
    url = f"{DOCUMENTS_LIST_URL}?date={target_date}&type={doc_type}&Subscription-Key={key}"
    request = urllib.request.Request(url, headers={"User-Agent": "growth-edge/8.3"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
        raise RuntimeError(f"EDINET document list request failed: {error}") from error

    out = []
    for item in data.get("results", []):
        out.append(EdinetDocument(
            doc_id=item.get("docID"),
            edinet_code=item.get("edinetCode"),
            sec_code=(item.get("secCode") or "")[:4] or None,
            filer_name=item.get("filerName"),
            doc_type_code=item.get("docTypeCode"),
            submit_datetime=item.get("submitDateTime"),
            period_end=item.get("periodEnd"),
        ))
    return out


def download_document_zip(doc_id: str, *, out_path: str, timeout: int = 60) -> str:
    """XBRL等を含むZIPを取得する(type=1)。発行済株式数・実績値の構造化データは
    このZIP内のXBRLファイルから別途パースする必要がある(本テンプレートには
    XBRLパーサーは含まない。登録後の実データで追加実装する前提)。
    """
    key = _api_key()
    url = f"{DOCUMENT_URL.format(doc_id=doc_id)}?type=1&Subscription-Key={key}"
    request = urllib.request.Request(url, headers={"User-Agent": "growth-edge/8.3"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content = response.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
        raise RuntimeError(f"EDINET document download failed: {error}") from error
    with open(out_path, "wb") as f:
        f.write(content)
    return out_path


if __name__ == "__main__":
    import sys

    try:
        docs = list_documents_for_date(sys.argv[1] if len(sys.argv) > 1 else "2026-11-20")
        print(f"{len(docs)} documents found")
    except EdinetApiKeyMissing as error:
        print(f"SKIPPED (no API key): {error}")
