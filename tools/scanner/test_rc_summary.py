"""Unit tests สำหรับ rc_summary.py — เกรด / ประโยคสรุป / ตัวอย่างน้อย (pytest หรือ `python test_rc_summary.py`)"""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
import rc_summary as S  # noqa: E402
import rc_summary_config as C_  # noqa: E402


def d(n, avg, win, set_avg=None, excess=None, beat=None, small=False):
    return {"n": n, "pending": 0, "small_sample": small, "avg": avg, "median": avg, "win_pct": win,
            "set_avg": set_avg, "excess_avg": excess, "beat_set_pct": beat}


def buy(ex=2.0, beat=60.0, c=(117, 62.4, False), a=(13, 15.4, True), b=(32, 34.4, False)):
    def grp(ph, t):
        return {"phase": ph, "n_events": t[0], "d20": d(t[0], 1.0, t[1], small=t[2])}
    return {"all": {"n_events": 209, "d20": d(190, 2.86, 57.9, 0.69, ex, beat)},
            "by_phase": [grp("A", a), grp("B", b), grp("C", c)]}


def watch(pct=30.2, sts=None):
    sts = sts or [("SETUP", 42.9, False), ("PIVOT_RESET", 23.6, False), ("RUNNING", 11.1, True)]
    return {"all": {"n_entries": 517, "converted_n": 484, "converted_pct": pct, "small_sample": False},
            "by_status": [{"status": s, "converted_pct": p, "small_sample": sm} for s, p, sm in sts]}


# ───────────────────────────────────────────── RS-7
def test_rs7_beat_grades():
    assert S.rs7_card_beat(buy(ex=2.17, beat=61.6))["grade"] == "good"
    assert S.rs7_card_beat(buy(ex=1.0, beat=55.0))["grade"] == "good"          # ขอบ = good
    assert S.rs7_card_beat(buy(ex=0.9, beat=70.0))["grade"] == "ok"
    assert S.rs7_card_beat(buy(ex=-0.5, beat=45.0))["grade"] == "bad"
    assert S.rs7_card_beat(buy(ex=-0.5, beat=55.0))["grade"] == "ok"
    assert S.rs7_card_beat({"all": {"d20": d(10, 1, 50, 0, 1, 50, small=True)}})["grade"] == "na"


def test_rs7_phase_small_sample_never_decides():
    c = S.rs7_card_phase(buy())                                                  # C 62 · A 15 (ตัวอย่างน้อย)
    assert c["grade"] == "mixed" and "ตัวอย่างน้อย" in c["note"] and c["value"] == "C 62% · A 15%"
    assert S.rs7_card_phase(buy(a=(13, 60.0, True)))["grade"] == "ok"            # A ดีแต่ตัวอย่างน้อย → ไม่ทำให้เป็น good
    assert S.rs7_card_phase(buy(c=(117, 30.0, False), a=(13, 5.0, True)))["grade"] == "bad"
    assert S.rs7_card_phase(buy(c=(10, 80.0, True)))["grade"] == "na"            # C ตัวอย่างน้อย = ชี้ขาดไม่ได้


def test_rs7_phase_both_big():
    assert S.rs7_card_phase(buy(a=(60, 15.0, False)))["grade"] == "mixed"
    assert S.rs7_card_phase(buy(a=(60, 58.0, False), c=(60, 62.0, False)))["grade"] == "good"
    assert S.rs7_card_phase(buy(a=(60, 30.0, False), c=(60, 40.0, False)))["grade"] == "bad"
    assert S.rs7_card_phase(buy(a=(60, 48.0, False), c=(60, 56.0, False)))["grade"] == "ok"


def test_rs7_watch():
    c = S.rs7_card_watch(watch())
    assert c["grade"] == "ok" and "SETUP 43%" in c["note"] and "PIVOT_RESET 24%" in c["note"]
    assert "RUNNING 11% (ตัวอย่างน้อย" in c["note"]
    assert S.rs7_card_watch(watch(pct=40.0))["grade"] == "good"
    assert S.rs7_card_watch(watch(pct=24.9))["grade"] == "bad"


def test_rs7_summary_real_shape():
    rs7 = {"buy": buy(ex=2.17, beat=61.6), "watch": watch()}
    s = S.build_rs7_summary(rs7, "A")
    assert s["verdict"] == "ชนะ SET แต่ได้ผลเฉพาะตอนตลาดดี"
    assert "ช่วง C ชนะ 62%" in s["detail"] and "ช่วง A เพียง 15%" in s["detail"] and "ตัวอย่างน้อย" in s["detail"]
    assert s["now"].startswith("วันนี้ดัชนีอยู่ช่วง A") and "ตัวอย่างน้อย" in s["now"]
    assert [c["key"] for c in s["cards"]] == ["beat_set", "market_phase", "watch_convert"]
    assert all(set(c) == {"key", "question", "value", "value_label", "note", "grade", "grade_label"} for c in s["cards"])
    assert S.build_rs7_summary(rs7, None)["now"] is None
    assert S.build_rs7_summary({"buy": {}, "watch": {}}, "A") is None


