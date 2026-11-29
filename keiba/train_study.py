"""調教評価 (train_grade) の検証.

調教評価は 2025 年以降しか無いので、その期間だけで次を出す。
  [T1] 年別の充足率と評価の内訳
  [T2] 評価別の成績 (モデル無し・単純集計): 勝率・複勝率・市場比 A/E・単勝/複勝回収率 (年別も)
  [T3] 評価 × 人気帯 の単勝・複勝回収率
  [T4] ウォークフォワード (学習は検証期間より前のデータのみ)
       M0 市場だけ / M1 市場 + 調教評価 / M2 これまでの最良モデル(D) + 調教評価
       それぞれの指数1位で 8 通りの買い方をした場合の 的中率・回収率、期待値ルールの成績
[T2][T3] は全期間をまとめた集計なので「どの評価・人気帯が良かったか」を後から選ぶと
過大評価になる。年別に同じ傾向が続くかを必ず確認すること。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .backtest import walk_forward
from .betting import Strategy
from .explore import (_fmt, _roi_ci, pattern_rows, pattern_table, rank1_rows, threshold_table)
from .features import build_features
from .model import ConditionalLogit, TwoStageModel, softmax_by_group, _group_index, trainable, \
    winner_target, log_loss_winner

POP_BINS = [0, 1, 3, 6, 10, 99]
POP_LABELS = ["1番人気", "2-3番人気", "4-6番人気", "7-10番人気", "11番人気以下"]


def _ci_cols(ret: np.ndarray) -> dict:
    roi, lo, hi = _roi_ci(ret)
    return {"回収率": roi, "lo95": lo, "hi95": hi}


def _place_returns(F: pd.DataFrame, payouts: pd.DataFrame | None) -> pd.Series:
    """各出走の複勝払戻 (1円あたり)。払戻テーブルに複勝が無いレースは NaN。"""
    if payouts is None or not len(payouts):
        return pd.Series(np.nan, index=F.index)
    pl = payouts[payouts["bet_type"] == "複勝"]
    have = set(pl["race_id"])
    m = {(r, c[0]): v for r, c, v in zip(pl["race_id"], pl["combo"], pl["ret"]) if len(c) == 1}
    vals = [m.get((r, int(n)), 0.0) if r in have else np.nan
            for r, n in zip(F["race_id"], F["horse_no"])]
    return pd.Series(vals, index=F.index)


def grade_table(d: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    rows = []
    for key, g in d.groupby(by, observed=True, dropna=False):
        key = key if isinstance(key, tuple) else (key,)
        pr = g["place_ret"].dropna().to_numpy()
        w = _ci_cols(g["win_ret"].to_numpy())
        p = _ci_cols(pr) if len(pr) else {"回収率": np.nan, "lo95": np.nan, "hi95": np.nan}
        rows.append({**dict(zip(by, key)), "出走数": len(g), "勝率": g["won"].mean(),
                     "複勝率": g["top3"].mean(), "A/E": g["won"].sum() / g["p_mkt"].sum(),
                     "単勝回収率": w["回収率"], "単勝lo95": w["lo95"],
                     "複勝回収率": p["回収率"], "複勝lo95": p["lo95"]})
    return pd.DataFrame(rows)


def _tg_flags(F: pd.DataFrame, since: pd.Timestamp) -> list[str]:
    """調教評価を 0/1 の列にする。最多の評価を基準 (列なし) にし、欠損も1列にする。"""
    vc = F.loc[F["date"] >= since, "train_grade"].value_counts()
    levels = list(vc.index[:6])
    cols = []
    for v in levels[1:]:
        c = f"tg={v}"
        F[c] = (F["train_grade"] == v).astype(float)
        cols.append(c)
    F["tg=なし"] = F["train_grade"].isna().astype(float)
    cols.append("tg=なし")
    return cols


def _rolling_logit(F: pd.DataFrame, base_logp: pd.Series, flags: list[str], fit_from, test_start,
                   step_months: int = 3, l2: float = 1.0) -> pd.DataFrame:
    """P ∝ exp(a·base_logp + Σ b·flag)。fit_from〜t で学習し t〜t+step を予測 (拡大窓)。"""
    F = F.assign(_base=base_logp.to_numpy())
    feats = ["_base"] + flags
    t, end, out = pd.Timestamp(test_start), F["date"].max(), []
    coefs = []
    while t <= end:
        t1 = t + pd.DateOffset(months=step_months)
        tr = F[(F["date"] >= fit_from) & (F["date"] < t)]
        tr = tr[trainable(tr) & tr["_base"].notna()]
        te = F[(F["date"] >= t) & (F["date"] < t1)]
        te = te[trainable(te) & te["_base"].notna()]
        if len(te) and len(tr):
            m = ConditionalLogit(l2=l2).fit(tr[feats].to_numpy(), winner_target(tr), tr["race_id"].to_numpy())
            p = softmax_by_group(m.utility(te[feats].to_numpy()), _group_index(te["race_id"].to_numpy()))
            o = te[["race_id", "date", "horse_id", "horse_no", "odds_win", "p_mkt", "finish_pos", "mkt_ok"]].copy()
            o["p"] = p
            o["ev"] = o["p"] * o["odds_win"]
            out.append(o)
            coefs.append(pd.Series(m.coef_ / m.scale_, index=feats, name=str(t.date())))
        t = t1
    pred = pd.concat(out) if out else pd.DataFrame()
    pred.attrs["coefs"] = pd.DataFrame(coefs)
    return pred


def run(raw: pd.DataFrame, payouts: pd.DataFrame | None = None, test_start: str | None = None,
        log=print) -> str:
    L: list[str] = []

    def out(s=""):
        L.append(s)
        log(s)

    if "train_grade" not in raw or raw["train_grade"].notna().sum() == 0:
        return "調教評価 (train_grade) がデータにありません"
    F, cols = build_features(raw, extra=True)
    F = F[F["finish_pos"].notna()].copy()
    F["year"] = F["date"].dt.year
    since = F.loc[F["train_grade"].notna(), "date"].min().normalize()
    since = pd.Timestamp(year=since.year, month=since.month, day=1)
    test_start = pd.Timestamp(test_start) if test_start else since + pd.DateOffset(months=6)
    d = F[(F["date"] >= since) & F["mkt_ok"].astype(bool)].copy()
    d["win_ret"] = (d["finish_pos"] == 1) * d["odds_win"]
    d["place_ret"] = _place_returns(d, payouts)
    d["評価"] = d["train_grade"].fillna("(なし)")
    d["pop"] = d.groupby("race_id")["odds_win"].rank(method="first")
    d["人気"] = pd.cut(d["pop"], POP_BINS, labels=POP_LABELS)

    out(f"調教評価のある期間: {since.date()} 〜 {F['date'].max().date()}  "
        f"({d['race_id'].nunique()} レース / {len(d)} 出走)")
    out("\n[T1] 年別の充足率と評価の内訳 (割合)")
    t1 = pd.crosstab(d["year"], d["評価"], normalize="index").round(3)
    t1.insert(0, "出走数", d.groupby("year").size())
    out(t1.reset_index().to_string(index=False))

    out("\n[T2] 評価別の成績 (全馬をその評価で買った場合。A/E = 実勝利 / オッズから見た期待勝利)")
    out(_fmt(grade_table(d, ["評価"])))
    out("--- 年別 (同じ傾向が両方の年で続くか)")
    out(_fmt(grade_table(d, ["評価", "year"])))

    out("\n[T3] 評価 × 人気帯")
    out(_fmt(grade_table(d, ["評価", "人気"])))

    # ---- [T4] walk-forward
    out(f"\n[T4] ウォークフォワード (検証 {test_start.date()} 〜。学習はその時点より前のデータのみ)")
    flags = _tg_flags(F, since)
    logp = np.log(F["p_mkt"].clip(1e-6))
    log("  M0/M1 学習中...")
    m0 = _rolling_logit(F, logp, [], since, test_start)
    m1 = _rolling_logit(F, logp, flags, since, test_start)
    log("  M2 学習中 (これまでの最良モデル D。数分かかります)...")
    base_cols = [c for c in cols if c != "train_ae"]
    _, _, pd_, _ = walk_forward(F, base_cols, test_months=3, test_start=since,
                                make_model=lambda: TwoStageModel(base_cols, kind="gbm", use_market=True),
                                base_strategy=Strategy(ev_min=9e9), verbose=False)
    pD = pd.Series(np.nan, index=F.index)
    key = F["race_id"] + "_" + F["horse_no"].astype(int).astype(str)
    mp = dict(zip(pd_["race_id"] + "_" + pd_["horse_no"].astype(int).astype(str), pd_["p"]))
    pD = np.log(key.map(mp).clip(1e-6))
    m2 = _rolling_logit(F, pD, flags, since, test_start)
    dpred = pd_[pd_["date"] >= test_start].copy()

    models = {"M0 市場だけ": m0, "M1 市場+調教評価": m1, "D (調教評価なし)": dpred, "M2 D+調教評価": m2}
    rows = []
    for name, pr in models.items():
        if pr.empty:
            continue
        ok = trainable(pr.assign(field_size=pr.groupby("race_id")["race_id"].transform("size")))
        pr = pr[ok]
        y = winner_target(pr)
        rows.append({"モデル": name, "レース数": pr["race_id"].nunique(),
                     "LL/レース": log_loss_winner(pr["p"].to_numpy(), y),
                     "市場比LL": log_loss_winner(pr["p"].to_numpy(), y) - log_loss_winner(pr["p_mkt"].to_numpy(), y)})
    out("--- 予測精度 (市場比LL > 0 なら市場より当たる確率を出せている)")
    out(_fmt(pd.DataFrame(rows)))
    coefs = m1.attrs.get("coefs")
    if coefs is not None and len(coefs):
        out("--- M1 の係数 (期間ごと。調教評価の各列が安定して同じ符号なら、オッズに無い情報)")
        out(coefs.round(3).reset_index().rename(columns={"index": "学習終了"}).to_string(index=False))

    for name, pr in models.items():
        if pr.empty:
            continue
        out(f"\n=== {name}")
        if payouts is not None and len(payouts):
            pt = pattern_rows(pr, payouts)
            out("8 通りの買い方 (全レース、指数1位基準)")
            out(_fmt(pattern_table(pt)))
            tot = pt.groupby("race_id")[["stake", "ret"]].sum()
            out(f"  8通り全部: 投資 {int(tot['stake'].sum()):,} 円 / 払戻 {int(tot['ret'].sum()):,} 円 / "
                f"回収率 {tot['ret'].sum() / tot['stake'].sum():.3f}")
        out("指数1位の単勝を、期待値が下限以上のレースだけ買った場合")
        out(_fmt(threshold_table(rank1_rows(pr))))
    return "\n".join(L)
