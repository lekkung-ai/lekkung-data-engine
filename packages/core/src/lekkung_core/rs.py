"""RS Rating (IBD-proxy) — สูตรเดียวของทุกระบบ

ย้ายจาก lekkung-data-engine แบบคำต่อคำ (core-v0.1.0 = ย้ายสูตร ไม่เปลี่ยนตัวเลข):
  rs_raw / rs_ratings      ← tools/core/rs_score.py
  rs_rating_history        ← tools/scanner/scan_rs7.py::rs_rating_history

IBD-proxy RS: 3/6/9/12-month returns weighted 0.4/0.2/0.2/0.2 (latest quarter counts double).
Stocks with less than the full 252 days still get scored on whichever of these periods actually
fit, as long as at least the 126-day period is available (below that, exclude entirely).

ห้ามแก้ลำดับการคำนวณ (renormalize น้ำหนัก, ลำดับการบวกตาม PERIODS, rank(pct=True)*99+1,
round().clip(upper=99), Int64) โดยไม่รัน golden test (tests/test_rs_golden.py) ก่อน
"""
from __future__ import annotations

from typing import Iterable, Optional

import numpy as np
import pandas as pd

PERIODS = [63, 126, 189, 252]
WEIGHTS = [0.4, 0.2, 0.2, 0.2]
MIN_DAYS = 126


def rs_raw(series: pd.Series) -> Optional[float]:
    """RS_Raw ของแท่งสุดท้ายใน series (นับแท่งของหุ้นเอง) · None = ประวัติไม่พอ"""
    n = len(series)
    if n < MIN_DAYS:
        return None

    current_close = float(series.iloc[-1])

    # Use whichever lookback periods actually fit in the available
    # history, renormalizing the remaining weights so they still sum
    # to 1.0 — keeps RS_raw a fair weighted average regardless of how
    # many periods a newer listing can supply.
    weighted_sum = 0.0
    weight_total = 0.0
    for period, weight in zip(PERIODS, WEIGHTS):
        if n < period:
            continue
        c_ago = float(series.iloc[-period])
        r = (current_close - c_ago) / c_ago
        weighted_sum += r * weight
        weight_total += weight

    if weight_total == 0:
        return None
    return weighted_sum / weight_total


def rs_ratings(raw: pd.Series, is_fund: pd.Series) -> pd.Series:
    """RS_Rating 1-99 (Int64) จาก RS_Raw · ตัวที่ is_fund = True (กองทุน/REIT) ไม่ร่วมจัดอันดับ (= <NA>)"""
    # IBD-style 1-99 percentile rank. rank(pct=True) tops out at exactly 1.0
    # for the single highest-ranked stock, which would land on 100 — clip it
    # back down to 99 so the whole scale stays 1-99.
    raw_rating = raw[~is_fund].rank(pct=True) * 99 + 1
    return raw_rating.round().clip(upper=99).astype("Int64").reindex(raw.index)


def rs_rating_history(closes: dict[str, pd.Series], funds: set, dates) -> pd.DataFrame:
    """RS Rating ของทุกวันใน dates — rs_raw + rs_ratings บน series ที่ตัดถึงวันนั้น

    closes: {ticker: Close series ที่ index เป็นวันที่ เรียงเก่า→ใหม่} · funds: ticker ตัวใหญ่ที่ไม่จัดอันดับ
    ผล: DataFrame index = dates, columns = ticker
    """
    tickers = list(closes)
    is_fund = pd.Series([t.upper() in funds for t in tickers], index=tickers)
    out = {}
    cut = {t: s.index.to_numpy() for t, s in closes.items()}
    for d in dates:
        raw = {}
        d64 = np.datetime64(d)
        for t in tickers:
            n = int(np.searchsorted(cut[t], d64, side="right"))
            if n:
                r = rs_raw(closes[t].iloc[:n])
                if r is not None:
                    raw[t] = r
        if raw:
            s = pd.Series(raw)
            out[d] = rs_ratings(s, is_fund.reindex(s.index))
    return pd.DataFrame(out).T.reindex(dates)


def group_rank(ratings: pd.Series, groups: dict[str, Iterable[str]], *,
               members_filter: Optional[set] = None, min_members: int = 2,
               agg: str = "median") -> pd.DataFrame:
    """อันดับกลุ่มจาก RS Rating ของสมาชิก (ใหม่ใน v0.1.0 · ไม่มี golden)

    ratings: RS_Rating ต่อ ticker (Int64/float, <NA> = ไม่จัดอันดับ)
    groups: {group_id: [ticker, ...]}
    members_filter: นับเฉพาะ ticker ในเซตนี้ (เช่น มูลค่าเฉลี่ย 20 วัน ≥ 2 ลบ.) · None = ทุกตัวที่มี RS
    ผล: index = group_id, คอลัมน์ n_rated, rs_agg (null ถ้า n_rated < min_members), rank (1 = ดีสุด),
        rank_pct (1–99 สูตรเดียวกับ rs_ratings)
    """
    if agg not in ("median", "mean"):
        raise ValueError(f"agg ต้องเป็น 'median' หรือ 'mean' ไม่ใช่ {agg!r}")
    r = pd.to_numeric(pd.Series(ratings), errors="coerce").dropna()
    rows = {}
    for gid, members in groups.items():
        vals = [float(r[t]) for t in members
                if t in r.index and (members_filter is None or t in members_filter)]
        n = len(vals)
        val = None
        if n >= min_members:
            val = float(np.median(vals)) if agg == "median" else float(np.mean(vals))
        rows[gid] = {"n_rated": n, "rs_agg": val}
    df = pd.DataFrame.from_dict(rows, orient="index", columns=["n_rated", "rs_agg"])
    df["n_rated"] = df["n_rated"].astype("int64")
    df["rs_agg"] = pd.to_numeric(df["rs_agg"], errors="coerce")
    valid = df["rs_agg"].dropna()
    df["rank"] = valid.rank(ascending=False, method="min").astype("Int64").reindex(df.index)
    df["rank_pct"] = rs_ratings(valid, pd.Series(False, index=valid.index)).reindex(df.index)
    return df