def test_rs7_phase_labels_match_stockdesk():
    assert S.C.PHASE_LABEL["B"] == "B หลัง FTD"
    assert S.C.PHASE_LABEL["A"] == "A ก่อนจุดต่ำ" and S.C.PHASE_LABEL["C"] == "C ขาขึ้นยืนยัน"
    now = S.build_rs7_summary({"buy": buy(), "watch": watch()}, "B")["now"]
    assert now.startswith("วันนี้ดัชนีอยู่ช่วง B หลัง FTD")


def test_rs7_summary_wait_ftd_uses_only_wait_ftd_buys():
    neutral = {"phase": "neutral", "n_events": 9, "d20": d(9, 1.0, 70.0)}                 # กลุ่ม neutral รวมทุกแบบ (ห้ามยืม)
    rs7 = {"buy": {**buy(), "by_phase": buy()["by_phase"] + [neutral]}, "watch": watch()}
    zero = S.build_rs7_summary(rs7, "neutral", "WAIT_FTD", {"n_events": 0})["now"]
    assert zero == "วันนี้ดัชนีรอ FTD — เด้งจากจุดต่ำแล้วแต่ยังไม่มี FTD · ยังไม่มีจุดซื้อในอดีตที่เกิดตอนรอ FTD"
    assert "%" not in zero and "เฉลี่ย" not in zero
    some = S.build_rs7_summary(rs7, "neutral", "WAIT_FTD", {"n_events": 6, "d20": d(6, -1.5, 33.3, small=True)})["now"]
    assert some == ("วันนี้ดัชนีรอ FTD — เด้งจากจุดต่ำแล้วแต่ยังไม่มี FTD · ที่ผ่านมาตอนรอ FTD ซื้อแล้วชนะ 33% (6 ครั้ง ตัวอย่างน้อย) เฉลี่ย −1.5% ระวัง")
    assert "70%" not in some
    assert "70%" not in S.build_rs7_summary(rs7, "neutral", "WAIT_FTD")["now"]          # ไม่ส่งกลุ่ม → ไม่มีสถิติเลย


def test_rs7_summary_wait_ftd_other_days_unchanged():
    neutral = {"phase": "neutral", "n_events": 9, "d20": d(9, 1.0, 70.0)}
    rs7 = {"buy": {**buy(), "by_phase": buy()["by_phase"] + [neutral]}, "watch": watch()}
    plain = S.build_rs7_summary(rs7, "neutral", None)["now"]                  # neutral แบบอื่น / ข้อมูลเก่าไม่มี note
    assert plain.startswith("วันนี้ดัชนีอยู่ช่วง ไม่อยู่ช่วงไหน — นอกรอบปรับฐาน") and "ชนะ 70%" in plain and "รอ FTD" not in plain
    assert S.build_rs7_summary(rs7, "neutral", "SOMETHING_NEW", {"n_events": 0})["now"] == plain   # รหัสไม่รู้จัก → แบบเดิม
    a_old = S.build_rs7_summary(rs7, "A")["now"]
    assert S.build_rs7_summary(rs7, "A", "WAIT_FTD", {"n_events": 0})["now"] == a_old              # note นับเฉพาะ neutral
    assert "ชนะ 15%" in a_old
    # ผลอื่นของสรุป (verdict / cards / detail) ไม่เปลี่ยนตามป้าย
    a, b = S.build_rs7_summary(rs7, "neutral", "WAIT_FTD", {"n_events": 0}), S.build_rs7_summary(rs7, "neutral")
    assert {k: a[k] for k in ("verdict", "detail", "cards")} == {k: b[k] for k in ("verdict", "detail", "cards")}


def test_rs7_verdicts():
    assert S.build_rs7_summary({"buy": buy(ex=-1, beat=40), "watch": watch()}, None)["verdict"] == "ยังไม่ชนะ SET"
    v = S.build_rs7_summary({"buy": buy(a=(60, 58.0, False), c=(60, 62.0, False)), "watch": watch()}, "C")["verdict"]
    assert v == "ชนะ SET และใช้ได้ทุกช่วงตลาด"


# ───────────────────────────────────────────── Luk
def reg(name, n, avg, win, small=False):
    return {"regime": name, "n_events": n, "triggered": n, "small_sample": small, "r10": d(n, avg, win, small=small),
            "stopped_entry_day_pct": 60}


def luk(trig=31.7, avg=1.09, win=50.0, sed=64.9, stop_avg=-0.78, regs=None):
    regs = regs or [reg("LONG", 502, 2.04, 55.2), reg("MIXED", 272, 0.48, 47.4), reg("DEFENSIVE", 70, -3.27, 25.7),
                    reg("SHORT", 20, 0.98, 44.1, small=True)]
    return {"all": {"n_events": 2780, "pending": 0, "triggered": 880, "trigger_pct": trig, "stopped_entry_day_pct": sed,
                    "r10": d(878, avg, win), "r_stop": d(880, stop_avg, 11.7)},
            "by_regime": regs}


