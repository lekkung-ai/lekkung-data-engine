"""Market Stage — สูตรชุดเดียว (scan_pine_stages.py · scan_stage_all.py ใช้ร่วมกัน)

Stage ดิบ = ราคาปิดเทียบ EMA15 / EMA50 / EMA200 แบบ TradingView (indicators.tv_ema) ของแท่งนั้นแท่งเดียว
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.append(str(Path(__file__).resolve().parents[2]))
from tools.core.indicators import tv_ema  # noqa: E402

UNKNOWN = "UNKNOWN"


def get_stage(p, e15, e50, e200) -> str:
    if pd.isna(e200) or pd.isna(p) or pd.isna(e50):
        return UNKNOWN
    if p > e50 and p < e200 and e50 < e200:
        return "Recovery"
    if p > e50 and p > e200 and e50 < e200:
        return "Accumulation"
    if p > e50 and p > e200 and e50 > e200:
        if p > e15 and e15 > e50:
            return "S.Bull"
        return "Bull"
    if p < e50 and p > e200 and e50 > e200:
        return "Warning"
    if p < e50 and p < e200 and e50 > e200:
        return "Distribution"
    if p < e50 and p < e200 and e50 < e200:
        return "Bear"
    return UNKNOWN


def emas(close: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    return tv_ema(close, 15), tv_ema(close, 50), tv_ema(close, 200)
