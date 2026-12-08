"""戦略A: 決算モメンタム(会社予想比較型)のイベント抽出(Ver.8.8、指示書4章)。

J-Quants `/v2/fins/summary`の実際のフィールド(DiscDate/DiscTime・実績
Sales/OP/OdP/NP/EPS・会社予想FSales/FOP/FOdP/FNP/FEPS、いずれも各開示時点で
公表されていた値そのもの)から、以下を定量化する。

**市場コンセンサスはEDINET・J-Quantsのいずれにも存在しないため(DATA_SOURCE_MATRIX.md、
確認済み)、本モジュールは「会社予想比較型」の単一戦略として実装する**
(指示書「市場コンセンサスが取得できない場合は、会社予想比較型として独立した
戦略にする」)。

**過去の会社予想は当時公表されていた値をそのまま使う**(指示書「訂正後の数値を
遡及適用しない」)。具体的には、ある開示時点iの実績を評価する際、その直前の
開示(i-1以前で直近に有効な値を持つもの)が当時公表していた会社予想(FNP等)を
そのまま比較対象とする。後から修正された予想・実績を遡って適用することはしない。

第2回独立監査準備指示3章「戦略Aの財務期間比較の修正」対応(2026-12-08)。実際の
`/fins/summary`データを調査した結果(DECISION_LOG.md参照)、以下が確認された:
- `FNP`等(F接頭辞、2Q接尾辞なし)は常に**通期(FY)**の会社予想であり、その行の
  `CurPerType`が1Q/2Q/3Qであっても通期実績と比較すべきものではない。
  `FNP2Q`等(2Q接尾辞付き)は半期(2Q累計)の会社予想。1Q・3Q単独の会社予想
  フィールドは存在しない(J-Quants側の提供範囲の限界、データ不足)。
- `DocType`フィールドで実際の決算短信(給弾)と、業績予想のみの修正発表
  (`EarnForecastRevision`等、実績値が空)を区別できる。
- 同一銘柄・同一対象期間(`CurPerSt`/`CurPerEn`/`CurPerType`)に対して、日付の異なる
  複数の実績開示が存在する場合がある(訂正後の財務諸表の再提出。実例: 銘柄コード
  66350のFY2025実績が2026-02-16開示[NP=184百万円]と2026-03-04開示[NP=208百万円]の
  2回提出されている)。後者を`is_correction=True`としてマークする。
- `RetroRst`(遡及修正)・`SigChgInC`(連結範囲の有意な変更)・`ChgByASRev`/`ChgAcEst`
  (会計基準・会計上の見積りの変更)の各フラグが提供されている。前年同期比較の
  いずれかの側でこれらがTrueの場合、比較基盤(会計基準・連結範囲)が異なるため
  前年同期比を計算しない(捏造しない)。
"""
from __future__ import annotations

from dataclasses import dataclass

import market_calendar as mcal

# 実際の決算短信(業績予想のみの修正発表ではない)のDocTypeプレフィックス一覧
# (DECISION_LOG.md記載の実データ調査、530ファイル・37,991行の`/fins/summary`
# キャッシュから収集した全DocType値に基づく)。
_ACTUAL_DOCTYPE_PREFIXES = (
    "1QFinancialStatements_", "2QFinancialStatements_", "3QFinancialStatements_",
    "FYFinancialStatements_", "OtherPeriodFinancialStatements_",
)


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_true(value) -> bool | None:
    """"true"/"false"文字列をbool化する。空・Noneは不明としてNoneを返す(捏造しない)。"""
    if value is None or value == "":
        return None
    return str(value).strip().lower() == "true"


def _is_actual_financial_statement(doc_type: str | None) -> bool:
    return bool(doc_type) and doc_type.startswith(_ACTUAL_DOCTYPE_PREFIXES)


