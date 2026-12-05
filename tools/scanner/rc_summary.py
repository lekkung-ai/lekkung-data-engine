"""rc_summary.py — ประโยคสรุป + การ์ดคำถาม 3 ใบ (เกรด) ของ RS-7 / Martin Luk จากกติกาตายตัวใน rc_summary_config.py

อ่านเฉพาะตัวเลขกลุ่มที่ report_card_events.py คำนวณแล้ว (by_phase / by_regime / all ...) — ไม่คำนวณผลซ้ำ · ไม่ใช้ AI
รูปผลลัพธ์: {verdict, detail, now, cards:[{key, question, value, value_label, note, grade, grade_label}], grade_rules}
"""
from __future__ import annotations

import rc_summary_config as C


def _n(x, nd=1, sign=False):
    """ตัวเลข % แบบไทย: +1.5% / −3.5% (ใช้เครื่องหมายลบจริง) · None → –"""
    if x is None:
        return "–"
    s = f"{x:+.{nd}f}" if sign else f"{x:.{nd}f}"
    return s.replace("-", "−") + "%"


def _p0(x):
    return "–" if x is None else f"{x:.0f}%"


def _small(flag) -> str:
    return f" {C.SMALL_TEXT}" if flag else ""


def _card(key, question, value, value_label, note, grade, label=None):
    return {"key": key, "question": question, "value": value, "value_label": value_label, "note": note,
            "grade": grade, "grade_label": label or C.GRADE_LABEL[grade]}


def _na(key, question, why="ข้อมูลยังไม่พอ"):
    return _card(key, question, "–", why, why, "na")


def _g_by(groups, key, val):
    return next((g for g in groups or [] if g.get(key) == val), None)


# ─────────────────────────────────────────────────────────── RS-7
def rs7_card_beat(buy: dict) -> dict:
    q = "สัญญาณซื้อชนะ SET ไหม"
    d = ((buy or {}).get("all") or {}).get("d20") or {}
    if d.get("excess_avg") is None or d.get("small_sample"):
        return _na("beat_set", q, C.SMALL_TEXT if d.get("small_sample") else "ข้อมูลยังไม่พอ")
    r = C.RS7_BEAT
    ex, beat = d["excess_avg"], d["beat_set_pct"]
    grade = ("good" if ex >= r["good_excess_min"] and beat >= r["good_beat_min"] else
             "bad" if ex <= r["bad_excess_max"] and beat < r["bad_beat_max"] else "ok")
    note = (f"ถือ 20 วันทำการ เฉลี่ย {_n(d['avg'], sign=True)} เทียบ SET {_n(d['set_avg'], sign=True)} · "
            f"ชนะ SET {_p0(beat)} ของ {d['n']} ครั้ง")
    return _card("beat_set", q, _n(ex, sign=True), "ส่วนต่างเหนือ SET (จุด %) · 20 วัน", note, grade)


def rs7_card_phase(buy: dict) -> dict:
    q = "ใช้ได้ตอนตลาดแบบไหน"
    ph = (buy or {}).get("by_phase") or []
    da = (_g_by(ph, "phase", "A") or {}).get("d20") or {}
    dc = (_g_by(ph, "phase", "C") or {}).get("d20") or {}
    if dc.get("win_pct") is None or dc.get("small_sample"):
        return _na("market_phase", q, "ช่วง C " + C.SMALL_TEXT if dc.get("small_sample") else "ข้อมูลยังไม่พอ")
    r = C.RS7_PHASE
    wc, wa = dc["win_pct"], da.get("win_pct")
    if wa is None:
        grade = "good" if wc >= r["good_win_min"] else "bad" if wc < r["bad_win_max"] else "ok"
        value, a_txt = f"C {_p0(wc)}", "ช่วง A ยังไม่มีข้อมูล"
    elif not da.get("small_sample"):
        spread = wc - wa
        grade = ("mixed" if spread >= r["spread_mixed_min"] else
                 "good" if min(wc, wa) >= r["good_win_min"] else
                 "bad" if max(wc, wa) < r["bad_win_max"] else "ok")
        value, a_txt = f"C {_p0(wc)} · A {_p0(wa)}", f"ช่วง A ชนะ {_p0(wa)} ({da['n']} ครั้ง)"
    else:                                          # ช่วง A ตัวอย่างน้อย = ไม่ชี้ขาด → ได้แค่ mixed / ok / bad จากช่วง C
        grade = ("mixed" if wc >= r["good_win_min"] and wa <= r["weak_phase_win_max"] else
                 "ok" if wc >= r["bad_win_max"] else "bad")
        value, a_txt = f"C {_p0(wc)} · A {_p0(wa)}", f"ช่วง A ชนะ {_p0(wa)} ({da['n']} ครั้ง {C.SMALL_TEXT})"
    note = f"ช่วง C ชนะ {_p0(wc)} ({dc['n']} ครั้ง) · {a_txt}"
    label = "ได้ผลเฉพาะตอนตลาดดี" if grade == "mixed" else None
    return _card("market_phase", q, value, "อัตราชนะ (ผล 20 วัน > 0) แยกช่วงตลาด", note, grade, label)


