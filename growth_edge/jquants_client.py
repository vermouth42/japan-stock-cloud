"""J-Quants API v2 接続クライアント(Ver.8.3でv1想定で作成、Ver.8.5でv2へ移行、
Ver.8.6で実キーによる実通信を確認し、実際のレスポンス仕様に合わせて全面更新)。

**Ver.8.6で実際のAPIキーにより確認した事実(確認日2026-12-05、本人のキーで実通信)**:

- 認証はv2のまま(`x-api-key`ヘッダー)。トークン交換は不要(Ver.8.5の結論どおり)。
- `/v2/equities/master`・`/v2/equities/bars/daily`・`/v2/fins/summary`・
  `/v2/fins/earnings-date`・`/v2/equities/valuation`は無料プランでHTTP 200
  (実際に取得できることを確認済み)。
- `/v2/markets/margin-interest`・`/v2/markets/short-sale-report`・
  `/v2/equities/bars/daily/am`・`/v2/bulk/list`・`/v2/bulk/get`は無料プランで
  HTTP 403「This API is not available on your subscription.」(有料プラン限定と
  確認済み)。EDINET同様、これらは「未接続」ではなく「無料プランでは提供されない」
  ことが確定した事実である。
- 無料プランのデータ対象期間は固定の「○年分」ではなく**ローリングウィンドウ**で、
  本セッション確認時点(2026-12-05)は「2024-09-12〜2026-09-12」(400エラーの
  メッセージから判明)。これは「直近約12週間のエンバーゴ+約2年分の遡及」という
  DATA_SOURCE_MATRIX.mdの記述と整合する。固定の日付をハードコードせず、
  `get_subscription_date_range()`で毎回動的に確認すること。
- `/v2/equities/master`は短縮カラム名を使う(例: `CoName`・`Mkt`・`MktNm`・`S33`)。
  **上場廃止を示す明示的なフラグは存在しない**。Ver.8.5までの実装は
  market_code=="9"を上場廃止と仮定していたが、実際のv2スキーマにはそのような
  コードは無い。v2では「ある日付のmasterスナップショットに銘柄が存在する」こと
  自体が「その日時点で上場していた」ことを意味し、上場廃止は「後の日付の
  スナップショットに存在しなくなる」という形で暗黙的に表現される。本ファイルの
  `ListedInfo.is_delisted`は常にFalseを返すよう修正した(誤ったフラグ判定より、
  判定しないことを明示する方が安全)。
- `/v2/equities/bars/daily`の`MktCap`列は、その日の終値ベースの時価総額(単位:
  百万円)を直接返す。指示書の「過去時点の発行済株式数×当時の株価」という計算を
  自前で行わなくても、この列をそのまま時価総額(50〜300億円=5,000〜30,000百万円)
  のフィルタに使える(DATA_COVERAGE_REPORT.md参照)。
- `/v2/fins/summary`には発行済株式数(`ShOutFY`)・開示日時(`DiscDate`/`DiscTime`)・
  会社予想(`F`接頭辞、例: `FOP`・`FNP`・`FEPS`)が含まれる。**市場コンセンサスでは
  なく会社予想である**ことに注意(フィールド名に`Fwd`を使う`/equities/valuation`の
  `FwdEPS`等も、会社予想から算出された値である可能性が高く、アナリスト予想では
  ないと推定される。確証は得られていないため、`surprise_pct_vs_consensus`の
  データ源としては使わない)。

無料プランのレート制限は本人の指示通り「毎分5回」として実装した(公式の数値表を
本セッションでは直接確認できていないため、安全側に倒した暫定値。429が返れば
Retry-Afterヘッダーまたは指数バックオフで自動的に待機する)。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import env_config

env_config.load_local_env()  # growth_edge/.env (gitignore済み)があれば読み込む

BASE_URL = "https://api.jquants.com/v2"
CACHE_DIR = Path(__file__).resolve().parent / "cache" / "jquants"

# Ver.8.7で導入、Ver.8.8で3段階に修正: 日付指定の有無だけでは「確定済みデータ」
# かどうかを正しく判定できない(指示書2章「日付指定の有無だけで確定データと
# 判断しない」)。実際には以下の3段階で扱う:
#   (a) date/from/toを一切指定しない「最新」問い合わせ → 短いTTL(1時間)。
#   (b) 指定した日付(またはtoの終端)が「今日以降」(当日・将来日) → 未確定のため
#       同じ短いTTL(1時間)を適用する(当日分はまだ終値が確定していない、
#       将来日は本来データが存在しないはずだが、万一レスポンスがあっても
#       確定扱いしない)。
#   (c) 指定した日付が過去で、かつ_RECENT_REVISION_WINDOW_DAYS以内(直近の
#       訂正が入りうる期間) → 中間TTL(1日)。J-Quantsが訂正済みデータで
#       過去の応答を上書きする可能性に備える(指示書「訂正された過去データ」)。
#   (d) それより古い確定済みデータ → 無期限キャッシュ(従来通り)。
_LATEST_DATA_CACHE_TTL_SECONDS = 3600.0       # 1時間((a)(b)共通)
_RECENT_REVISION_CACHE_TTL_SECONDS = 86400.0  # 1日((c))
_RECENT_REVISION_WINDOW_DAYS = 30             # (c)の対象期間
_TEMPORAL_PARAM_KEYS = ("date", "from", "to")


@dataclass
class _FetchStats:
    """API取得回数・処理時間・取得件数・欠損率を記録する(指示書2章)。
    read_db/write_dbのような永続化はせず、プロセス内の簡易カウンタとして持つ。
    """
    calls_made: int = 0
    cache_hits: int = 0
    retries_429: int = 0
    errors: int = 0
    cache_corruption_recovered: int = 0
    total_wait_seconds: float = 0.0
    total_network_seconds: float = 0.0
    rows_fetched_by_path: dict = field(default_factory=dict)
    empty_responses_by_path: dict = field(default_factory=dict)

    def record_fetch(self, path: str, row_count: int) -> None:
        self.rows_fetched_by_path[path] = self.rows_fetched_by_path.get(path, 0) + row_count
        if row_count == 0:
            self.empty_responses_by_path[path] = self.empty_responses_by_path.get(path, 0) + 1

    def missing_rate_by_path(self) -> dict:
        """各エンドポイントで「0件応答」が占めた割合(欠損率の簡易指標)。"""
        out = {}
        for path, total_rows in self.rows_fetched_by_path.items():
            empties = self.empty_responses_by_path.get(path, 0)
            out[path] = {"rows_fetched": total_rows, "empty_responses": empties}
        return out

    def as_dict(self) -> dict:
        return {
            "calls_made": self.calls_made, "cache_hits": self.cache_hits,
            "retries_429": self.retries_429, "errors": self.errors,
            "cache_corruption_recovered": self.cache_corruption_recovered,
            "total_wait_seconds": round(self.total_wait_seconds, 1),
            "total_network_seconds": round(self.total_network_seconds, 1),
            "missing_rate_by_path": self.missing_rate_by_path(),
        }


stats = _FetchStats()

# 無料プランで無効(HTTP 403)と確認済みのエンドポイント(確認日2026-12-05)。
# 呼び出し自体は禁止しない(将来プラン変更時に動作確認できるように)が、
# 関数のdocstringで明示する。
PAID_PLAN_ONLY_ENDPOINTS = {
    "/markets/margin-interest",
    "/markets/short-sale-report",
    "/equities/bars/daily/am",
    "/bulk/list",
    "/bulk/get",
}


class JQuantsAuthMissing(RuntimeError):
    pass


class JQuantsRateLimitExceeded(RuntimeError):
    pass


def _api_key() -> str:
    key = os.environ.get("JQUANTS_API_KEY")
    if not key:
        raise JQuantsAuthMissing(
            "JQUANTS_API_KEY が設定されていません。https://jpx-jquants.com/en/dashboard "
            "でAPIキーを発行し、growth_edge/setup_credentials.ps1 で設定してください。"
        )
    return key


class RateLimiter:
    """無料プランの「毎分max_calls_per_minute回」制限を守るための単純な
    スライディングウィンドウ式レート制限。呼び出し前に必要なだけ待機する。
    """

    def __init__(self, max_calls_per_minute: int = 5, window_seconds: float = 60.0):
        self.max_calls = max_calls_per_minute
        self.window = window_seconds
        self._call_times: list[float] = []

    def wait_if_needed(self, *, sleep=time.sleep, now=time.monotonic) -> float:
        current = now()
        self._call_times = [t for t in self._call_times if current - t < self.window]
        waited = 0.0
        if len(self._call_times) >= self.max_calls:
            oldest = self._call_times[0]
            wait_for = self.window - (current - oldest) + 0.05
            if wait_for > 0:
                sleep(wait_for)
                waited = wait_for
            current = now()
            self._call_times = [t for t in self._call_times if current - t < self.window]
        self._call_times.append(now())
        return waited


_rate_limiter = RateLimiter(max_calls_per_minute=5)


class CacheOnlyMiss(RuntimeError):
    """CACHE_ONLY_MODE中にキャッシュが存在しない(または破損している)ために
    ネットワーク取得が必要になった場合に送出する。Ver.9.0監査指示書1章
    「キャッシュ未存在時は終了しネット取得にフォールバックしない」への対応。
    デフォルトはFalse(既存の全呼び出し元の挙動は変更しない)。
    """


CACHE_ONLY_MODE = False


def _cache_path(path: str, params: dict | None) -> Path:
    # Ver.8.7訂正: None値を含めたままキーを計算すると、{"date": d}と
    # {"date": d, "code": None}という「実質的に同じ呼び出し」が異なるキャッシュ
    # ファイルになってしまう(呼び出し元の関数によってキー構造が変わるため)。
    # 実際にAPIへ送られるのはNoneを除いたパラメータのみなので、キーもNoneを
    # 除いた後のパラメータから計算する(get_listed_info等、複数の公開関数から
    # 同じキャッシュを共有できるようにするため)。
    filtered = {k: v for k, v in (params or {}).items() if v is not None}
    key = path + "?" + json.dumps(filtered, sort_keys=True)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    safe_name = re.sub(r"[^A-Za-z0-9_]+", "_", path.strip("/")) + "_" + digest
    return CACHE_DIR / f"{safe_name}.json"


def _cache_ttl_seconds(params: dict | None) -> float | None:
    """このクエリのキャッシュ有効期限(秒)を返す。Noneは無期限(確定済みの古い
    過去データ)を意味する。Ver.8.8で3段階化(モジュール先頭のコメント参照)。
    """
    import datetime as _dt

    if not params:
        return _LATEST_DATA_CACHE_TTL_SECONDS  # date/from/toが無い=最新問い合わせ

    temporal_values = [params.get(k) for k in _TEMPORAL_PARAM_KEYS if params.get(k) is not None]
    if not temporal_values:
        return _LATEST_DATA_CACHE_TTL_SECONDS

    # 複数ある場合(from+to等)は最も新しい(未来に近い)値で判定する。
    # 日付形式でない値(code等)が混入している可能性は無視する(ValueErrorは
    # 「判定できない→安全側で最新扱い」とする)。
    today = _dt.date.today()
    try:
        latest_date = max(_dt.date.fromisoformat(v) for v in temporal_values)
    except ValueError:
        return _LATEST_DATA_CACHE_TTL_SECONDS

    if latest_date >= today:
        return _LATEST_DATA_CACHE_TTL_SECONDS  # 当日・将来日は未確定
    if (today - latest_date).days <= _RECENT_REVISION_WINDOW_DAYS:
        return _RECENT_REVISION_CACHE_TTL_SECONDS  # 訂正が入りうる直近期間
    return None  # 十分に古い、確定済みデータ(無期限キャッシュ)


def _read_cache(cache_file: Path) -> dict | None:
    """キャッシュを読む。壊れていれば(JSON解析失敗・想定キー欠如)破損ファイルとして
    削除し、Noneを返してネットワーク再取得に回す(指示書「キャッシュ破損対策」)。
    """
    try:
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
        if "data" not in payload or "fetched_at" not in payload:
            raise ValueError("cache payload missing required keys")
        return payload
    except (json.JSONDecodeError, ValueError, OSError):
        stats.cache_corruption_recovered += 1
        try:
            cache_file.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def _write_cache_atomic(cache_file: Path, payload: dict) -> None:
    """途中で中断されても中間状態のファイルが残らないよう、一時ファイルに書いてから
    rename(同一ファイルシステム内では原子的)する(指示書「キャッシュ破損対策」)。
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_file = cache_file.with_suffix(cache_file.suffix + f".tmp{os.getpid()}")
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_file, cache_file)