def _is_strictly_earlier_batch(candidate_disc_date: str, candidate_disc_time: str,
                                current_disc_date: str, current_disc_time: str) -> bool:
    """指示書6章「同時刻開示を同一バッチとして処理し、厳密に以前に利用可能となった
    予想のみを比較対象とする」。(DiscDate, DiscTime)が現在行と完全に一致する行は
    同一バッチであり、取得順を実証できないため「以前に利用可能」とは扱わない
    (DiscNoの大小を一切見ない)。
    """
    return (candidate_disc_date, candidate_disc_time) < (current_disc_date, current_disc_time)


@dataclass
class EarningsEvent:
    code: str
    disc_date: str
    disc_time: str
    disc_no: str | None
    doc_type: str | None
    is_actual_disclosure: bool     # 実際の決算短信か(業績予想のみの修正発表ではない)
    is_correction: bool            # 同一対象期間の実績開示が、これより前のDiscDateで既に存在するか
    cur_per_type: str | None     # "1Q"/"2Q"/"3Q"/"FY"等
    cur_fy_end: str | None
    sales: float | None
    op: float | None
    np: float | None
    eps: float | None
    forecast_np_asof_prior_disclosure: float | None  # 直前の有効な開示が公表していたFY予想FNP(同一FY)
    guidance_surprise_pct: float | None   # 同一期間比較が可能な場合のみ算出(下記basis参照)
    guidance_surprise_basis: str | None    # "FY_vs_FY"・"2Q_vs_2Q"・None(比較不可、データ不足または非実績開示)
    fy_progress_ratio_pct: float | None   # 実績(今回の累計対象期間、種類問わず)÷直前有効FY予想×100。
                                           # 「サプライズ」ではない独立した進捗指標(期間の単位が異なるため)。
    is_upward_revision: bool | None       # 直前の有効な開示と同一FYのFNPが上方修正されたか
    yoy_sales_growth_pct: float | None    # 同じCurPerTypeの前年同期比(Sales)
    yoy_op_growth_pct: float | None        # 同上(OP)
    is_revenue_and_profit_growth: bool | None  # 増収増益(Sales・NPとも前年同期比プラス)
    yoy_excluded_reason: str | None        # 前年同期比を計算しなかった理由(基盤不一致)。Noneなら除外なし
    is_after_market_close: bool | None    # 開示時刻が取引時間後かどうか(market_calendar)
    disc_time_known: bool                  # 開示時刻が記録されているか
    retrospective_restatement: bool | None     # RetroRst
    sig_chg_in_consolidation: bool | None       # SigChgInC(連結範囲の有意な変更)
    accounting_basis_changed: bool | None       # ChgByASRev または ChgAcEst