def rs7_card_watch(watch: dict) -> dict:
    q = "รายการเฝ้านำไปสู่จุดซื้อไหม"
    al = (watch or {}).get("all") or {}
    pct = al.get("converted_pct")
    if pct is None or al.get("small_sample"):
        return _na("watch_convert", q, C.SMALL_TEXT if al.get("small_sample") else "ข้อมูลยังไม่พอ")
    r = C.RS7_WATCH
    grade = "good" if pct >= r["good_min"] else "bad" if pct < r["bad_max"] else "ok"
    sts = [g for g in (watch.get("by_status") or []) if g.get("converted_pct") is not None]
    big = [g for g in sts if not g.get("small_sample")]
    parts = [f"วัดผลครบ 20 วัน {al['converted_n']} รายการ"]
    if big:
        b, w = max(big, key=lambda g: g["converted_pct"]), min(big, key=lambda g: g["converted_pct"])
        parts.append(f"สถานะที่ดีที่สุด {b['status']} {_p0(b['converted_pct'])} · แย่ที่สุด {w['status']} {_p0(w['converted_pct'])}")
        for g in [x for x in sts if x.get("small_sample") and x["converted_pct"] < w["converted_pct"]][:1]:
            parts.append(f"{g['status']} {_p0(g['converted_pct'])} ({C.SMALL_TEXT} ไม่ใช้ชี้ขาด)")
    return _card("watch_convert", q, _p0(pct), "รายการเฝ้าที่กลายเป็นจุดซื้อภายใน 20 วัน", " · ".join(parts), grade)


def _rs7_verdict(g1: str, g2: str) -> str:
    if g1 == "na":
        return "ข้อมูลยังไม่พอสรุป"
    if g1 == "bad":
        return "ยังไม่ชนะ SET"
    return {"mixed": "ชนะ SET แต่ได้ผลเฉพาะตอนตลาดดี",
            "good": "ชนะ SET และใช้ได้ทุกช่วงตลาด",
            "bad": "ชนะ SET ในภาพรวม แต่ผลแต่ละช่วงตลาดยังต่ำ",
            "na": "ชนะ SET ในภาพรวม (ยังแยกช่วงตลาดไม่ได้)"}.get(g2, "ชนะ SET และผลไม่ต่างกันมากตามช่วงตลาด")


