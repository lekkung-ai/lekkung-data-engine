"""Unit tests: rs_line_same_day / rs_ma (tools/core/rs_line.py) + build_rs_line.py"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
from tools.core import rs_line as rsl  # noqa: E402
import build_rs_line as brl  # noqa: E402


def _csv(path: Path, dates, closes):
    pd.DataFrame({"Date": [d.strftime("%Y-%m-%d") for d in dates], "Open": closes, "High": closes,
                  "Low": closes, "Close": closes, "Volume": [1000] * len(closes)}).to_csv(path, index=False)


def test_same_day_division_and_skip_index_gap():
    d = pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07"])
    close = pd.Series([10.0, 11.0, 12.0], index=d)
    idx = pd.Series([100.0, 120.0], index=d[[0, 2]])     # ดัชนีไม่มี 6 ม.ค. → ข้ามวันนั้น (ไม่ ffill)
    rs = rsl.rs_line_same_day(close, idx)
    assert list(rs.index) == list(d[[0, 2]])
    assert rs.round(6).tolist() == [0.1, 0.1]


def test_rs_ma_30():
    rs = pd.Series(np.arange(1, 41, dtype=float))
    ma = rsl.rs_ma(rs)
    assert ma.iloc[:29].isna().all()
    assert ma.iloc[29] == np.mean(np.arange(1, 31))
    assert ma.iloc[-1] == np.mean(np.arange(11, 41))


def test_build_writes_aligned_series_and_skips_bad_file(tmp_path):
    dates = pd.bdate_range("2024-01-01", "2026-12-09")
    idx = np.linspace(1300, 1500, len(dates))
    _csv(tmp_path / "SET_INDEX.csv", dates, idx)
    px = np.linspace(10, 30, len(dates))
    _csv(tmp_path / "AAA.csv", dates, px)
    (tmp_path / "BAD.csv").write_text("not,a,price\nfile", encoding="utf-8")
    out = brl.build(tmp_path, tmp_path / "SET_INDEX.csv")
    assert out["as_of"] == "2026-12-09" and out["generated_at"]
    assert out["dates"][0] >= "2025-12-09" and out["dates"][0] < "2025-12-12" and out["dates"][-1] == "2026-12-09"  # 1 ปีปฏิทิน
    assert out["format"] == 2
    s = out["tickers"]["AAA"]
    assert len(s["rs"]) == len(out["dates"]) == len(s["ma"])
    assert all(isinstance(v, int) for v in s["rs"])
    assert max(abs(v) for v in s["rs"] + s["ma"] if v is not None) in range(1000, 10000)
    f = 10 ** -s["e"]
    want_rs = px[-1] / idx[-1]
    assert abs(s["rs"][-1] * f - want_rs) / want_rs < 1e-3     # ปัด 4 หลัก
    i_last = len(dates) - 1
    want_ma = np.mean(px[i_last - 29:] / idx[i_last - 29:])
    assert abs(s["ma"][-1] * f - want_ma) / want_ma < 1e-3
    assert "BAD" not in out["tickers"]


def test_scale_exp_four_digits():
    assert brl.scale_exp([0.012986, 0.009]) == 5            # 1298.6 → 1299
    assert brl.scale_exp([1.5, None]) == 3
    assert brl.scale_exp([0.5]) == 4                        # 5000
    assert brl.scale_exp([0.0099996]) == 5                  # 999.96 → ปัดเป็น 1000 ไม่ล้น
    assert brl.scale_exp([0.099996]) == 4                   # 999.96
    assert brl.scale_exp([0.9999996]) == 3                  # 9999.996 ปัดแล้วล้น 5 หลัก → ลด e (1000)
    assert brl.scale_exp([]) == 0 and brl.scale_exp([None]) == 0


def test_file_one_ticker_per_line_and_valid_json(tmp_path):
    out = {"generated_at": "x", "as_of": "2026-12-09", "dates": ["2026-12-09"],
           "tickers": {"AAA": {"e": 4, "rs": [1234], "ma": [None]}, "L&E": {"e": 3, "rs": [1000], "ma": [999]}}, "warnings": []}
    p = tmp_path / "rs_line.json"
    brl.write_json(out, p)
    txt = p.read_text(encoding="utf-8")
    assert json.loads(txt) == out
    lines = txt.splitlines()
    assert lines[1].startswith('"AAA":') and lines[2].startswith('"L&E":') and len(lines) == 4
    brl.write_json({**out, "tickers": {}}, p)
    assert json.loads(p.read_text(encoding="utf-8"))["tickers"] == {}


def test_missing_index_file_gives_empty_file_and_exit_0(tmp_path):
    outp = tmp_path / "out" / "rs_line.json"
    rc = brl.main(["--history-dir", str(tmp_path), "--out", str(outp)])
    assert rc == 0
    d = json.loads(outp.read_text(encoding="utf-8"))
    assert d["tickers"] == {} and d["generated_at"] and d["warnings"] and d["format"] == 2


def test_no_trading_days_have_no_point(tmp_path):
    """วันที่ Volume ≤ 0 และราคาเท่าวันก่อน (พัก SP · ราคาแช่แข็ง) → ไม่มีจุดบนเส้น · MA30 นับเฉพาะวันที่มีซื้อขาย
    Volume 0 แต่ราคาขยับ (วอลุ่ม Yahoo ผิด) → ยังมีจุด"""
    dates = pd.bdate_range("2025-06-02", "2026-12-09")
    idx = np.linspace(1300, 1500, len(dates))
    _csv(tmp_path / "SET_INDEX.csv", dates, idx)
    px = np.linspace(10, 30, len(dates))
    vol = np.full(len(dates), 1000)
    sp = slice(len(dates) - 20, len(dates) - 10)       # พัก 10 วัน
    px[sp] = px[len(dates) - 21]
    vol[sp] = 0
    bad_vol = len(dates) - 5                             # วอลุ่ม 0 แต่ราคาขยับ → เก็บ
    vol[bad_vol] = 0
    pd.DataFrame({"Date": [d.strftime("%Y-%m-%d") for d in dates], "Open": px, "High": px, "Low": px,
                  "Close": px, "Volume": vol}).to_csv(tmp_path / "SPX.csv", index=False)
    out = brl.build(tmp_path, tmp_path / "SET_INDEX.csv")
    s, ds = out["tickers"]["SPX"], out["dates"]
    sp_days = {d.strftime("%Y-%m-%d") for d in dates[sp]}
    assert all(s["rs"][i] is None and s["ma"][i] is None for i, d in enumerate(ds) if d in sp_days)
    assert s["rs"][-1] is not None
    assert s["rs"][ds.index(dates[bad_vol].strftime("%Y-%m-%d"))] is not None
    assert s["rs"][ds.index(dates[sp][0].strftime("%Y-%m-%d"))] is None   # วันแรกที่พัก: ราคาเท่าวันก่อนแล้ว
    f = 10 ** -s["e"]
    traded = [i for i in range(len(dates)) if vol[i] > 0 or i == bad_vol]
    want_ma = np.mean([px[i] / idx[i] for i in traded[-30:]])
    assert abs(s["ma"][-1] * f - want_ma) / want_ma < 1e-3