def _get(
    path: str,
    params: dict | None = None,
    *,
    timeout: int = 20,
    use_cache: bool = True,
    force_refresh: bool = False,
    max_retries: int = 5,
) -> dict:
    """指定エンドポイントを呼び出す。レート制限・ディスクキャッシュ・429リトライ・
    URLエンコード・取得統計(stats)に対応する。

    use_cache=True(既定)の場合、同じpath+paramsで過去に取得済みのレスポンスが
    cache/jquants/にあればネットワークに接続せずそれを返す(途中再開・レート制限
    節約のため)。force_refresh=Trueで強制的に再取得する。
    日付指定の有無だけでキャッシュの有効期限を決めるのではなく、
    `_cache_ttl_seconds()`が当日・将来日・直近(訂正の可能性がある期間)・
    十分に古い確定済みデータの4段階を判定する(指示書「日付指定の有無だけで
    確定データと判断しない」「当日、将来日、訂正された過去データ...を適切に
    扱う」への対応)。
    """
    cache_file = _cache_path(path, params)
    if use_cache and not force_refresh and cache_file.exists():
        cached = _read_cache(cache_file)
        if cached is not None:
            ttl = _cache_ttl_seconds(params)
            age = time.time() - cached["fetched_at"]
            if ttl is None or age <= ttl or CACHE_ONLY_MODE:
                # CACHE_ONLY_MODE中はTTL失効済みでも、存在するキャッシュを
                # そのまま使う(再現性優先。ネットワークには一切接続しない)。
                stats.cache_hits += 1
                return cached["data"]

    if CACHE_ONLY_MODE:
        raise CacheOnlyMiss(
            f"CACHE_ONLY_MODE: no usable cache for {path} params={params} "
            f"(expected {cache_file}). ネット取得にフォールバックしない(Ver.9.0指示書1章)。"
        )

    key = _api_key()

    # Ver.9.0追加監査指示書「ページネーション対策」対応。J-Quants APIはレスポンスが
    # 約5,000,000バイトを超えると`pagination_key`を返し、1回のレスポンスには
    # 一部のデータしか含まれない(公式仕様、jpx-jquants.com/en/spec/pagination)。
    # これまで`_get()`はこのキーを一切見ておらず、該当した場合はデータが無警告で
    # 欠落していた可能性がある(既存キャッシュ1175件を全件走査した結果、
    # pagination_keyが実際に現れた例は0件だったため、現時点のデータ量では
    # 実害は確認されていないが、将来のデータ蓄積・valuationエンドポイント移行で
    # 該当しうるため、ここで対応する)。`pagination_key`が無くなるまで同一の
    # 検索条件のまま`&pagination_key=...`を付けて再取得し、`data`配列を連結する。
    def _fetch_all_pages() -> dict:
        merged: dict | None = None
        page_params = dict(params) if params else {}
        while True:
            page_query = ""
            filtered_page = {k: v for k, v in page_params.items() if v is not None}
            if filtered_page:
                page_query = "?" + urllib.parse.urlencode(filtered_page)
            page_url = BASE_URL + path + page_query
            page_request = urllib.request.Request(page_url, headers={"x-api-key": key})
            attempt = 0
            while True:
                _rate_limiter.wait_if_needed()
                stats.calls_made += 1
                network_start = time.monotonic()
                try:
                    with urllib.request.urlopen(page_request, timeout=timeout) as response:
                        page_data = json.loads(response.read().decode("utf-8"))
                    stats.total_network_seconds += time.monotonic() - network_start
                    break
                except urllib.error.HTTPError as error:
                    stats.total_network_seconds += time.monotonic() - network_start
                    if error.code == 429 and attempt < max_retries:
                        stats.retries_429 += 1
                        retry_after = error.headers.get("Retry-After") if error.headers else None
                        wait_seconds = float(retry_after) if retry_after else (2 ** attempt) * 5.0
                        time.sleep(wait_seconds)
                        stats.total_wait_seconds += wait_seconds
                        attempt += 1
                        continue
                    stats.errors += 1
                    if error.code == 429:
                        raise JQuantsRateLimitExceeded(
                            f"J-Quants rate limit (429) persisted after {max_retries} retries for {path}"
                        ) from error
                    body = error.read().decode("utf-8", errors="replace") if hasattr(error, "read") else ""
                    raise RuntimeError(
                        f"J-Quants request failed: HTTP {error.code} for {path}: {body[:300]}") from error
                except (urllib.error.URLError, TimeoutError) as error:
                    stats.total_network_seconds += time.monotonic() - network_start
                    stats.errors += 1
                    raise RuntimeError(f"J-Quants request failed: {error} for {path}") from error
            row_count = len(page_data.get("data", [])) if isinstance(page_data, dict) else 0
            stats.record_fetch(path, row_count)
            if merged is None:
                merged = page_data
            elif isinstance(page_data, dict) and isinstance(page_data.get("data"), list):
                merged.setdefault("data", [])
                merged["data"].extend(page_data["data"])
            next_key = page_data.get("pagination_key") if isinstance(page_data, dict) else None
            if not next_key:
                break
            page_params = dict(params) if params else {}
            page_params["pagination_key"] = next_key
        if isinstance(merged, dict):
            merged.pop("pagination_key", None)
        return merged

    data = _fetch_all_pages()
    if use_cache:
        filtered = {k: v for k, v in (params or {}).items() if v is not None}
        query = ("?" + urllib.parse.urlencode(filtered)) if filtered else ""
        _write_cache_atomic(cache_file, {"url": BASE_URL + path + query, "fetched_at": time.time(), "data": data})
    return data


