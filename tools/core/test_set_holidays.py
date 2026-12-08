"""วันหยุด SET 2027 (tools/core/set_holidays.py) + health_check H17 (เทียบกับ stockdesk lib/setHolidays.ts)
ไฟล์ .ts จำลองใน git repo ชั่วคราว (tmp_path) — ไม่ต่อเครือข่าย ไม่แตะ stockdesk จริง

    python -m pytest tools/core/test_set_holidays.py
"""
import importlib.util
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.core.set_holidays import (SPECIAL, _HOLIDAYS, has_calendar, holiday_gate,  # noqa: E402
                                     is_trading_day, previous_trading_day)


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


health = _load("health_check_holidays", "scripts/health_check.py")

# SET Calendar 2027 (www.set.or.th/en/about/event-calendar/holiday?year=2027) — 18 วัน จันทร์–ศุกร์ทั้งหมด
SET_2027 = [
    "2027-01-01", "2027-02-22", "2027-04-06", "2027-04-13", "2027-04-14", "2027-04-15",
    "2027-05-03", "2027-05-04", "2027-05-20", "2027-06-03", "2027-07-19", "2027-07-28",
    "2027-08-12", "2027-10-13", "2027-10-25", "2027-12-06", "2027-12-10", "2027-12-31",
]


# ---- ปฏิทิน 2027 ---------------------------------------------------------------------------------

def test_2027_matches_set_calendar():
    assert has_calendar(2027)
    assert sorted(d.isoformat() for d in _HOLIDAYS[2027]) == SET_2027
    assert all(d.weekday() < 5 for d in _HOLIDAYS[2027]), "เสาร์–อาทิตย์ไม่ใส่ · วันชดเชยต้องตกวันทำการ"
    assert not [d for d in SPECIAL if d.year == 2027], "SPECIAL 2027 ยังไม่มี"


@pytest.mark.parametrize("iso", SET_2027)
def test_2027_holidays_are_not_trading_days(iso):
    assert is_trading_day(date.fromisoformat(iso)) is False
    assert holiday_gate(date.fromisoformat(iso))[0] is True


def test_2027_original_dates_on_weekends_and_neighbours():
    # วันหยุดจริงที่ตกเสาร์–อาทิตย์ (ไม่อยู่ในรายการ แต่ก็ไม่ใช่วันทำการ)
    for iso in ["2027-02-21", "2027-05-01", "2027-07-18", "2027-10-23", "2027-12-05"]:
        d = date.fromisoformat(iso)
        assert d.weekday() >= 5 and d not in _HOLIDAYS[2027] and not is_trading_day(d)
    for iso in ["2027-01-04", "2027-02-23", "2027-04-16", "2027-07-20", "2027-12-30"]:
        assert is_trading_day(date.fromisoformat(iso)), iso


def test_previous_trading_day_across_new_year_2027():
    # 4 ม.ค. 2027 (จ.) ← 1 ม.ค. (ศ. วันขึ้นปีใหม่) ← 31 ธ.ค. 2026 (พฤ. วันสิ้นปี) → 30 ธ.ค. 2026 (พ.)
    assert previous_trading_day(date(2027, 1, 4)) == date(2026, 12, 30)
    assert previous_trading_day(date(2027, 4, 16)) == date(2027, 4, 12)   # สงกรานต์ 13–15
    assert previous_trading_day(date(2027, 5, 5)) == date(2027, 4, 30)    # 3 ชดเชย + 4 ฉัตรมงคล
    assert previous_trading_day(date(2027, 12, 7)) == date(2027, 12, 3)   # 6 ชดเชย ร.9


# ---- H17: เทียบกับ lib/setHolidays.ts --------------------------------------------------------------

def _ts_text(holidays, special) -> str:
    """ข้อความรูปแบบเดียวกับ stockdesk lib/setHolidays.ts (มีคอมเมนต์ไทย + URL ในคอมเมนต์)"""
    lines = ["// คัดลอกจาก lekkung-data-engine tools/core/set_holidays.py — แก้ที่นั่นต้องแก้ที่นี่ด้วย",
             "// ที่มา 2027: https://www.set.or.th/en/about/event-calendar/holiday?year=2027",
             "", "const HOLIDAYS: Record<number, string[]> = {"]
    for y in sorted(holidays):
        lines.append(f"  {y}: [")
        for d in sorted(holidays[y]):
            lines.append(f"    '{d.strftime('%m-%d')}', // วันหยุด")
        lines.append("  ],")
    lines.append("};")
    lines.append("")
    lines.append("// วันหยุดพิเศษ")
    lines.append("const SPECIAL = [" + ", ".join(f"'{d.isoformat()}'" for d in sorted(special)) + "];")
    lines.append("")
    lines.append("export function hasHolidayCalendar(year: number): boolean { return year in HOLIDAYS; }")
    return "\n".join(lines) + "\n"


