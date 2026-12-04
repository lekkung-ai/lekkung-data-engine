"""sec_freshness (health_check H15) — ข้อมูลปลอมทั้งหมด ไม่ต่อเครือข่าย

    python -m pytest tools/core/test_sec_freshness.py
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.core.sec_freshness import has_real_rows, sec_status, trading_days_after  # noqa: E402

ROW = {"rows": [{"ชื่อบริษัท": "PTT"}]}
EMPTY_OK = {"rows": [], "fetched_ok": True}
PLACEHOLDER = {"rows": [{"col0": "ไม่พบข้อมูล"}]}


def test_has_real_rows():
    assert has_real_rows(ROW)
    assert not has_real_rows(EMPTY_OK)
    assert not has_real_rows(PLACEHOLDER)
    assert not has_real_rows(None)
    assert not has_real_rows({"rows": "x"})


def test_trading_days_skip_weekend_and_holiday():
    # 2026-12-04 ศุกร์ · 7 ธ.ค. (ชดเชยวันพ่อ) และ 10 ธ.ค. (วันรัฐธรรมนูญ) เป็นวันหยุด SET
    assert trading_days_after(date(2026, 12, 4), date(2026, 12, 7)) == 0
    assert trading_days_after(date(2026, 12, 4), date(2026, 12, 10)) == 2
    assert trading_days_after(date(2026, 12, 4), date(2026, 12, 4)) == 0


def test_real_gap_2026_11_10_is_stale():
    snaps = {"2026-11-09": ROW, "2026-11-10": ROW}
    st = sec_status(snaps, date(2026, 12, 3))
    assert st["latest_rows"] == "2026-11-10" and st["latest_fetch"] == "2026-11-10"
    assert st["age"] == 17 and st["stale"]


def test_quiet_days_fetched_ok_are_not_failures_but_still_count_toward_age():
    snaps = {"2026-12-01": ROW, "2026-12-02": EMPTY_OK, "2026-12-03": EMPTY_OK}
    st = sec_status(snaps, date(2026, 12, 3))
    assert st["latest_rows"] == "2026-12-01" and st["latest_fetch"] == "2026-12-03"
    assert st["age"] == 2 and not st["stale"]


def test_boundary_three_days_ok_four_warn():
    snaps = {"2026-11-27": ROW}
    assert not sec_status(snaps, date(2026, 12, 2))["stale"]   # 30/11, 1/12, 2/12 = 3
    assert sec_status(snaps, date(2026, 12, 3))["stale"]       # 4


def test_no_snapshot_at_all_is_stale_and_newer_than_due_is_fresh():
    assert sec_status({}, date(2026, 12, 3))["stale"]
    st = sec_status({"2026-12-04": ROW, "2026-12-03": None}, date(2026, 12, 3))
    assert st["latest_rows"] == "2026-12-04" and st["age"] == 0 and not st["stale"]


def test_sec_due_date_d_plus_1():
    from datetime import datetime
    from tools.core.sec_freshness import sec_due_date
    bkk = lambda *a: datetime(*a)  # noqa: E731  (naive = already Bangkok time)
    assert sec_due_date(bkk(2026, 12, 4, 9, 59)) == date(2026, 12, 2)
    assert sec_due_date(bkk(2026, 12, 4, 18, 30)) == date(2026, 12, 3)   # daily-scan health check time
    assert sec_due_date(bkk(2026, 12, 7, 18, 30)) == date(2026, 12, 3)   # 7 Dec holiday
    assert sec_due_date(bkk(2026, 12, 8, 18, 30)) == date(2026, 12, 4)
    assert sec_due_date(bkk(2026, 12, 11, 18, 30)) == date(2026, 12, 9)  # 10 Dec holiday