def build_rs7_summary(rs7: dict, today_phase: str | None, today_note: str | None = None,
                      wait_ftd_group: dict | None = None) -> dict | None:
    buy, watch = rs7.get("buy") or {}, rs7.get("watch") or {}
    if not buy:
        return None
    cards = [rs7_card_beat(buy), rs7_card_phase(buy), rs7_card_watch(watch)]
    d = (buy.get("all") or {}).get("d20") or {}
    ph = buy.get("by_phase") or []
    dc = (_g_by(ph, "phase", "C") or {}).get("d20") or {}
    da = (_g_by(ph, "phase", "A") or {}).get("d20") or {}
    detail = (f"ถือ 20 วันทำการ เฉลี่ย {_n(d.get('avg'), sign=True)} เทียบ SET {_n(d.get('set_avg'), sign=True)} "
              f"(ชนะ SET {_p0(d.get('beat_set_pct'))} ของ {d.get('n')} ครั้ง)")
    if dc.get("win_pct") is not None and da.get("win_pct") is not None:
        detail += (f" · ช่วง C ชนะ {_p0(dc['win_pct'])} ({dc['n']} ครั้ง) แต่ช่วง A เพียง {_p0(da['win_pct'])} "
                   f"({da['n']} ครั้ง{_small(da.get('small_sample'))})")
    now = None
    if today_phase:
        gd = (_g_by(ph, "phase", today_phase) or {}).get("d20") or {}
        note = today_note if today_phase == "neutral" and today_note in C.PHASE_NOTE_LABEL else None
        if note:   # ป้ายอย่างเดียว: ไม่ยืมสถิติกลุ่ม neutral — ใช้เฉพาะจุดซื้อที่วันเข้าเป็นวันรอ FTD จริง (wait_ftd_group)
            now = f"วันนี้ดัชนี{C.PHASE_NOTE_LABEL[note]} — {C.PHASE_NOTE_READ[note]}"
            gd = (wait_ftd_group or {}).get("d20") or {}
            if wait_ftd_group is not None and not wait_ftd_group.get("n_events"):
                now += f" · {C.PHASE_NOTE_NO_HISTORY[note]}"
        else:
            now = f"วันนี้ดัชนีอยู่ช่วง {C.PHASE_LABEL.get(today_phase, today_phase)} — {C.PHASE_READ.get(today_phase, '')}"
        if gd.get("win_pct") is not None:
            now += f" · ที่ผ่านมา{C.PHASE_NOTE_LABEL_AT[note] if note else 'ช่วงนี้'}ซื้อแล้วชนะ {_p0(gd['win_pct'])} ({gd['n']} ครั้ง{_small(gd.get('small_sample'))})"
            if gd.get("avg") is not None and gd["avg"] < 0:
                now += f" เฉลี่ย {_n(gd['avg'], sign=True)} ระวัง"
    return {"verdict": _rs7_verdict(cards[0]["grade"], cards[1]["grade"]), "detail": detail, "now": now,
            "cards": cards, "grade_rules": C.GRADE_RULES_TEXT["rs7"]}


# ─────────────────────────────────────────────────────────── Luk
def luk_card_trigger(lg: dict) -> dict:
    q = "เข้าได้จริงกี่ % ของสัญญาณ"
    al = (lg or {}).get("all") or {}
    pct = al.get("trigger_pct")
    if pct is None:
        return _na("trigger", q)
    r = C.LUK_TRIGGER
    grade = "good" if pct >= r["good_min"] else "bad" if pct < r["bad_max"] else "ok"
    note = (f"จาก {al['n_events'] - al.get('pending', 0):,} สัญญาณ เข้าได้จริง {al['triggered']:,} ครั้ง "
            "· ที่เหลือราคาไม่ถึงจุดเข้าวันถัดไป")
    return _card("trigger", q, _p0(pct), "สัญญาณที่ราคาถึงจุดเข้าวันถัดไป", note, grade)


def luk_card_result(lg: dict) -> dict:
    q = "เข้าแล้วได้ผลไหม"
    al = (lg or {}).get("all") or {}
    r10 = al.get("r10") or {}
    if r10.get("avg") is None or r10.get("small_sample"):
        return _na("result", q, C.SMALL_TEXT if r10.get("small_sample") else "ข้อมูลยังไม่พอ")
    r = C.LUK_RESULT
    avg, win = r10["avg"], r10["win_pct"]
    grade = ("good" if avg >= r["good_avg_min"] and win >= r["good_win_min"] else
             "bad" if avg < r["bad_avg_max"] else "ok")
    sed = al.get("stopped_entry_day_pct")
    if sed is not None and sed >= r["stopped_entry_day_high"]:
        grade = {"good": "ok", "ok": "mixed"}.get(grade, grade)
    st = (al.get("r_stop") or {}).get("avg")
    note = (f"ถือครบ 10 วัน เฉลี่ย {_n(avg, sign=True)} ชนะ {_p0(win)} · แต่ {_p0(sed)} โดน stop ตั้งแต่วันเข้า"
            f" · ถ้าใช้ stop เฉลี่ย {_n(st, sign=True)}")
    label = "ถือครบได้ แต่ stop ชนบ่อย" if grade == "mixed" else None
    return _card("result", q, _n(avg, sign=True), "ผลเฉลี่ย 10 วันหลังเข้า (ถือครบ)", note, grade, label)


def _regime_pick(lg: dict):
    gs = [g for g in (lg or {}).get("by_regime") or [] if (g.get("r10") or {}).get("avg") is not None]
    big = [g for g in gs if not g.get("small_sample")]
    return gs, big


