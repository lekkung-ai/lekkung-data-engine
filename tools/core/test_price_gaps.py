"""รูกลางไฟล์ราคาหุ้นรายตัว (tools/core/price_gaps.py) + health_check H16 — ข้อมูลปลอมทั้งหมด (ไม่ต่อเครือข่าย)

    python -m pytest tools/core/test_price_gaps.py
"""
import importlib.util
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.core import price_gaps as pg  # noqa: E402


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


health = _load("health_check_gaps", "scripts/health_check.py")

IDX = [d.date() for d in pd.bdate_range("2026-06-01", "2026-12-04")]  # "SET_INDEX" (ไม่มีวันหยุดในชุดทดสอบ)
KW = dict(window=60, min_missing=1, fresh_lag=2, wide_share=0.10)


def frame(days, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    n = len(days)
    close = 10 + np.cumsum(rng.normal(0, 0.05, n))
    return pd.DataFrame({"Open": close, "High": close + 0.1, "Low": close - 0.1, "Close": close,
                         "Volume": rng.integers(1000, 5000, n)}, index=pd.DatetimeIndex(pd.to_datetime(days)))


def normal_universe(n=20):
    return {f"N{i:02d}": frame(IDX, seed=i) for i in range(n)}


# ---- detector ---------------------------------------------------------------------------------------------

def test_gappy_stock_is_found_with_its_missing_dates():
    frames = normal_universe()
    holes = IDX[-40:-30]
    frames["GAPPY"] = frame([d for d in IDX if d not in holes])
    scan = pg.detect_gaps(frames, IDX, **KW)
    assert list(scan.gaps) == ["GAPPY"]
    assert scan.gaps["GAPPY"] == holes
    assert scan.checked == 21 and not scan.stale and not scan.market_wide
    assert len(scan.window) == 60 and scan.window[-1] == IDX[-1]


def test_complete_universe_has_no_gaps():
    scan = pg.detect_gaps(normal_universe(), IDX, **KW)
    assert scan.gaps == {} and scan.market_wide == {}


def test_ipo_counts_only_from_its_first_row():
    frames = normal_universe()
    frames["IPO"] = frame(IDX[-25:])                       # เข้าตลาดกลางหน้าต่าง ครบตั้งแต่วันแรก
    frames["IPOGAP"] = frame([d for d in IDX[-25:] if d != IDX[-10]])
    scan = pg.detect_gaps(frames, IDX, **KW)
    assert "IPO" not in scan.gaps
    assert scan.gaps["IPOGAP"] == [IDX[-10]]


def test_stale_latest_bar_is_not_counted_but_listed():
    frames = normal_universe()
    frames["OLD"] = frame(IDX[:-3])                        # แท่งล่าสุดช้า 3 วันทำการ (> fresh_lag 2)
    frames["LAG2"] = frame(IDX[:-2])                       # ช้า 2 วัน = ยังสด → 2 วันท้ายนับเป็นรู
    scan = pg.detect_gaps(frames, IDX, **KW)
    assert scan.stale == {"OLD": IDX[-4]}
    assert "OLD" not in scan.gaps
    assert scan.gaps["LAG2"] == IDX[-2:]


def test_market_wide_missing_day_is_not_a_per_stock_gap():
    frames = normal_universe()
    day = IDX[-20]
    for t in ("N00", "N01", "N02"):                        # 3/21 = 14% ไม่มีแถว → ทั้งตลาด
        frames[t] = frames[t].drop(pd.Timestamp(day))
    frames["GAPPY"] = frame([d for d in IDX if d not in (day, IDX[-5])])
    scan = pg.detect_gaps(frames, IDX, **KW)
    assert scan.market_wide == {day: (4, 21)}
    assert list(scan.gaps) == ["GAPPY"] and scan.gaps["GAPPY"] == [IDX[-5]]


def test_no_set_index_means_no_scan():
    scan = pg.detect_gaps(normal_universe(), [], **KW)
    assert scan.window == [] and scan.gaps == {} and scan.checked == 0


def test_min_missing_threshold():
    frames = normal_universe()
    frames["ONE"] = frame([d for d in IDX if d != IDX[-7]])
    assert "ONE" in pg.detect_gaps(frames, IDX, **KW).gaps
    assert "ONE" not in pg.detect_gaps(frames, IDX, **{**KW, "min_missing": 2}).gaps


# ---- payload + H16 ----------------------------------------------------------------------------------------

SETTINGS = {"window_days": 60, "min_missing_days": 1, "fresh_lag_days": 2, "market_wide_share": 0.1}


def write_payload(tmp_path, items, scan=None, **kw) -> Path:
    scan = scan or pg.GapScan(window=IDX[-60:], checked=880)
    p = tmp_path / "price_gaps.json"
    pg.write_json(p, pg.build_payload(scan, items, settings={**SETTINGS, "tv_fetch_cap": 15}, reference_date=IDX[-1], **kw))
    return p


def test_payload_has_generated_at_and_counts(tmp_path):
    items = [pg.gap_item("BANPU", IDX[-85:], type_=pg.YAHOO_MISSING, forced=True, tv_traded_days=85,
                         source_used="tradingview", refill="ok")]
    d = pg.read_json(write_payload(tmp_path, items))
    assert d["generated_at"] and d["reference_date"] == "2026-12-04"
    assert d["yahoo_missing_count"] == 1 and d["refill_failed_count"] == 0
    assert d["items"][0]["missing_days"] == 85 and len(d["items"][0]["missing_dates"]) == pg.MAX_DATES_LISTED


def test_h16_missing_file_warns(tmp_path):
    (row,) = health.check_h16(tmp_path / "nope.json", IDX[-1])
    assert row[0] == "H16" and row[2] == "WARN"


def test_h16_clean_passes_and_no_trading_does_not_warn(tmp_path):
    items = [pg.gap_item("ISSARA", IDX[-6:], type_=pg.NO_TRADING, tv_traded_days=0)]
    (row,) = health.check_h16(write_payload(tmp_path, items), IDX[-1])
    assert row[2] is True and "ISSARA" in row[3]


def test_h16_refill_failure_warns(tmp_path):
    items = [pg.gap_item("BANPU", IDX[-10:], type_=pg.YAHOO_MISSING, forced=True, source_used="yahoo_gappy",
                         refill="failed", note="TradingView: timeout")]
    (row,) = health.check_h16(write_payload(tmp_path, items), IDX[-1])
    assert row[2] == "WARN" and "BANPU" in row[3]


def test_h16_over_cap_warns(tmp_path):
    items = [pg.gap_item(f"S{i}", IDX[-3:], type_=pg.UNCHECKED, refill="skipped_over_cap") for i in range(20)]
    (row,) = health.check_h16(write_payload(tmp_path, items, over_cap=True), IDX[-1])
    assert row[2] == "WARN" and "OVER CAP" in row[3]


def test_h16_recent_market_wide_day_warns(tmp_path):
    scan = pg.GapScan(window=IDX[-60:], checked=880, market_wide={IDX[-3]: (190, 880)})
    (row,) = health.check_h16(write_payload(tmp_path, [], scan=scan), IDX[-1])
    assert row[2] == "WARN" and str(IDX[-3]) in row[3]


def test_h16_scan_error_warns(tmp_path):
    p = tmp_path / "price_gaps.json"
    pg.write_json(p, {"generated_at": "2026-12-04T18:00:00+07:00", "error": "ValueError: x", "items": []})
    (row,) = health.check_h16(p, IDX[-1])
    assert row[2] == "WARN" and "ValueError" in row[3]
