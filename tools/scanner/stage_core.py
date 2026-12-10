"""Market Stage — สูตรชุดเดียว (scan_pine_stages.py · scan_stage_all.py · stage_confirm_history.py ใช้ร่วมกัน)

Stage ดิบ = ราคาปิดเทียบ EMA15 / EMA50 / EMA200 แบบ TradingView (indicators.tv_ema) ของแท่งนั้นแท่งเดียว
Stage ยืนยัน (แบบ D · ผู้ใช้ตัดสิน 2026-12-10 จากรายงาน stockdesk scratch/stage-confirm_2026-12-09):
  - เข้า Accumulation / Bull / S.Bull → Stage ดิบต้องอยู่ในกลุ่มนั้นติดกัน CONFIRM_UP_DAYS วันทำการจึงยืนยัน
    ระหว่างรอ คง Stage ที่ยืนยันเดิม + Stage_Pending / Stage_Pending_Days
  - ตกเป็น Warning / Distribution / Bear → เปลี่ยนทันที
  - เข้า Recovery → ตามทิศ: มาจาก Warning / Distribution / Bear (ขึ้น) = รอ · มาจาก Accumulation / Bull / S.Bull (ลง) = ทันที
  - สลับในกลุ่มเดียวกัน (Bull ↔ S.Bull · Warning ↔ Distribution) = ทันที · IPO / UNKNOWN ไม่มีทิศ = ทันที
  - ขึ้นแล้วกลับก่อนครบ = ไม่ยืนยัน (การนับเริ่มใหม่)
  - จำนวนวันใน Stage ยืนยัน (Bar_Count_Confirmed) นับตั้งแต่วันที่ Stage ดิบนั้นเริ่ม (ยืนยันวันนี้ = 3)
    รวมวันที่กำลังรอ Stage ใหม่ (Stage ยืนยันเดิมยังแสดงอยู่) · Bull นับวัน S.Bull รวมด้วย (กติกาเดียวกับ Bar_Count เดิม)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.append(str(Path(__file__).resolve().parents[2]))
from tools.core.indicators import tv_ema  # noqa: E402

UNKNOWN = "UNKNOWN"
CONFIRM_UP_DAYS = 3
# Stage ดิบย้อนหลังกี่แท่งที่ใช้ไล่หา Stage ยืนยันของวันล่าสุด (ไม่ต้องพึ่งไฟล์เมื่อวาน)
CONFIRM_LOOKBACK = 252

UP_STAGES = ("Bull", "S.Bull")
WEAK_STAGES = ("Warning", "Distribution")
WAIT_TARGETS = ("Accumulation", "Bull", "S.Bull")
IMMEDIATE_TARGETS = ("Warning", "Distribution", "Bear")
# ลำดับจากดีไปแย่ (ตรงกับ _Rank ของ scan_pine_stages) — ใช้ตัดสินทิศของการเข้า Recovery
STAGE_RANK = {"S.Bull": 1, "Bull": 2, "Accumulation": 3, "Recovery": 4, "Warning": 5, "Distribution": 6, "Bear": 7}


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


def raw_stages(close: pd.Series, e15: pd.Series, e50: pd.Series, e200: pd.Series, last_n: int) -> list[str | None]:
    """Stage ดิบของ last_n แท่งสุดท้าย (เก่า → ใหม่) · แท่งที่ EMA200 ยังไม่มี = None"""
    n = len(close)
    out: list[str | None] = []
    for i in range(max(0, n - last_n), n):
        if pd.isna(e200.iloc[i]):
            out.append(None)
            continue
        out.append(get_stage(close.iloc[i], e15.iloc[i], e50.iloc[i], e200.iloc[i]))
    return out


def family(stage: str | None) -> str | None:
    if stage is None:
        return None
    if stage in UP_STAGES:
        return "UP"
    if stage in WEAK_STAGES:
        return "WEAK"
    return stage


def needs_wait(confirmed: str | None, target: str) -> bool:
    """ต้องรอ CONFIRM_UP_DAYS วันก่อนเปลี่ยนจาก confirmed → target ไหม (ตารางทิศอยู่ในรายงาน)"""
    if confirmed is None or confirmed not in STAGE_RANK or target not in STAGE_RANK:
        return False
    if family(confirmed) == family(target):
        return False
    if target in WAIT_TARGETS:
        return True
    if target == "Recovery":
        return STAGE_RANK[confirmed] > STAGE_RANK["Recovery"]
    return False


def confirm_sequence(raw: list[str | None]) -> list[dict | None]:
    """ไล่ Stage ดิบรายวัน (เก่า → ใหม่) → ต่อวัน: {Stage_Confirmed, Stage_Pending, Stage_Pending_Days,
    Bar_Count_Confirmed} · วันที่ดิบเป็น None (ไม่มีข้อมูล) = None และไม่ตัดการนับ"""
    out: list[dict | None] = []
    conf: str | None = None
    exact_days = fam_days = 0
    pend_fam: str | None = None
    pend_days = 0
    pend_stage: str | None = None
    for s in raw:
        if s is None:
            out.append(None)
            continue
        if conf is None:
            conf, exact_days, fam_days = s, 1, 1
            pend_fam = None
        elif s == conf:
            exact_days += 1
            fam_days += 1
            pend_fam = None
        elif family(s) == family(conf) and conf in STAGE_RANK:
            fam_days += 1
            exact_days = 1
            conf = s
            pend_fam = None
        elif not needs_wait(conf, s):
            conf, exact_days, fam_days = s, 1, 1
            pend_fam = None
        else:
            f = family(s)
            pend_days = pend_days + 1 if pend_fam == f else 1
            pend_fam, pend_stage = f, s
            if pend_days >= CONFIRM_UP_DAYS:
                conf, exact_days, fam_days = s, pend_days, pend_days
                pend_fam = None
            else:  # ยังรอ → Stage ยืนยันเดิมยังแสดงอยู่ นับวันต่อ
                exact_days += 1
                fam_days += 1
        pending = pend_fam is not None
        out.append({
            "Stage_Confirmed": conf,
            "Stage_Pending": pend_stage if pending else None,
            "Stage_Pending_Days": pend_days if pending else None,
            "Bar_Count_Confirmed": fam_days if conf == "Bull" else exact_days,
        })
    return out


def confirmed_today(raw: list[str | None]) -> dict:
    """ผลยืนยันของวันสุดท้าย · ไม่มีข้อมูลเลย = ค่าว่าง (ไม่ล้ม)"""
    seq = confirm_sequence(raw)
    last = next((x for x in reversed(seq) if x is not None), None)
    return last or {"Stage_Confirmed": None, "Stage_Pending": None, "Stage_Pending_Days": None,
                    "Bar_Count_Confirmed": None}


def stage_with_confirm(close: pd.Series, min_bars: int, ipo_stage: str, unknown_label: str = UNKNOWN) -> dict:
    """Stage ดิบ + ยืนยันของแท่งล่าสุด
    min_bars: ประวัติสั้นกว่านี้ = ipo_stage (scan_pine_stages 200 · scan_stage_all 201 — คงของเดิมแต่ละไฟล์)
    unknown_label: ชื่อ Stage ที่ไม่เข้าเงื่อนไข (scan_pine_stages "UNKNOWN" · scan_stage_all "Unknown")"""
    e15, e50, e200 = emas(close)
    last = len(close) - 1
    stage = get_stage(close.iloc[last], e15.iloc[last], e50.iloc[last], e200.iloc[last])
    if len(close) < min_bars:
        return {"Stage": ipo_stage, "Stage_Confirmed": ipo_stage, "Stage_Pending": None,
                "Stage_Pending_Days": None, "Bar_Count_Confirmed": None, "_emas": (e15, e50, e200)}
    raw = raw_stages(close, e15, e50, e200, CONFIRM_LOOKBACK)
    c = confirmed_today(raw)
    rename = (lambda x: unknown_label if x == UNKNOWN else x)
    return {"Stage": rename(stage), "Stage_Confirmed": rename(c["Stage_Confirmed"]) if c["Stage_Confirmed"] else rename(stage),
            "Stage_Pending": c["Stage_Pending"], "Stage_Pending_Days": c["Stage_Pending_Days"],
            "Bar_Count_Confirmed": c["Bar_Count_Confirmed"], "_emas": (e15, e50, e200)}
