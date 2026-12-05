"""
price_gaps.py — หา "รูกลางไฟล์" ของราคาหุ้นรายตัวจาก Yahoo (2_download_history.py เรียกทุกรอบ)

ที่มา: BANPU.BK บน Yahoo มีแท่งรายวันถึง 2026-08-11 แล้วหายไป ทั้งที่ซื้อขายปกติ (TradingView ครบ 85 วัน) —
2_download_history ทำ dropna(Close) แล้วเขียนไฟล์ต่อเงียบ ๆ · ไม่มีตัวกันเดิมตัวไหนจับหุ้นตัวเดียวที่มีรู:
  - missing_data_days (H11) จับเฉพาะวันที่ "แถวสำเนา" ≥ 10% ของทั้งตลาด
  - ตัวกรองไฟล์ค้าง ดูแค่แท่งล่าสุด
  - Bar_Count ใน market_stage = จำนวนวันใน stage ไม่ใช่จำนวนแท่ง

กติกา (ค่าตั้งใน config.PRICE_GAP_*):
  - วันทำการ = วันที่ของ SET_INDEX.csv (TradingView ไม่มีแท่งวันหยุด) · ดูย้อนหลัง PRICE_GAP_WINDOW_DAYS วัน
  - นับเฉพาะหุ้นที่แท่งล่าสุด "สด" (ช้ากว่า SET_INDEX ไม่เกิน PRICE_GAP_FRESH_LAG_DAYS วันทำการ) — ตัวที่ค้างกว่านั้น
    อยู่ใน stale_tickers (ไม่เช็ค · ตัวกรองไฟล์ค้างของ scanner จัดการตามเดิม)
  - IPO / เพิ่งเข้าตลาด: นับเฉพาะวันตั้งแต่แถวแรกที่มีข้อมูล
  - วันที่ไม่มีแถว ≥ PRICE_GAP_MARKET_WIDE_SHARE ของหุ้นที่สด = ข้อมูลหายทั้งตลาด (เช่น 2026-05-26 190 ตัว) → ไม่นับ
    เป็นรูของหุ้นรายตัว (เติมทีละตัวไม่ได้อยู่แล้ว) แต่รายงานใน market_wide_missing_days
  - ขาด ≥ PRICE_GAP_MIN_MISSING_DAYS วัน = มีรู

ไฟล์ผลลัพธ์ RESULTS_DIR/price_gaps.json (เขียนทุกรอบ ว่างก็เขียน · health_check H16 อ่าน) — โครงสร้างดู build_payload
"""
import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import pandas as pd

BANGKOK_TZ = timezone(timedelta(hours=7))
MAX_DATES_LISTED = 30  # วันที่ขาดที่เขียนลงไฟล์ต่อหุ้น (เกินนี้เขียนแค่ 30 วันล่าสุด · missing_days ยังเป็นจำนวนจริง)

# ชนิดของรู (items[].type)
YAHOO_MISSING = "yahoo_missing"  # TradingView มีแท่ง Volume > 0 ในวันที่ Yahoo ขาด → ใช้ TradingView ทั้งไฟล์
NO_TRADING = "no_trading"        # TradingView ก็ไม่มีแท่ง / Volume 0 → ไม่ได้ซื้อขาย / พักการซื้อขาย · คง Yahoo
UNCHECKED = "unchecked"          # ยังไม่ได้เช็ค TradingView (ดึงไม่ได้ / เกิน cap)
FORCED = "forced"                # อยู่ในรายชื่อบังคับ (config) แต่ detector ไม่เจอรู


@dataclass
class GapScan:
    window: List[date] = field(default_factory=list)          # วันทำการที่ตรวจ (เก่า → ใหม่)
    gaps: Dict[str, List[date]] = field(default_factory=dict)  # ticker -> วันที่ขาด
    stale: Dict[str, date] = field(default_factory=dict)       # ticker -> แท่งล่าสุด (ไม่สด · ไม่เช็ค)
    market_wide: Dict[date, Tuple[int, int]] = field(default_factory=dict)  # วัน -> (หุ้นที่ไม่มีแถว, หุ้นที่สด)
    checked: int = 0


