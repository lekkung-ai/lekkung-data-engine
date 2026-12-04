"""ความสดของรายงาน ก.ล.ต. 59-2 / 246-2 (stockdesk data/history/<วัน>/r59.json, r246.json)

ตั้งแต่ 2026-12-04 เขียนโดย stockdesk scripts/save_sec_from_news.py (news-fetch.yml) จากสรุปของ ก.ล.ต. ที่
RYT9 / ข่าว SET ลงเช้าวันทำการถัดไป → ข้อมูลของวันทำการ D มาเช้า D+1 (sec_due_date) · ก่อนหน้านั้น
save_sec_reports.py ดึงจาก market.sec.or.th (403 ตั้งแต่ 2026-11-11)

แต่ละวันมี 3 สถานะ:
  - ดึงสำเร็จ มีรายการ       → ไฟล์มี rows จริง
  - ดึงสำเร็จ ไม่มีรายการ     → ไฟล์มี rows: [] + fetched_ok: true (หรือแถว "ไม่พบข้อมูล" แบบเก่า)
  - ดึงไม่สำเร็จ             → ไม่มีไฟล์ของวันนั้นเลย
ใช้ใน health_check H15: ไม่มีรายการใหม่เกิน SEC_MAX_TRADING_DAYS วันทำการ (นับด้วย set_holidays) → WARN
2026-11-11..2026-12-03 ก.ล.ต. ตอบ 403 ทุกรอบ แต่สคริปต์กลืน error → job เขียว ไม่มีใครรู้ 17 วันทำการ
"""
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

from tools.core.set_holidays import is_trading_day, previous_trading_day

SEC_MAX_TRADING_DAYS = 3
SEC_DUE_MINUTE = 10 * 60  # 10:00 ICT: สรุปของวันทำการก่อนหน้าควรมาแล้ว (RYT9 ~07:40, SET ~07:00)
EMPTY_MARK = "ไม่พบข้อมูล"


def has_real_rows(snap: Any) -> bool:
    """มีอย่างน้อย 1 แถวที่ไม่ใช่แถว 'ไม่พบข้อมูล' (ตรงกับ hasRealRows ใน stockdesk lib/secLatest.ts)"""
    rows = snap.get("rows") if isinstance(snap, dict) else None
    if not isinstance(rows, list):
        return False
    return any(isinstance(r, dict) and r and EMPTY_MARK not in r.values() for r in rows)


def trading_days_after(d: date, ref: date) -> int:
    """จำนวนวันทำการ SET ใน (d, ref] — 0 ถ้า d >= ref"""
    n, cur = 0, d + timedelta(days=1)
    while cur <= ref:
        n += is_trading_day(cur)
        cur += timedelta(days=1)
    return n


def sec_due_date(now_bkk: datetime) -> date:
    """วันรายงานใหม่สุดที่ควรมีแล้ว (ตรงกับ secDueDate ใน stockdesk lib/secLatest.ts): วันทำการล่าสุด T ที่ผ่าน
    10:00 แล้ว (วันนี้ถ้าเป็นวันทำการและเลย 10:00) → ควรมีถึงวันทำการก่อน T"""
    today = now_bkk.date()
    t = today if is_trading_day(today) and now_bkk.hour * 60 + now_bkk.minute >= SEC_DUE_MINUTE \
        else previous_trading_day(today)
    return previous_trading_day(t)


def sec_status(snaps: Dict[str, Any], ref: date) -> Dict[str, Optional[object]]:
    """snaps = {'YYYY-MM-DD': payload ที่อ่านได้ (อ่านไม่ได้ = None)} ของไฟล์เดียว (r59 หรือ r246)
    คืน latest_rows (วันล่าสุดที่มีรายการ), latest_fetch (วันล่าสุดที่ดึงสำเร็จ ไม่ว่ามีรายการหรือไม่),
    age (วันทำการหลัง latest_rows ถึง ref), stale (age > SEC_MAX_TRADING_DAYS)"""
    days = sorted(snaps, reverse=True)  # a day newer than ref (landed early) just means age 0
    latest_rows = next((d for d in days if has_real_rows(snaps[d])), None)
    latest_fetch = next((d for d in days if isinstance(snaps[d], dict)
                         and (has_real_rows(snaps[d]) or snaps[d].get("fetched_ok") or isinstance(snaps[d].get("rows"), list))), None)
    age = trading_days_after(date.fromisoformat(latest_rows), ref) if latest_rows else None
    return {"latest_rows": latest_rows, "latest_fetch": latest_fetch, "age": age,
            "stale": age is None or age > SEC_MAX_TRADING_DAYS}
