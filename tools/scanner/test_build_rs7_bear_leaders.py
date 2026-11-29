"""Unit tests สำหรับ build_rs7_bear_leaders.py — รันด้วย pytest หรือ `python test_build_rs7_bear_leaders.py`
ข้อมูลจำลองทั้งหมด: rs7.json (series phase) + rs7_hits.json ใน stockdesk/data/history + rs7_hits_backfill.json
"""
import json
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
import build_rs7_bear_leaders as B  # noqa: E402

FIELDS = ["ticker", "patterns", "close", "rs_rating", "pivot", "old_pivot", "new_base_high"]
# 2026-11: C ถึง 30 ต.ค. → A ตั้งแต่ 2 พ.ย. (ไม่มีเสาร์–อาทิตย์ใน series เหมือนของจริง)
NOV = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09", "2026-11-10"]


def series(phases):
    return [{"date": d, "phase": p} for d, p in phases]


def env(tmp: Path, phases, history=None, backfill=None, today=None):
    sd, out = tmp / "sd", tmp / "out"
    (sd / "data" / "history").mkdir(parents=True)
    out.mkdir()
    rs7 = out / "rs7.json"
    rs7.write_text(json.dumps({"as_of": phases[-1][0], "series": series(phases)}))
    for d, rows in (history or {}).items():
        p = sd / "data" / "history" / d
        p.mkdir()
        (p / "rs7_hits.json").write_text(json.dumps({"as_of": d, "fields": FIELDS, "rows": rows}))
    if backfill is not None:
        (sd / "data" / "backfill").mkdir()
        (sd / "data" / "backfill" / "rs7_hits_backfill.json").write_text(json.dumps(
            {"fields": FIELDS, "days": {d: {"phase": "A", "rows": r} for d, r in backfill.items()}}))
    if today is not None:
        (out / "rs7_hits.json").write_text(json.dumps({"as_of": phases[-1][0], "fields": FIELDS, "rows": today}))
    return B.build(rs7, tmp / "none.csv", sd, out)


def row(t, *pats):
    return [t, [list(p) for p in pats], 10.0, 90, 11.0, None, None]


A_NOW = [("2026-10-29", "C"), ("2026-10-30", "C")] + [(d, "A") for d in NOV]


def test_no_backfill_no_history_gives_empty_file_with_warnings(tmp_path):
    out = env(tmp_path, A_NOW)
    assert out["rows"] == [] and out["window"]["from"] == "2026-11-02" and out["window"]["is_current"]
    assert out["coverage"] == {"days_with_data": 0, "days_missing": NOV}
    assert any("backfill" in w for w in out["warnings"]) and any("ไม่มีผล" in w for w in out["warnings"])


def test_history_only_and_two_patterns(tmp_path):
    out = env(tmp_path, A_NOW, history={
        "2026-11-09": [row("ICHI", (1, "SETUP"), (7, "BASE_RESET")), row("KBANK", (2, "SETUP"))],
        "2026-11-10": [row("ICHI", (1, "BREAKOUT")), row("CRC", (4, "WATCH"))]})
    r = {x["t"]: x for x in out["rows"]}
    assert set(r) == {"ICHI", "CRC"}                                  # แบบ 2 ไม่นับ
    assert r["ICHI"] == {"t": "ICHI", "patterns": [1, 7], "first_date": "2026-11-09", "last_date": "2026-11-10",
                         "days": 2, "last_status": [[1, "BREAKOUT"]], "badge": False}
    assert [x["t"] for x in out["rows"]] == ["ICHI", "CRC"]           # days มาก→น้อย
    assert out["sources"]["history"] == {"from": "2026-11-09", "to": "2026-11-10", "days": 2}
    assert out["coverage"]["days_with_data"] == 2


def test_backfill_and_history_overlap_history_wins(tmp_path):
    out = env(tmp_path, A_NOW,
              backfill={"2026-11-02": [row("BJC", (4, "WATCH"))], "2026-11-09": [row("OLD", (1, "SETUP"))]},
              history={"2026-11-09": [row("BJC", (4, "WATCH"))]})
    r = {x["t"]: x for x in out["rows"]}
    assert "OLD" not in r                                             # วันซ้ำ → ใช้ history
    assert r["BJC"]["days"] == 2 and r["BJC"]["first_date"] == "2026-11-02"
    assert out["sources"]["backfill"]["exists"] and out["sources"]["backfill"]["days"] == 1


def test_today_file_in_output_is_counted(tmp_path):
    out = env(tmp_path, A_NOW, today=[row("CBG", (1, "SETUP"))])
    assert [x["t"] for x in out["rows"]] == ["CBG"] and out["rows"][0]["last_date"] == "2026-11-10"