def _dates(df: pd.DataFrame) -> set:
    return {ts.date() for ts in pd.DatetimeIndex(df.index)}


def detect_gaps(frames: Mapping[str, pd.DataFrame], index_days: Iterable[date], *, window: int,
                min_missing: int, fresh_lag: int, wide_share: float) -> GapScan:
    """frames: ticker -> OHLCV (index = วันที่) · index_days: วันที่ของ SET_INDEX.csv
    ไม่มี SET_INDEX → ไม่ตรวจอะไร (คืน GapScan ว่าง — ผู้เรียกบันทึกว่าไม่ได้ตรวจ)"""
    idx = sorted(set(index_days))
    if not idx:
        return GapScan()
    win = idx[-window:]
    fresh_from = idx[-1 - fresh_lag] if len(idx) > fresh_lag else idx[0]
    scan = GapScan(window=win)
    have: Dict[str, Tuple[set, date]] = {}
    for t, df in frames.items():
        if df is None or df.empty:
            continue
        ds = _dates(df)
        last = max(ds)
        if last < fresh_from:
            scan.stale[t] = last
            continue
        have[t] = (ds, min(ds))
    scan.checked = len(have)
    for d in win:
        listed = [ds for ds, first in have.values() if first <= d]
        absent = sum(1 for ds in listed if d not in ds)
        if listed and absent and absent >= wide_share * len(listed):
            scan.market_wide[d] = (absent, len(listed))
    for t, (ds, first) in have.items():
        miss = [d for d in win if d >= first and d not in ds and d not in scan.market_wide]
        if len(miss) >= min_missing:
            scan.gaps[t] = miss
    return scan


def build_payload(scan: GapScan, items: List[Dict[str, Any]], *, settings: Dict[str, Any],
                  reference_date: Optional[date], over_cap: bool = False, tv_fetch_count: int = 0,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """items: [{ticker, type, forced, missing_days, missing_dates, tv_traded_days, source_used, refill, note}]"""
    now = now or datetime.now(BANGKOK_TZ)
    items = sorted(items, key=lambda x: x["ticker"])
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "reference_date": str(reference_date) if reference_date else None,
        "window_start": str(scan.window[0]) if scan.window else None,
        **settings,
        "checked_count": scan.checked,
        "stale_count": len(scan.stale),
        "stale_tickers": {t: str(d) for t, d in sorted(scan.stale.items())},
        "market_wide_missing_days": [{"date": str(d), "absent": a, "rows": n}
                                     for d, (a, n) in sorted(scan.market_wide.items())],
        "gap_count": len(scan.gaps),
        "yahoo_missing_count": sum(1 for x in items if x["type"] == YAHOO_MISSING),
        "refill_failed_count": sum(1 for x in items if x.get("refill") == "failed"),
        "over_cap": bool(over_cap),
        "tv_fetch_count": int(tv_fetch_count),
        "items": items,
    }


def gap_item(ticker: str, missing: List[date], *, type_: str, forced: bool = False, tv_traded_days: Optional[int] = None,
             source_used: str = "yahoo", refill: str = "not_needed", note: str = "") -> Dict[str, Any]:
    return {
        "ticker": ticker,
        "type": type_,
        "forced": forced,
        "missing_days": len(missing),
        "missing_dates": [str(d) for d in missing[-MAX_DATES_LISTED:]],
        "tv_traded_days": tv_traded_days,
        "source_used": source_used,
        "refill": refill,
        "note": note,
    }


def write_json(path: Path, payload: Dict[str, Any]) -> None:
    """atomic (tmp + os.replace) · allow_nan=False — H5 ห้าม NaN"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
