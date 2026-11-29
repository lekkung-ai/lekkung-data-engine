"""เกณฑ์ของ rs7_bear_leaders.json (ป้าย "เคยเป็นผู้นำตอนตลาดลง" ในหน้า /sepa) — ที่เดียว · ผู้ใช้ตัดสิน 2026-11-29

ไม่อยู่ในไฟล์นี้ (ใช้ของเดิม ห้ามตั้งซ้ำ):
  ช่วงดัชนี A/B/C → rs7.json series[].phase (scan_rs7.index_features · ไม่มีไฟล์ → คำนวณจาก SET_INDEX.csv ด้วยฟังก์ชันเดียวกัน)
  รูปแบบ/สถานะรายวัน → rs7_hits.json (data/history) + rs7_hits_backfill.json (data/backfill)
  รวม 2 แหล่ง → report_card_events.merge_days (วันซ้ำ = ใช้ของจริงใน history)
  วันทำการ → tools/core/set_holidays.is_trading_day
"""

RULE_VERSION = "v1"
PHASE = "A"                   # ช่วง A ติดกันช่วงล่าสุดใน series (ตอนนี้อยู่ A = นับถึงวันนี้)
# ป้าย (badge): ติดแบบ 1/4/7 ≥ min_share ของวันทำการในช่วง → min_days = ceil(trading_days × min_share) อย่างน้อย 1
MIN_SHARE = 0.5
PATTERNS = [1, 4, 7]          # 1 Predictive · 4 Sore thumbs · 7 Failure reset — ทุกสถานะ ≥ 1 วันในช่วง
