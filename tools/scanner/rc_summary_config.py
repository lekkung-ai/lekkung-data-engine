"""rc_summary_config.py — กติกาตายตัวของประโยคสรุป + เกรดการ์ดคำถาม (Report Card แบบเหตุการณ์ · RS-7 / Martin Luk)

ทุกเกณฑ์อยู่ที่ไฟล์นี้ไฟล์เดียว · rc_summary.py อ่านค่าจากที่นี่ · หน้าเว็บแค่แสดง ไม่ตัดสินเอง
กลุ่มที่ small_sample (n < SMALL_SAMPLE ใน report_card_events) = ใช้ประกอบประโยคได้ แต่ต้องมีคำว่า "ตัวอย่างน้อย" และห้ามเป็นตัวชี้ขาดเกรด
"""

SMALL_TEXT = "ตัวอย่างน้อย"

# ── RS-7 ① สัญญาณซื้อชนะ SET ไหม (ผล 20 วัน เทียบ SET ช่วงเดียวกัน)
RS7_BEAT = {
    "good_excess_min": 1.0,      # ส่วนต่างเฉลี่ยเหนือ SET (จุด %) ≥ นี้ และ
    "good_beat_min": 55.0,       # % ของครั้งที่ชนะ SET ≥ นี้  → good
    "bad_excess_max": 0.0,       # ส่วนต่าง ≤ นี้ และ
    "bad_beat_max": 50.0,        # ชนะ SET < นี้ → bad · นอกนั้น ok
}
# ── RS-7 ② ใช้ได้ตอนตลาดแบบไหน (win% ผล 20 วัน ช่วง C เทียบช่วง A)
RS7_PHASE = {
    "good_win_min": 55.0,        # ทั้งสองช่วงชนะ ≥ นี้ → good
    "bad_win_max": 45.0,         # ทั้งสองช่วงชนะ < นี้ → bad
    "spread_mixed_min": 25.0,    # ช่วง C ชนะมากกว่าช่วง A ≥ นี้ (จุด %) → mixed (ได้ผลเฉพาะบางช่วง)
    "weak_phase_win_max": 40.0,  # ช่วง A ตัวอย่างน้อย แต่ชนะ ≤ นี้ และช่วง C ดี → mixed (ช่วง A ตัวอย่างน้อยไม่เคยทำให้เป็น bad/good)
}
# ── RS-7 ③ รายการเฝ้านำไปสู่จุดซื้อไหม (% ที่กลายเป็นจุดซื้อใน 20 วัน)
RS7_WATCH = {"good_min": 40.0, "bad_max": 25.0}     # ≥ good_min = good · < bad_max = bad · ระหว่างนั้น ok

# ── Luk ① เข้าได้จริงกี่ % ของสัญญาณ
LUK_TRIGGER = {"good_min": 40.0, "bad_max": 25.0}
# ── Luk ② เข้าแล้วได้ผลไหม (ถือครบ 10 วัน)
LUK_RESULT = {
    "good_avg_min": 2.0, "good_win_min": 55.0,   # r10 เฉลี่ย ≥ นี้ และชนะ ≥ นี้ → good
    "bad_avg_max": 0.0,                          # r10 เฉลี่ย < นี้ → bad · นอกนั้น ok
    "stopped_entry_day_high": 60.0,              # โดน stop วันเข้า ≥ นี้ % → ลดเกรดลง 1 ขั้น (good→ok, ok→mixed)
}
# ── Luk ③ ใช้ได้ตอน regime ไหน (r10 เฉลี่ย regime ดีสุด vs แย่สุด ที่ไม่ใช่ตัวอย่างน้อย)
LUK_REGIME = {
    "best_avg_min": 1.0,         # regime ดีสุด ≥ นี้ (%)
    "spread_mixed_min": 3.0,     # ห่างจากแย่สุด ≥ นี้ (จุด %) และแย่สุด < 0 → mixed
    # แย่สุด ≥ 0 → good (ทุก regime ไม่ขาดทุน) · ดีสุด < best_avg_min → bad · นอกนั้น ok
}

GRADE_LABEL = {"good": "ดี", "ok": "พอใช้", "bad": "ยังไม่ดี", "mixed": "ผลแยกกัน", "na": "ข้อมูลไม่พอ"}