def _repo(tmp_path: Path, text) -> "health.Git":
    """git repo ชั่วคราว (เหมือน stockdesk_repo ของ daily-scan) · text=None = ไม่มีไฟล์ .ts"""
    repo = tmp_path / "stockdesk_repo"
    (repo / "lib").mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    if text is not None:
        (repo / "lib" / "setHolidays.ts").write_text(text, encoding="utf-8")
    (repo / "README.md").write_text("x", encoding="utf-8")
    run("add", ".")
    run("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "fixture")
    return health.Git(repo, "HEAD")


def test_h17_parse_real_format_roundtrip():
    parsed = health.parse_ts_holidays(_ts_text(_HOLIDAYS, SPECIAL))
    assert parsed is not None
    hol, spec = parsed
    assert {y: set(v) for y, v in hol.items()} == {y: set(v) for y, v in _HOLIDAYS.items()}
    assert spec == set(SPECIAL)


def test_h17_same_lists_pass(tmp_path):
    (row,) = health.check_h17(_repo(tmp_path, _ts_text(_HOLIDAYS, SPECIAL)))
    assert row[0] == "H17" and row[2] is True and "2027" in row[3]


def test_h17_day_missing_in_ts_warns_with_date(tmp_path):
    hol = {y: set(v) for y, v in _HOLIDAYS.items()}
    hol[2027].discard(date(2027, 5, 20))
    (row,) = health.check_h17(_repo(tmp_path, _ts_text(hol, SPECIAL)))
    assert row[2] == "WARN" and "missing in .ts: 2027-05-20" in row[3]


def test_h17_extra_day_and_missing_year_in_ts_warn(tmp_path):
    hol = {2026: set(_HOLIDAYS[2026]) | {date(2026, 12, 30)}}   # ไม่มีปี 2027 + เกินมา 1 วัน
    (row,) = health.check_h17(_repo(tmp_path, _ts_text(hol, SPECIAL)))
    assert row[2] == "WARN"
    assert "extra in .ts: 2026-12-30" in row[3] and "2027-01-01" in row[3] and "calendar years" in row[3]


def test_h17_special_mismatch_warns(tmp_path):
    (row,) = health.check_h17(_repo(tmp_path, _ts_text(_HOLIDAYS, set())))
    assert row[2] == "WARN" and "missing in .ts: 2026-10-16" in row[3]


def test_h17_no_file_warns_not_fail(tmp_path):
    (row,) = health.check_h17(_repo(tmp_path, None))
    assert row[2] == "WARN" and "not found" in row[3]


def test_h17_no_repo_at_all_warns(tmp_path):
    (row,) = health.check_h17(health.Git(tmp_path / "missing_repo", "origin/main"))
    assert row[2] == "WARN" and "not found" in row[3]


def test_h17_unparseable_file_warns(tmp_path):
    (row,) = health.check_h17(_repo(tmp_path, "export const nothing = 1;\n"))
    assert row[2] == "WARN" and "format changed" in row[3]


def test_h17_runs_in_main_and_workflow_reads_full_checkout():
    src = (ROOT / "scripts" / "health_check.py").read_text(encoding="utf-8")
    assert "results += check_h17(git)" in src
    wf = (ROOT / ".github" / "workflows" / "daily-scan.yml").read_text(encoding="utf-8")
    # checkout เต็มของ stockdesk_repo (ไม่ใช่ sparse) อยู่ก่อน health check → lib/setHolidays.ts อ่านได้
    full = wf.index("path: stockdesk_repo")
    assert wf.index("name: Data health check") > full
    block = wf[wf.rindex("- name:", 0, full):full]
    assert "sparse-checkout" not in block


def test_every_listed_year_is_weekdays_only():
    for y, days in _HOLIDAYS.items():
        assert all(d.year == y and d.weekday() < 5 for d in days), y
    assert all(d.weekday() < 5 for d in SPECIAL)
    # ไม่มีวันซ้ำกันระหว่าง SPECIAL กับรายการปกติ
    assert not (set(SPECIAL) & {d for v in _HOLIDAYS.values() for d in v})


# ---- 2026: วันหยุดราชการที่ SET เปิด (แก้ 2026-12-08) -------------------------------------------------

@pytest.mark.parametrize("iso", ["2026-05-13", "2026-07-30"])
def test_2026_government_only_holidays_are_trading_days(iso):
    """พืชมงคล / เข้าพรรษา: หยุดแค่ราชการ SET เปิด (SET_INDEX มีแท่ง + ข่าวสรุปตลาดวันนั้น)"""
    d = date.fromisoformat(iso)
    assert d not in _HOLIDAYS[2026] and d not in SPECIAL
    assert is_trading_day(d) is True
    assert holiday_gate(d)[0] is False


def test_2026_around_khao_phansa():
    assert not is_trading_day(date(2026, 7, 28)) and not is_trading_day(date(2026, 7, 29))
    assert previous_trading_day(date(2026, 7, 31)) == date(2026, 7, 30)
    assert previous_trading_day(date(2026, 7, 30)) == date(2026, 7, 27)
    assert previous_trading_day(date(2026, 5, 14)) == date(2026, 5, 13)
    assert len(_HOLIDAYS[2026]) == 19  # 21 - พืชมงคล - เข้าพรรษา


def test_2026_12_16_special_closure():
    """ตลท. แจ้ง 20 พ.ย. 69: SET/mai/TFEX/LiVEx หยุดพิเศษ 16 ธ.ค. 69 (พระราชพิธีถวายพระเพลิงพระบรมศพ)"""
    d = date(2026, 12, 16)
    assert d in SPECIAL and is_trading_day(d) is False
    assert holiday_gate(d)[0] is True
    assert previous_trading_day(date(2026, 12, 17)) == date(2026, 12, 15)