def test_luk_trigger_grades():
    assert S.luk_card_trigger(luk(trig=31.7))["grade"] == "ok"
    assert S.luk_card_trigger(luk(trig=40.0))["grade"] == "good"
    assert S.luk_card_trigger(luk(trig=24.0))["grade"] == "bad"


def test_luk_result_stop_downgrade():
    assert S.luk_card_result(luk(avg=2.5, win=60, sed=40))["grade"] == "good"
    assert S.luk_card_result(luk(avg=2.5, win=60, sed=65))["grade"] == "ok"          # good → ok เพราะโดน stop วันเข้า ≥ 60%
    c = S.luk_card_result(luk())                                                     # ok → mixed
    assert c["grade"] == "mixed" and "stop" in c["note"]
    assert S.luk_card_result(luk(avg=-0.2, sed=20))["grade"] == "bad"
    assert S.luk_card_result(luk(avg=1.0, win=50, sed=59.9))["grade"] == "ok"


def test_luk_regime():
    c = S.luk_card_regime(luk())
    assert c["grade"] == "mixed" and c["value"] == "'ขาขึ้น' (LONG) +2.0% · 'ตั้งรับ' (DEFENSIVE) −3.3%"
    assert "'ขาลงชัด' (SHORT) +1.0% (ตัวอย่างน้อย ไม่ใช้ชี้ขาด)" in c["note"]
    allpos = [reg("LONG", 100, 2.0, 55), reg("MIXED", 100, 0.5, 50)]
    assert S.luk_card_regime(luk(regs=allpos))["grade"] == "good"
    assert S.luk_card_regime(luk(regs=[reg("LONG", 100, 0.5, 50), reg("MIXED", 100, -0.5, 40)]))["grade"] == "bad"
    # regime ที่ตัวอย่างน้อยดีสุด/แย่สุด = ไม่ใช้ชี้ขาด
    sm = [reg("LONG", 100, 2.0, 55), reg("MIXED", 100, 1.5, 50), reg("SHORT", 5, -9.0, 10, small=True)]
    assert S.luk_card_regime(luk(regs=sm))["grade"] == "good"                        # SHORT −9% ตัวอย่างน้อย ไม่ลดเกรด
    assert S.luk_card_regime(luk(regs=[reg("LONG", 100, 2.0, 55), reg("MIXED", 100, -0.5, 45)]))["grade"] == "ok"   # ห่าง 2.5 < 3
    assert S.luk_card_regime(luk(regs=[reg("LONG", 5, 2.0, 55, small=True)]))["grade"] == "na"


def test_luk_summary_and_now():
    s = S.build_luk_summary({"long": luk()}, "SHORT")
    assert "ส่วนใหญ่โดน stop" in s["verdict"] and "ตลาด 'ขาขึ้น' (LONG)" in s["verdict"] and "ตลาด 'ตั้งรับ' (DEFENSIVE)" in s["verdict"]
    assert "เข้าได้จริง 32%" in s["detail"] and "โดน stop วันเข้า 65%" in s["detail"]
    assert s["now"].startswith("วันนี้ตลาด 'ขาลงชัด' (SHORT)") and "ตัวอย่างน้อย" in s["now"]
    d_ = S.build_luk_summary({"long": luk()}, "DEFENSIVE")
    assert "ระวัง" in d_["now"]
    assert S.build_luk_summary({"long": luk()}, None)["now"] is None
    assert S.build_luk_summary({"long": {}}, "LONG") is None


def test_regime_thai_names_and_no_bare_codes():
    import re
    assert C_.regime_name("LONG") == "'ขาขึ้น' (LONG)" and C_.regime_name("MIXED") == "'ก้ำกึ่ง' (MIXED)"
    assert C_.regime_name("DEFENSIVE") == "'ตั้งรับ' (DEFENSIVE)" and C_.regime_name("SHORT") == "'ขาลงชัด' (SHORT)"
    assert C_.regime_name("WEIRD") == "WEIRD"                                  # ไม่รู้จัก → ค่าเดิม ไม่พัง
    s = S.build_luk_summary({"long": luk()}, "SHORT")
    text = " ".join([s["verdict"], s["detail"], s["now"]] + [c["value"] + " " + c["note"] for c in s["cards"]])
    for code in ("LONG", "MIXED", "DEFENSIVE", "SHORT"):                       # รหัสอังกฤษต้องอยู่ในวงเล็บเท่านั้น
        assert not re.search(r"(?<![(])" + code + r"(?![)])", text), code


if __name__ == "__main__":
    fails = 0
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            try:
                v()
                print("PASS", k)
            except AssertionError as e:
                fails += 1
                print("FAIL", k, e)
    sys.exit(1 if fails else 0)