def build_earnings_events(code: str, rows: list[dict]) -> list[EarningsEvent]:
    """1銘柄分のfins/summary応答(古い順でなくてもよい)から、開示順に並べた
    EarningsEventの列を構築する。各フィールドが計算できない場合はNoneとし、
    欠損を捏造しない。
    """
    # Ver.9.1.1第3回独立監査前・必須検収指示6章対応。第2回独立監査の反例「同時刻
    # 開示のDiscNo(番号)を替えるとサプライズ判定が変わる」に対し、Ver.9.1は
    # コメント追加のみで実質的な修正を行っておらず、指示書6章は「DiscNoの欠損有無に
    # 関係なく、同時刻開示の番号順を情報取得順として使用しない。同時刻開示を同一
    # バッチとして処理し、厳密に以前に利用可能となった予想のみを比較対象とする。
    # 該当する予想がなければ算定不能とする」ことを明示的に要求した。
    #
    # 本関数の並べ替え自体(sorted_rows)は、列挙順を決定的にするためDiscNoを
    # 第3キーとして引き続き使うが、**「直前に利用可能だった予想・実績」を探す
    # 各後方探索ループでは、DiscNoの大小を一切見ない**。(disc_date, disc_time)が
    # 現在行と完全に一致する行(=同一バッチ、取得順の実証的な根拠が無い)は
    # 「厳密に以前に利用可能」とは扱わず、スキップする(_is_strictly_earlier_batch
    # 参照)。該当する行が1件も無い場合、予想・前年同期は取得不能(None)のままで、
    # サプライズ・前年同期比は算定不能となる(捏造しない)。
    sorted_rows = sorted(
        rows, key=lambda r: (r.get("DiscDate") or "", r.get("DiscTime") or "", r.get("DiscNo") or ""))

    # 訂正検出の事前パス(指示書「訂正開示と原開示の関係...の管理」への対応)。
    # 同一対象期間(CurPerSt/CurPerEn/CurPerType)の実績開示が複数ある場合、2番目
    # 以降をis_correction=Trueとする。前年同期比・加速度判定のいずれも、訂正を
    # 「前回」の基準としては使わない(元の開示を一貫して使う)。
    is_actual_flags: list[bool] = []
    is_correction_flags: list[bool] = []
    seen_actual_periods: set[tuple[str, str, str | None]] = set()
    for row in sorted_rows:
        doc_type = row.get("DocType") or None
        np_candidate = _to_float(row.get("NP"))
        is_actual = _is_actual_financial_statement(doc_type) and np_candidate is not None
        is_actual_flags.append(is_actual)
        is_correction = False
        if is_actual:
            period_key = (row.get("CurPerSt") or "", row.get("CurPerEn") or "", row.get("CurPerType"))
            if period_key in seen_actual_periods:
                is_correction = True
            else:
                seen_actual_periods.add(period_key)
        is_correction_flags.append(is_correction)

    events: list[EarningsEvent] = []
    for i, row in enumerate(sorted_rows):
        disc_date = row.get("DiscDate") or ""
        disc_time = row.get("DiscTime") or ""
        disc_no = row.get("DiscNo") or None
        doc_type = row.get("DocType") or None
        cur_per_type = row.get("CurPerType") or None
        cur_fy_end = row.get("CurFYEn") or None
        cur_per_st = row.get("CurPerSt") or ""
        sales = _to_float(row.get("Sales"))
        op = _to_float(row.get("OP"))
        np_ = _to_float(row.get("NP"))
        eps = _to_float(row.get("EPS"))

        is_actual = is_actual_flags[i]
        is_correction = is_correction_flags[i]

        retrospective_restatement = _is_true(row.get("RetroRst"))
        sig_chg_in_consolidation = _is_true(row.get("SigChgInC"))
        chg_as_rev = _is_true(row.get("ChgByASRev"))
        chg_ac_est = _is_true(row.get("ChgAcEst"))
        accounting_basis_changed = (
            (bool(chg_as_rev) or bool(chg_ac_est)) if (chg_as_rev is not None or chg_ac_est is not None) else None
        )

        # --- 直前の「有効な」予想を遡って探す(同一FYの開示のうち、その時点で直近に
        # 当該フィールドを公表していたものを使う。指示書「欠損によって最後の有効な
        # 予想を失う」への対応、単に1つ前の行だけを見ない) ---
        forecast_np_prior = None       # FY予想(FNP)
        forecast_np_2q_prior = None    # 半期予想(FNP2Q)
        for j in range(i - 1, -1, -1):
            cand = sorted_rows[j]
            if not _is_strictly_earlier_batch(cand.get("DiscDate") or "", cand.get("DiscTime") or "",
                                               disc_date, disc_time):
                continue  # 同一バッチ(同一DiscDate/DiscTime)は「以前に利用可能」ではない(指示書6章)
            if cand.get("CurFYEn") != cur_fy_end:
                continue
            if forecast_np_prior is None:
                v = _to_float(cand.get("FNP"))
                if v is not None:
                    forecast_np_prior = v
            if forecast_np_2q_prior is None:
                v2 = _to_float(cand.get("FNP2Q"))
                if v2 is not None:
                    forecast_np_2q_prior = v2
            if forecast_np_prior is not None and forecast_np_2q_prior is not None:
                break

        # --- 上方修正判定(同一FYのFY予想FNPが、直前の有効な開示より増えているか) ---
        is_upward_revision = None
        cur_fnp = _to_float(row.get("FNP"))
        if forecast_np_prior is not None and cur_fnp is not None:
            is_upward_revision = cur_fnp > forecast_np_prior

        # --- 会社予想比サプライズ(通期実績は通期予想、半期累計実績は半期予想とのみ
        # 比較する。指示書「通期予想と通期実績の同期間比較」「四半期累計実績と対応する
        # 同期間予想の比較」への対応。1Q・3Qは対応する予想フィールドがJ-Quants側に
        # 存在しないため常にNone=データ不足とする、捏造しない) ---
        guidance_surprise_pct = None
        guidance_surprise_basis = None
        if is_actual:
            if cur_per_type == "FY" and forecast_np_prior not in (None, 0):
                guidance_surprise_pct = (np_ - forecast_np_prior) / abs(forecast_np_prior) * 100
                guidance_surprise_basis = "FY_vs_FY"
            elif cur_per_type == "2Q" and forecast_np_2q_prior not in (None, 0):
                guidance_surprise_pct = (np_ - forecast_np_2q_prior) / abs(forecast_np_2q_prior) * 100
                guidance_surprise_basis = "2Q_vs_2Q"

        # --- 四半期進捗率(「サプライズ」ではなく独立した研究指標。指示書「四半期進捗率を
        # 独立した研究指標として管理」への対応。期間の単位が異なるため予想比較としては
        # 扱わない) ---
        fy_progress_ratio_pct = None
        if is_actual and forecast_np_prior not in (None, 0):
            fy_progress_ratio_pct = np_ / forecast_np_prior * 100

        # --- 前年同期比(同じCurPerTypeかつ、対象期間の開始年(CurPerSt)がちょうど1年前の
        # 実績開示を探す。指示書「対象年度、対象期間、会計基準、連結範囲の一致」への対応:
        # 当期・前年同期のいずれかで遡及修正(RetroRst)または連結範囲の有意な変更
        # (SigChgInC)があった場合、比較基盤が異なるため計算しない) ---
        yoy_sales_growth = yoy_op_growth = None
        is_revenue_and_profit_growth = None
        yoy_excluded_reason = None
        same_type_prior = None
        cur_year = cur_per_st[:4] if len(cur_per_st) >= 4 and cur_per_st[:4].isdigit() else None
        if cur_year is not None and is_actual:
            target_year = str(int(cur_year) - 1)
            for j in range(i - 1, -1, -1):
                candidate = sorted_rows[j]
                if not _is_strictly_earlier_batch(candidate.get("DiscDate") or "", candidate.get("DiscTime") or "",
                                                   disc_date, disc_time):
                    continue  # 同一バッチは「以前に利用可能」ではない(指示書6章)
                cand_per_st = candidate.get("CurPerSt") or ""
                if (candidate.get("CurPerType") == cur_per_type
                        and cand_per_st[:4] == target_year
                        and is_actual_flags[j] and not is_correction_flags[j]):
                    same_type_prior = candidate
                    break
            if same_type_prior is not None:
                cur_retro = retrospective_restatement is True
                cur_sigchg = sig_chg_in_consolidation is True
                prior_retro = _is_true(same_type_prior.get("RetroRst")) is True
                prior_sigchg = _is_true(same_type_prior.get("SigChgInC")) is True
                if cur_retro or prior_retro:
                    yoy_excluded_reason = "retrospective_restatement"
                elif cur_sigchg or prior_sigchg:
                    yoy_excluded_reason = "significant_change_in_consolidation_scope"
        if same_type_prior is not None and yoy_excluded_reason is None:
            prior_sales = _to_float(same_type_prior.get("Sales"))
            prior_op = _to_float(same_type_prior.get("OP"))
            if prior_sales not in (None, 0) and sales is not None:
                yoy_sales_growth = (sales - prior_sales) / abs(prior_sales) * 100
            if prior_op not in (None, 0) and op is not None:
                yoy_op_growth = (op - prior_op) / abs(prior_op) * 100
            if yoy_sales_growth is not None and np_ is not None:
                prior_np = _to_float(same_type_prior.get("NP"))
                if prior_np is not None:
                    is_revenue_and_profit_growth = (yoy_sales_growth > 0) and (np_ > prior_np)

        disc_time_known = bool(disc_time)
        is_after_close = None
        if disc_date and disc_time:
            try:
                # J-QuantsのDiscTimeは"HH:MM:SS"だが、is_after_market_closeは
                # "HH:MM"を期待する("HH:MM:SS"のままだとsplit(":")が3要素になり
                # 2変数へのunpackでValueErrorになっていた、Ver.8.8で修正)。
                is_after_close = mcal.is_after_market_close(disc_date, disc_time[:5])
            except (ValueError, TypeError):
                is_after_close = None

        events.append(EarningsEvent(
            code=code, disc_date=disc_date, disc_time=disc_time, disc_no=disc_no,
            doc_type=doc_type, is_actual_disclosure=is_actual, is_correction=is_correction,
            cur_per_type=cur_per_type, cur_fy_end=cur_fy_end,
            sales=sales, op=op, np=np_, eps=eps,
            forecast_np_asof_prior_disclosure=forecast_np_prior,
            guidance_surprise_pct=guidance_surprise_pct,
            guidance_surprise_basis=guidance_surprise_basis,
            fy_progress_ratio_pct=fy_progress_ratio_pct,
            is_upward_revision=is_upward_revision,
            yoy_sales_growth_pct=yoy_sales_growth, yoy_op_growth_pct=yoy_op_growth,
            is_revenue_and_profit_growth=is_revenue_and_profit_growth,
            yoy_excluded_reason=yoy_excluded_reason,
            is_after_market_close=is_after_close, disc_time_known=disc_time_known,
            retrospective_restatement=retrospective_restatement,
            sig_chg_in_consolidation=sig_chg_in_consolidation,
            accounting_basis_changed=accounting_basis_changed,
        ))
    return events


