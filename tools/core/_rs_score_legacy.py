"""สูตร RS เดิมของ data_engine (สำเนาคำต่อคำจาก tools/core/rs_score.py ก่อนขั้น 3 ของ pilot core)

ใช้เป็นตัวสำรองช่วงเปลี่ยนผ่านเท่านั้น: rs_score.py ใช้ไฟล์นี้เมื่อ import lekkung_core ไม่ได้
(health_check H19 จะ FAIL ให้เห็น) · ห้ามแก้ไฟล์นี้ · ลบพร้อม fallback ใน rs_score.py หลังใช้ core
ครบ 30 วันทำการโดยไม่มี H19 FAIL (PR แยก)
"""
from typing import Optional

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
    """RS_Rating 1-99 (Int64) จาก RS_Raw · กองทุน/REIT ไม่ร่วมจัดอันดับ (= <NA>)"""
    # IBD-style 1-99 percentile rank. rank(pct=True) tops out at exactly 1.0
    # for the single highest-ranked stock, which would land on 100 — clip it
    # back down to 99 so the whole scale stays 1-99.
    raw_rating = raw[~is_fund].rank(pct=True) * 99 + 1
    return raw_rating.round().clip(upper=99).astype("Int64").reindex(raw.index)