def get_subscription_date_range() -> tuple[str, str] | None:
    """無料プランの現在のデータ対象期間(ローリングウィンドウ)を動的に確認する。

    固定の日付をハードコードすると、セッションをまたいで古くなる
    (無料プランは「直近12週エンバーゴ+約2年分」のローリングウィンドウであり、
    確認時点に応じて範囲自体が動く)。意図的に範囲外の日付(1900-01-01)を
    指定して400エラーを発生させ、そのエラーメッセージから実際の範囲を抜き出す。
    """
    try:
        _get("/equities/master", {"date": "1900-01-01"}, use_cache=False)
    except RuntimeError as error:
        match = re.search(r"(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})", str(error))
        if match:
            return match.group(1), match.group(2)
    return None


@dataclass
class ListedInfo:
    """is_delisted: Ver.8.6: v2のmasterに明示的な上場廃止フラグは存在しないため、
    スナップショット(ある日付のmaster応答)に含まれる銘柄は常にFalseとする。
    上場廃止は「後の日付のスナップショットに存在しなくなる」ことで判定する
    (build_point_in_time_universe()を複数日付で呼び出す側の責任)。
    """
    code: str
    company_name: str
    market_code: str | None       # 例: "0113"
    market_code_name: str | None  # 例: "グロース"
    is_delisted: bool
    company_name_en: str | None = None
    sector33_code: str | None = None
    sector33_name: str | None = None