def test_finished_phase_a_now_c(tmp_path):
    phases = [("2026-10-01", "C")] + [(d, "A") for d in NOV[:3]] + [(d, "C") for d in NOV[3:]]
    out = env(tmp_path, phases, history={"2026-11-03": [row("OSP", (4, "WATCH"))],
                                        "2026-11-09": [row("LATE", (1, "SETUP"))]})
    w = out["window"]
    assert (w["from"], w["to"], w["is_current"], w["trading_days"]) == ("2026-11-02", "2026-11-04", False, 3)
    assert [x["t"] for x in out["rows"]] == ["OSP"]                   # หลังช่วง A ไม่นับ


def test_latest_of_several_a_runs(tmp_path):
    phases = [("2026-10-01", "A"), ("2026-10-02", "A"), ("2026-10-05", "C")] + [(d, "A") for d in NOV]
    out = env(tmp_path, phases, history={"2026-10-02": [row("OLD", (1, "SETUP"))]})
    assert out["window"]["from"] == "2026-11-02" and out["rows"] == []


def test_never_phase_a(tmp_path):
    out = env(tmp_path, [("2026-11-02", "C"), ("2026-11-03", "-")])
    assert out["window"] is None and out["rows"] == [] and any("ไม่เคยมีช่วง A" in w for w in out["warnings"])


def test_holiday_inside_window_not_missing(tmp_path):
    # 2026-12-07 (ชดเชย) และ 12-10 (รัฐธรรมนูญ) ไม่มีแท่งใน series → ไม่อยู่ใน days_missing
    dec = ["2026-12-03", "2026-12-04", "2026-12-08", "2026-12-09", "2026-12-11"]
    out = env(tmp_path, [(d, "A") for d in dec], history={"2026-12-04": [row("BEM", (1, "SETUP"))]})
    assert out["window"]["trading_days"] == 5
    assert out["coverage"]["days_missing"] == ["2026-12-03", "2026-12-08", "2026-12-09", "2026-12-11"]
    assert any("วันแรกของ series" in w for w in out["warnings"])


def test_main_writes_atomic_valid_json(tmp_path):
    env(tmp_path, A_NOW, history={"2026-11-10": [row("CRC", (4, "WATCH"))]})
    dest = tmp_path / "res" / "rs7_bear_leaders.json"
    rc = B.main(["--rs7", str(tmp_path / "out" / "rs7.json"), "--stockdesk-dir", str(tmp_path / "sd"),
                 "--today-dir", str(tmp_path / "out"), "--out", str(dest)])
    d = json.loads(dest.read_text(encoding="utf-8"))
    assert rc == 0 and d["generated_at"] and d["rule_version"] == "v1" and d["rows"][0]["t"] == "CRC"
    assert not (dest.parent / "rs7_bear_leaders.json.tmp").exists()


def test_main_without_rs7_or_set_index_still_writes(tmp_path):
    dest = tmp_path / "x.json"
    rc = B.main(["--rs7", str(tmp_path / "missing.json"), "--set-index", str(tmp_path / "missing.csv"),
                 "--stockdesk-dir", str(tmp_path), "--today-dir", str(tmp_path), "--out", str(dest)])
    d = json.loads(dest.read_text(encoding="utf-8"))
    assert rc == 0 and d["generated_at"] and d["rows"] == [] and d["warnings"]


# ───────────────────────────────────────────── ป้าย (badge)
def test_min_days_rule():
    assert B.min_days(20) == 10 and B.min_days(1) == 1 and B.min_days(7) == 4 and B.min_days(0) == 1


def test_badge_half_of_window(tmp_path):
    # ช่วง A 7 วัน → ต้องติด ≥ 4 วัน
    hist = {d: [row("CRC", (4, "WATCH"))] for d in NOV[:4]}
    hist.update({d: hist.get(d, []) + [row("BJC", (1, "SETUP"))] for d in NOV[4:]})
    out = env(tmp_path, A_NOW, history=hist)
    assert out["badge_rule"] == {"min_share": 0.5, "min_days": 4}
    b = {r["t"]: (r["days"], r["badge"]) for r in out["rows"]}
    assert b == {"CRC": (4, True), "BJC": (3, False)}              # แถวที่ไม่ได้ป้ายยังอยู่ครบ


def test_no_window_no_badge(tmp_path):
    out = env(tmp_path, [("2026-11-02", "C")], history={"2026-11-02": [row("CRC", (4, "WATCH"))]})
    assert out["window"] is None and out["badge_rule"]["min_days"] is None
    assert all(not r.get("badge") for r in out["rows"])


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