# ป้ายช่วงตลาด — ชุดเดียวกับ stockdesk lib/rcNames.ts PHASE_NAME (B = มี FTD แล้วแต่ยังห่าง high)
PHASE_LABEL = {"A": "A ก่อนจุดต่ำ", "B": "B หลัง FTD", "C": "C ขาขึ้นยืนยัน", "neutral": "ไม่อยู่ช่วงไหน"}
# ป้ายเสริมของวัน neutral (rs7.json phase.note จาก scan_rs7.index_features) — ป้ายอย่างเดียว ช่วง/สถิติยังนับเป็น neutral
# ชุดเดียวกับ stockdesk lib/rcNames.ts PHASE_NOTE_INFO · รหัสที่ไม่รู้จัก → ใช้ป้าย neutral แบบเดิม
PHASE_NOTE_LABEL = {"WAIT_FTD": "รอ FTD"}
PHASE_NOTE_READ = {"WAIT_FTD": "เด้งจากจุดต่ำแล้วแต่ยังไม่มี FTD"}
# สถิติของวันที่มีป้ายนับเฉพาะจุดซื้อที่วันเข้ามีป้ายเดียวกัน (ไม่ยืมกลุ่ม neutral)
PHASE_NOTE_LABEL_AT = {"WAIT_FTD": "ตอนรอ FTD "}
PHASE_NOTE_NO_HISTORY = {"WAIT_FTD": "ยังไม่มีจุดซื้อในอดีตที่เกิดตอนรอ FTD"}
PHASE_READ = {"A": "ซื้อตอนตลาดยังลง ไม้เล็กเท่านั้น", "B": "ช่วง FTD มีทั้งรอบจริงและรอบหลอก",
              "C": "ช่วงที่ควรได้เปรียบที่สุด", "neutral": "นอกรอบปรับฐาน"}
# ป้าย regime ภาษาไทย (ค่าใน JSON ไม่เปลี่ยน) — ที่เดียวในฝั่ง data_engine · ชุดเดียวกับ stockdesk lib/rcNames.ts REGIME_TH
# regime = สภาพตลาดที่คิดจากหุ้นผู้นำ Top 30 (luk.json regime.rule) ไม่ใช่สัญญาณชอร์ต
REGIME_TH = {"LONG": "ขาขึ้น", "MIXED": "ก้ำกึ่ง", "DEFENSIVE": "ตั้งรับ", "SHORT": "ขาลงชัด"}


def regime_name(code):
    """'ขาลงชัด' (SHORT) · ค่าที่ไม่รู้จัก → ค่าเดิมตามที่มา"""
    th = REGIME_TH.get(code)
    return f"'{th}' ({code})" if th else str(code)


REGIME_READ = {"LONG": "ตลาดเอื้อฝั่งซื้อ", "MIXED": "ตลาดคละ", "DEFENSIVE": "ตลาดเริ่มอ่อน ควรระวัง", "SHORT": "ตลาดอ่อน ฝั่งซื้อเสี่ยง"}

GRADE_RULES_TEXT = {
    "rs7": [
        f"① good = ส่วนต่างเหนือ SET ≥ +{RS7_BEAT['good_excess_min']}% และชนะ SET ≥ {RS7_BEAT['good_beat_min']:.0f}% · "
        f"bad = ส่วนต่าง ≤ {RS7_BEAT['bad_excess_max']}% และชนะ < {RS7_BEAT['bad_beat_max']:.0f}% · นอกนั้น ok",
        f"② ดูอัตราชนะ (ผล 20 วัน > 0) ช่วง C เทียบช่วง A · ห่างกัน ≥ {RS7_PHASE['spread_mixed_min']:.0f} จุด = ผลแยกกัน · "
        f"ทั้งคู่ ≥ {RS7_PHASE['good_win_min']:.0f}% = good · ทั้งคู่ < {RS7_PHASE['bad_win_max']:.0f}% = bad · ช่วงที่ตัวอย่างน้อยไม่ใช้ชี้ขาด",
        f"③ good = กลายเป็นจุดซื้อ ≥ {RS7_WATCH['good_min']:.0f}% · bad = < {RS7_WATCH['bad_max']:.0f}% · นอกนั้น ok",
    ],
    "luk": [
        f"① good = เข้าได้จริง ≥ {LUK_TRIGGER['good_min']:.0f}% · bad = < {LUK_TRIGGER['bad_max']:.0f}% · นอกนั้น ok",
        f"② good = ผล 10 วันเฉลี่ย ≥ +{LUK_RESULT['good_avg_min']}% และชนะ ≥ {LUK_RESULT['good_win_min']:.0f}% · bad = เฉลี่ย < "
        f"{LUK_RESULT['bad_avg_max']}% · นอกนั้น ok · ถ้าโดน stop วันเข้า ≥ {LUK_RESULT['stopped_entry_day_high']:.0f}% ลดเกรดลง 1 ขั้น (ok → ผลแยกกัน)",
        f"③ regime ดีสุด ≥ +{LUK_REGIME['best_avg_min']}% และห่างจากแย่สุด ≥ {LUK_REGIME['spread_mixed_min']} จุด โดยแย่สุดขาดทุน = ผลแยกกัน · "
        f"แย่สุดไม่ขาดทุน = good · ดีสุด < +{LUK_REGIME['best_avg_min']}% = bad · นอกนั้น ok",
    ],
}