def get_listed_info(*, as_of_date: str | None = None, code: str | None = None,
                     use_cache: bool = True) -> list[ListedInfo]:
    """銘柄マスタ(/v2/equities/master)。as_of_dateで点時点取得が可能
    (確認済み、Ver.8.6)。無料プランの対象期間外を指定するとHTTP 400になる
    (get_subscription_date_range()参照)。"""
    data = _get("/equities/master", {"date": as_of_date, "code": code}, use_cache=use_cache)
    out = []
    for item in data.get("data", []):
        out.append(ListedInfo(
            code=item.get("Code"),
            company_name=item.get("CoName"),
            company_name_en=item.get("CoNameEn"),
            market_code=item.get("Mkt"),
            market_code_name=item.get("MktNm"),
            sector33_code=item.get("S33"),
            sector33_name=item.get("S33Nm"),
            is_delisted=False,
        ))
    return out


@dataclass
class DailyBar:
    date: str
    code: str
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None
    value_jpy: float | None       # その日の売買代金("Va")
    is_limit_up: bool
    is_limit_down: bool
    adj_factor: float | None
    adj_open: float | None
    adj_high: float | None
    adj_low: float | None
    adj_close: float | None
    adj_volume: float | None
    market_cap_million_jpy: float | None  # "MktCap"。過去時点の時価総額に直接使える
    ex_rights_ratio: float | None


