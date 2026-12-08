"""
set_holidays.py — วันหยุดทำการของ SET ที่ "ประกาศไว้ล่วงหน้า" ใช้แยกว่า NON_TRADING_DAY วันจันทร์–ศุกร์
เป็นวันหยุดจริง หรืออาจเป็นแหล่งข้อมูลล่ม (run_all.py ตัดสินจากข้อมูลล่าสุดอย่างเดียว ถ้า Yahoo + TradingView
ล่มพร้อมกัน ก็ดูเหมือนตลาดปิด แล้วข้ามทั้งรอบแบบ job เขียว)

daily-scan ใช้เพื่อ "เตือน" เท่านั้น — ไม่ใช้ตัดสินว่าตลาดเปิดไหม (นั่นคือ trading_calendar.is_non_trading_day)
earnings-evening.yml / iaa-research-morning.yml (holiday_gate) ใช้ข้ามรอบในวันหยุด — สองรอบนั้นไม่มีข้อมูลราคาให้ดู

ที่มา 2026: SET Calendar 2026 (media.set.or.th/set/Documents/2025/Nov/SET-Calendar-2026-EN.pdf) +
วันหยุดพิเศษที่ประกาศภายหลัง (ยืนยันจาก SET_INDEX ไม่มีแท่งวันนั้น) ระบุไว้ใน SPECIAL
2026-12-08: เอา 13 พ.ค. (พืชมงคล) กับ 30 ก.ค. (เข้าพรรษา) ออก — วันหยุดราชการ ไม่ใช่วันหยุด SET
(SET_INDEX มีแท่งจริงทั้ง 2 วัน + ข่าวสรุปตลาดวันนั้นตรงกัน)
ที่มา 2027: SET Calendar 2027 (media.set.or.th/set/Documents/2026/Nov/SET-Calendar-2027-EN.pdf ·
www.set.or.th/en/about/event-calendar/holiday?year=2027) · วันที่ตกเสาร์–อาทิตย์ไม่ใส่ ใส่วันชดเชยตามที่ SET ระบุ
stockdesk lib/setHolidays.ts กับ group-rotation config/holidays.yaml ต้องตรงกับไฟล์นี้ (health_check H17 เทียบกับ .ts)
ต้องเพิ่มรายการของปีถัดไปเองเมื่อ SET ออกปฏิทิน — ปีที่ไม่มีในรายการจะเตือนทุกวันทำการที่ข้ามรอบ
(ดีกว่าเงียบ) และข้อความบอกว่ายังไม่มีรายการปีนั้น
"""

from datetime import date, timedelta
from typing import Dict, FrozenSet, Optional, Tuple

_HOLIDAYS: Dict[int, FrozenSet[date]] = {
    2026: frozenset(
        date(2026, m, d)
        for m, d in [
            (1, 1),    # วันขึ้นปีใหม่
            (1, 2),    # วันหยุดพิเศษเพิ่มเติม
            (3, 3),    # วันมาฆบูชา
            (4, 6),    # วันจักรี
            (4, 13), (4, 14), (4, 15),  # สงกรานต์
            (5, 1),    # วันแรงงานแห่งชาติ
            (5, 4),    # วันฉัตรมงคล
            # (5, 13) วันพืชมงคล ไม่ใช่วันหยุด SET — SET เปิด · หยุดแค่ราชการ (SET_INDEX ปิด 1,517.26 +33.70)
            (6, 1),    # ชดเชยวันวิสาขบูชา (31 พ.ค. ตรงวันอาทิตย์)
            (6, 3),    # วันเฉลิมพระชนมพรรษาสมเด็จพระราชินีสุทิดา
            (7, 28),   # วันเฉลิมพระชนมพรรษา ร.10
            (7, 29),   # วันอาสาฬหบูชา
            # (7, 30) วันเข้าพรรษา ไม่ใช่วันหยุด SET — SET เปิด · หยุดแค่ราชการ (SET_INDEX ปิด 1,598.11 −26.36)
            (8, 12),   # วันเฉลิมพระชนมพรรษาสมเด็จพระพันปีหลวง / วันแม่
            (10, 13),  # วันคล้ายวันสวรรคต ร.9
            (10, 23),  # วันปิยมหาราช
            (12, 7),   # ชดเชยวันคล้ายวันพระบรมราชสมภพ ร.9 (5 ธ.ค. ตรงวันเสาร์)
            (12, 10),  # วันรัฐธรรมนูญ
            (12, 31),  # วันสิ้นปี
        ]
    ),
    2027: frozenset(
        date(2027, m, d)
        for m, d in [
            (1, 1),    # วันขึ้นปีใหม่
            (2, 22),   # ชดเชยวันมาฆบูชา (21 ก.พ. ตรงวันอาทิตย์)
            (4, 6),    # วันจักรี
            (4, 13), (4, 14), (4, 15),  # สงกรานต์
            (5, 3),    # ชดเชยวันแรงงานแห่งชาติ (1 พ.ค. ตรงวันเสาร์)
            (5, 4),    # วันฉัตรมงคล
            (5, 20),   # วันวิสาขบูชา
            (6, 3),    # วันเฉลิมพระชนมพรรษาสมเด็จพระราชินีสุทิดา
            (7, 19),   # ชดเชยวันอาสาฬหบูชา (18 ก.ค. ตรงวันอาทิตย์)
            (7, 28),   # วันเฉลิมพระชนมพรรษา ร.10
            (8, 12),   # วันเฉลิมพระชนมพรรษาสมเด็จพระพันปีหลวง / วันแม่
            (10, 13),  # วันคล้ายวันสวรรคต ร.9
            (10, 25),  # ชดเชยวันปิยมหาราช (23 ต.ค. ตรงวันเสาร์)
            (12, 6),   # ชดเชยวันคล้ายวันพระบรมราชสมภพ ร.9 (5 ธ.ค. ตรงวันอาทิตย์)
            (12, 10),  # วันรัฐธรรมนูญ
            (12, 31),  # วันสิ้นปี
        ]
    ),
}