def luk_card_regime(lg: dict) -> dict:
    q = "ใช้ได้ตอน regime ไหน"
    gs, big = _regime_pick(lg)
    if len(big) < 2:
        return _na("regime", q, C.SMALL_TEXT if gs else "ข้อมูลยังไม่พอ")
    r = C.LUK_REGIME
    best, worst = max(big, key=lambda g: g["r10"]["avg"]), min(big, key=lambda g: g["r10"]["avg"])
    ba, wa = best["r10"]["avg"], worst["r10"]["avg"]
    grade = ("bad" if ba < r["best_avg_min"] else
             "mixed" if wa < 0 and ba - wa >= r["spread_mixed_min"] else
             "good" if wa >= 0 else "ok")
    note = (f"ดีสุด {C.regime_name(best['regime'])} {_n(ba, sign=True)} ชนะ {_p0(best['r10']['win_pct'])} ({best['r10']['n']} ครั้ง) · "
            f"แย่สุด {C.regime_name(worst['regime'])} {_n(wa, sign=True)} ชนะ {_p0(worst['r10']['win_pct'])} ({worst['r10']['n']} ครั้ง)")
    sm = [g for g in gs if g.get("small_sample")]
    if sm:
        note += " · " + ", ".join(f"{C.regime_name(g['regime'])} {_n(g['r10']['avg'], sign=True)}" for g in sm) + f" ({C.SMALL_TEXT} ไม่ใช้ชี้ขาด)"
    label = "ได้ผลเฉพาะบาง regime" if grade == "mixed" else None
    return _card("regime", q, f"{C.regime_name(best['regime'])} {_n(ba, sign=True)} · {C.regime_name(worst['regime'])} {_n(wa, sign=True)}",
                 "ผลเฉลี่ย 10 วัน regime ดีสุด vs แย่สุด", note, grade, label)


def build_luk_summary(luk: dict, today_regime: str | None) -> dict | None:
    lg = luk.get("long") or {}
    if not lg:
        return None
    cards = [luk_card_trigger(lg), luk_card_result(lg), luk_card_regime(lg)]
    g2, g3 = cards[1]["grade"], cards[2]["grade"]
    al = lg.get("all") or {}
    _, big = _regime_pick(lg)
    best = max(big, key=lambda g: g["r10"]["avg"])["regime"] if big else ""
    worst = min(big, key=lambda g: g["r10"]["avg"])["regime"] if big else ""
    p1 = {"good": "เข้าแล้วได้ผลดี", "ok": "เข้าแล้วผลเฉลี่ยเป็นบวกเล็กน้อย",
          "mixed": "เข้าแล้วถือครบได้บวก แต่ส่วนใหญ่โดน stop ตั้งแต่วันเข้า",
          "bad": "เข้าแล้วขาดทุนเฉลี่ย", "na": "ข้อมูลผลหลังเข้ายังไม่พอ"}[g2]
    p2 = {"mixed": f"ได้ผลเฉพาะตอนตลาด {C.regime_name(best)} (ตลาด {C.regime_name(worst)} ขาดทุน)", "good": "ใช้ได้ทุกสภาพตลาด",
          "bad": "ไม่ได้ผลแม้ในสภาพตลาดที่ดีที่สุด", "ok": "ผลใกล้เคียงกันทุกสภาพตลาด", "na": ""}[g3]
    verdict = p1 + (f" · {p2}" if p2 else "")
    r10, rs = al.get("r10") or {}, al.get("r_stop") or {}
    known = al.get("n_events", 0) - al.get("pending", 0)
    detail = (f"เข้าได้จริง {_p0(al.get('trigger_pct'))} ของสัญญาณ ({al.get('triggered', 0):,}/{known:,}) · "
              f"ถือครบ 10 วัน เฉลี่ย {_n(r10.get('avg'), sign=True)} ชนะ {_p0(r10.get('win_pct'))} · "
              f"โดน stop วันเข้า {_p0(al.get('stopped_entry_day_pct'))} · ถ้าใช้ stop เฉลี่ย {_n(rs.get('avg'), sign=True)}")
    now = None
    if today_regime:
        g10 = (_g_by(lg.get("by_regime") or [], "regime", today_regime) or {}).get("r10") or {}
        now = f"วันนี้ตลาด {C.regime_name(today_regime)} — {C.REGIME_READ.get(today_regime, '')}"
        if g10.get("avg") is not None:
            now += (f" · ที่ผ่านมาช่วงนี้ผล 10 วันเฉลี่ย {_n(g10['avg'], sign=True)} ชนะ {_p0(g10['win_pct'])} "
                    f"({g10['n']} ครั้ง{_small(g10.get('small_sample'))})")
            if g10["avg"] < 0:
                now += " ระวัง"
    return {"verdict": verdict, "detail": detail, "now": now, "cards": cards, "grade_rules": C.GRADE_RULES_TEXT["luk"]}