def get_daily_quotes(code: str, *, from_date: str | None = None, to_date: str | None = None,
                      use_cache: bool = True) -> list[DailyBar]:
    """日足OHLCV(/v2/equities/bars/daily)。無料プランでHTTP 200(確認済み、Ver.8.6)。
    MktCap列をそのまま過去時点の時価総額フィルタに使える(DATA_COVERAGE_REPORT.md)。
    """
    data = _get("/equities/bars/daily", {"code": code, "from": from_date, "to": to_date},
                use_cache=use_cache)
    out = []
    for item in data.get("data", []):
        out.append(DailyBar(
            date=item.get("Date"), code=item.get("Code"),
            open=item.get("O"), high=item.get("H"), low=item.get("L"), close=item.get("C"),
            volume=item.get("Vo"), value_jpy=item.get("Va"),
            is_limit_up=(item.get("UL") == "1"), is_limit_down=(item.get("LL") == "1"),
            adj_factor=item.get("AdjFactor"),
            adj_open=item.get("AdjO"), adj_high=item.get("AdjH"),
            adj_low=item.get("AdjL"), adj_close=item.get("AdjC"), adj_volume=item.get("AdjVo"),
            market_cap_million_jpy=item.get("MktCap"), ex_rights_ratio=item.get("ExRT"),
        ))
    return out