# วันหยุดพิเศษที่ประกาศหลังปฏิทินออก — ใส่เหตุผล/หลักฐานไว้ตรงนี้
SPECIAL: Dict[date, str] = {
    date(2026, 10, 16): "SET ปิดทำการ (SET_INDEX ไม่มีแท่ง · daily-scan 2026-10-16 ข้ามรอบเป็น NON_TRADING_DAY)",
    date(2026, 12, 16): "SET ปิดทำการพิเศษ (ตลท. แจ้ง 20 พ.ย. 69: SET/mai/TFEX/LiVEx หยุด · พระราชพิธีถวายพระเพลิงพระบรมศพ สมเด็จพระพันปีหลวง · ก.ล.ต. ให้บริษัทหลักทรัพย์หยุดด้วย)",
}


def is_set_holiday(d: date) -> bool:
    return d in _HOLIDAYS.get(d.year, frozenset()) or d in SPECIAL


def is_trading_day(d: date) -> bool:
    """วันจันทร์–ศุกร์ที่ไม่อยู่ในรายการวันหยุด SET (ปีที่ยังไม่มีรายการ = กรองแค่เสาร์–อาทิตย์)"""
    return d.weekday() < 5 and not is_set_holiday(d)


def previous_trading_day(d: date) -> date:
    """วันทำการ SET ก่อนหน้า d (ไม่รวม d) — ข้ามเสาร์–อาทิตย์ + วันหยุดในรายการ"""
    p = d - timedelta(days=1)
    while not is_trading_day(p):
        p -= timedelta(days=1)
    return p


def has_calendar(year: int) -> bool:
    return year in _HOLIDAYS


def holiday_gate(today: date) -> Tuple[bool, str]:
    """ขั้นเช็ควันหยุดของ workflow ที่ไม่มีข้อมูลราคาให้ดู (iaa-research-morning.yml) → (skip, ข้อความ 1 บรรทัด)
    today = วันที่ตามเวลาไทยแล้ว · เสาร์–อาทิตย์ หรือวันหยุด SET ในรายการ → skip
    ปีที่ยังไม่มีรายการ → ไม่ skip วันจันทร์–ศุกร์ (ข้อความบอกไว้ · workflow เตือนแยก)"""
    if today.weekday() >= 5:
        day = "เสาร์" if today.weekday() == 5 else "อาทิตย์"
        return True, f"{today}: วัน{day} ตลาดปิด - ข้ามทั้งรอบ"
    if is_set_holiday(today):
        why = SPECIAL.get(today, "วันหยุด SET ตามปฏิทิน")
        return True, f"{today}: วันหยุด SET ({why}) - ข้ามทั้งรอบ"
    if not has_calendar(today.year):
        return False, f"{today}: ยังไม่มีรายการวันหยุดปี {today.year} ใน tools/core/set_holidays.py - รันทุกวันจันทร์–ศุกร์"
    return False, f"{today}: วันทำการ SET - รันตามปกติ"


def non_trading_warning(today: date) -> Optional[str]:
    """ข้อความเตือนเมื่อ NON_TRADING_DAY ตรงกับวันจันทร์–ศุกร์ที่ไม่อยู่ในรายการวันหยุด SET · ไม่ต้องเตือน → None"""
    if today.weekday() >= 5 or is_set_holiday(today):
        return None
    note = "" if has_calendar(today.year) else f" (ยังไม่มีรายการวันหยุดปี {today.year} ใน tools/core/set_holidays.py)"
    return (f"NON_TRADING_DAY ในวัน{['จันทร์', 'อังคาร', 'พุธ', 'พฤหัสบดี', 'ศุกร์'][today.weekday()]}ที่ {today.isoformat()} "
            f"ซึ่งไม่อยู่ในรายการวันหยุด SET — อาจเป็นแหล่งข้อมูลล่ม (Yahoo + TradingView) ไม่ใช่วันหยุด "
            f"ถ้าตลาดเปิดจริงให้รัน workflow ใหม่ (ถ้าเป็นวันหยุดพิเศษที่ประกาศภายหลัง ให้เพิ่มใน SPECIAL){note}")