def is_op_accelerating(events: list[EarningsEvent], index: int) -> bool | None:
    """営業利益の加速(同じCurPerTypeの前回のYoY成長率より今回のYoY成長率が高いか)。
    判定できない場合はNoneを返す(捏造しない)。訂正開示・非実績開示(業績予想のみの
    修正発表等)は「前回」としては使わない(指示書「訂正開示と原開示の関係...の管理」
    への対応、同じ決算期を二重に数えない)。
    """
    current = events[index]
    if current.yoy_op_growth_pct is None:
        return None
    for j in range(index - 1, -1, -1):
        candidate = events[j]
        if not _is_strictly_earlier_batch(candidate.disc_date, candidate.disc_time,
                                           current.disc_date, current.disc_time):
            continue  # 同一バッチは「以前に利用可能」ではない(指示書6章)
        if candidate.cur_per_type != current.cur_per_type:
            continue
        if not candidate.is_actual_disclosure or candidate.is_correction:
            continue
        if candidate.yoy_op_growth_pct is None:
            return None
        return current.yoy_op_growth_pct > candidate.yoy_op_growth_pct
    return None


def first_tradeable_session(disc_date: str, disc_time: str, trading_dates: list[str]) -> str | None:
    """開示日時から見て、最初に新規の情報で取引できる営業日を返す(指示書
    「開示前の約定は禁止する」「引け後発表と場中発表を区別する」への対応)。

    場中発表(引け前)なら、その開示日の大引け後の反応として翌営業日の寄付きから
    取引可能(=反応はdisc_date自体の引けの後、次の営業日)。引け後発表なら、
    その開示日の次の営業日の寄付きから取引可能。いずれも「開示日の次の営業日」が
    最初の約定可能日である(日足ベースでは当日の引け後の情報を当日中には使えない
    ため、場中発表か引け後発表かで最初の約定可能日自体は変わらないが、場中発表の
    場合は当日の「引けにかけての動き」が既に反応を含みうる点が異なる。本関数は
    「新規発注が可能な最初の営業日」のみを返し、場中の反応を取り込むかどうかは
    呼び出し側の責任とする)。
    """
    later = [d for d in trading_dates if d > disc_date]
    return later[0] if later else None