def get_financial_statements(code: str, *, use_cache: bool = True) -> list[dict]:
    """決算短信サマリー(/v2/fins/summary)。無料プランでHTTP 200(確認済み、Ver.8.6)。

    フィールド数が多く(約100項目)変更され得るため、生dictのリストをそのまま返す。
    本プロジェクトで重要な項目: DiscDate/DiscTime(開示日時)・Sales/OP/OdP/NP/EPS
    (実績)・FSales/FOP/FOdP/FNP/FEPS(会社予想、市場コンセンサスではない)・
    ShOutFY(発行済株式数)・AvgSh(平均株式数)。
    """
    data = _get("/fins/summary", {"code": code}, use_cache=use_cache)
    return data.get("data", [])


@dataclass
class EarningsDateRow:
    pub_date: str | None       # 直近の開示日(PubDate)
    scheduled_date: str | None  # 次回決算発表予定日(SchDate)
    fiscal_quarter: str | None  # FQName
    fiscal_year_end: str | None  # FYE
    code: str
    company_name: str | None


def get_earnings_date(code: str | None = None, date: str | None = None,
                       *, use_cache: bool = True) -> list[EarningsDateRow]:
    """決算発表予定日(/v2/fins/earnings-date)。無料プランでHTTP 200(確認済み、Ver.8.6)。"""
    data = _get("/fins/earnings-date", {"code": code, "date": date}, use_cache=use_cache)
    out = []
    for item in data.get("data", []):
        out.append(EarningsDateRow(
            pub_date=item.get("PubDate"), scheduled_date=item.get("SchDate"),
            fiscal_quarter=item.get("FQName"), fiscal_year_end=item.get("FYE"),
            code=item.get("Code"), company_name=item.get("CoName"),
        ))
    return out


@dataclass
class ValuationRow:
    date: str
    code: str
    eps: float | None
    forward_eps: float | None  # "FwdEPS"。会社予想ベースと推定(市場コンセンサスではない、未確証)
    bps: float | None
    roe: float | None
    forward_roe: float | None
    per: float | None
    forward_per: float | None
    pbr: float | None
    market_cap_million_jpy: float | None


def get_valuation(code: str, *, date: str | None = None, use_cache: bool = True) -> list[ValuationRow]:
    """バリュエーション(/v2/equities/valuation)。無料プランでHTTP 200(確認済み、Ver.8.6)。"""
    data = _get("/equities/valuation", {"code": code, "date": date}, use_cache=use_cache)
    out = []
    for item in data.get("data", []):
        out.append(ValuationRow(
            date=item.get("Date"), code=item.get("Code"),
            eps=item.get("EPS"), forward_eps=item.get("FwdEPS"), bps=item.get("BPS"),
            roe=item.get("ROE"), forward_roe=item.get("FwdROE"),
            per=item.get("PER"), forward_per=item.get("FwdPER"), pbr=item.get("PBR"),
            market_cap_million_jpy=item.get("MktCap"),
        ))
    return out


def get_margin_interest(code: str, *, from_date: str | None = None, to_date: str | None = None) -> dict:
    """信用取引残高(/v2/markets/margin-interest)。
    **無料プランではHTTP 403(確認済み、Ver.8.6、「This API is not available on
    your subscription.」)。有料プラン限定。** 呼び出し自体は禁止しないが、
    無料プランでは必ず例外になることを想定して呼ぶこと(DATA_COVERAGE_REPORT.md)。
    """
    return _get("/markets/margin-interest", {"code": code, "from": from_date, "to": to_date},
                use_cache=False)


def get_short_sale_report(code: str, *, date: str | None = None) -> dict:
    """空売り報告(/v2/markets/short-sale-report)。
    **無料プランではHTTP 403(確認済み、Ver.8.6)。有料プラン限定。**
    """
    return _get("/markets/short-sale-report", {"code": code, "date": date}, use_cache=False)


if __name__ == "__main__":
    try:
        rng = get_subscription_date_range()
        print(f"subscription date range: {rng}")
        info = get_listed_info(as_of_date=rng[1] if rng else None)
        print(f"{len(info)} listed companies")
        growth = [i for i in info if i.market_code_name == "グロース"]
        print(f"{len(growth)} growth-market companies")
    except JQuantsAuthMissing as error:
        print(f"SKIPPED (no credentials): {error}")
