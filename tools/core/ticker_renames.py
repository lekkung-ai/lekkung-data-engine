"""
ticker_renames.py — ราคาของหุ้นที่เพิ่งเปลี่ยนชื่อ (ชื่อใหม่ ← ชื่อเดิม) ตอน Yahoo ยังตามไม่ทัน

ที่มา: KOOL → CLV (sector_map เปลี่ยน 2026-12-09) · Yahoo ยังส่งแท่งใหม่ใต้ KOOL.BK ถึง 2026-12-15 แล้วค่อยย้าย
ประวัติทั้งหมดไป CLV.BK · ช่วงนั้น 2_download_history ดึง CLV.BK ไม่ได้ (หรือได้ไม่กี่แถว) และไม่มีไฟล์ CLV.csv เดิม
ใน cache → CLV ถูกตัดทั้งรอบ (ไม่มีไฟล์ = ไม่เข้า RS / scanner / combined) ซ้ำทุกวันโดยไม่มีข้อไหนเตือน
(THCOM → GST ค้าง 4 สัปดาห์แบบเดียวกัน)

กติกา (เปลี่ยนชื่ออย่างเดียว · บริษัทเดียวกัน · ราคาต่อกันได้ — ห้ามใช้กับควบรวม / ปรับโครงสร้าง เช่น BANPU / THREH):
  - รายการอยู่ใน data/scans/ticker_renames.json (เพิ่มเองตอนเปลี่ยนชื่อใน sector_map · ไม่เดาจากชื่อบริษัท)
  - ใช้เฉพาะเมื่อชื่อใหม่บน Yahoo ไม่มีข้อมูล หรือมีน้อยกว่า FULL_HISTORY_MIN_ROWS แถว (ปกติ = Yahoo ตามทันแล้ว ไม่แตะ)
  - ต่อกัน: แถวของชื่อเดิม "ก่อน" แถวแรกของชื่อใหม่ + แถวของชื่อใหม่ทั้งหมด (วันซ้ำ = ใช้ชื่อใหม่)
  - ผลยาวกว่าของเดิมเท่านั้นถึงใช้ · ไม่งั้นคงทางเดิม (ไม่เดา)
"""
import json
from pathlib import Path
from typing import Dict, Optional

import pandas as pd

RENAMES_FILE = Path(__file__).resolve().parents[2] / "data" / "scans" / "ticker_renames.json"


def load_renames(path: Path = RENAMES_FILE) -> Dict[str, str]:
    """ชื่อใหม่ → ชื่อเดิม (ตัวพิมพ์ใหญ่) · ไม่มีไฟล์ / อ่านไม่ได้ / รายการเสีย → {} (ไม่ทำให้ pipeline ล้ม)"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: Dict[str, str] = {}
    for row in data.get("renames") or []:
        if not isinstance(row, dict):
            continue
        new, old = str(row.get("new") or "").strip().upper(), str(row.get("old") or "").strip().upper()
        if new and old and new != old:
            out[new] = old
    return out


def needs_alias(new_df: Optional[pd.DataFrame], full_min_rows: int) -> bool:
    """ชื่อใหม่บน Yahoo ไม่มีข้อมูล หรือสั้นกว่าเกณฑ์ประวัติเต็ม → ลองชื่อเดิม"""
    return new_df is None or new_df.empty or len(new_df) < full_min_rows


def stitch(old_df: Optional[pd.DataFrame], new_df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    """แถวชื่อเดิมก่อนวันแรกของชื่อใหม่ + แถวชื่อใหม่ · ไม่มีทั้งคู่ = None"""
    has_old = old_df is not None and not old_df.empty
    has_new = new_df is not None and not new_df.empty
    if not has_old:
        return new_df if has_new else None
    if not has_new:
        return old_df.sort_index()
    old_part = old_df[old_df.index < new_df.index.min()]
    return pd.concat([old_part, new_df]).sort_index()


def pick_with_alias(new_df: Optional[pd.DataFrame], old_df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    """ผลต่อกันถ้ายาวกว่าชื่อใหม่อย่างเดียว · ไม่งั้นคืน None (= คงทางเดิม)"""
    merged = stitch(old_df, new_df)
    base = 0 if new_df is None else len(new_df)
    if merged is None or len(merged) <= base:
        return None
    return merged
