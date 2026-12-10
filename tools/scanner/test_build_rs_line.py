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
    assert out["dates"][0] >= "2024-12-09" and out["dates"][-1] == "2026-12-09"   # 2 ปีปฏิทิน
    s = out["tickers"]["AAA"]
    assert len(s["rs"]) == len(out["dates"]) == len(s["ma"])
    assert s["rs"][-1] == brl._sig(px[-1] / idx[-1])
    i_last = len(dates) - 1
    assert abs(s["ma"][-1] - np.mean(px[i_last - 29:] / idx[i_last - 29:])) < 1e-6
    assert "BAD" not in out["tickers"]


def test_missing_index_file_gives_empty_file_and_exit_0(tmp_path):
    outp = tmp_path / "out" / "rs_line.json"
    rc = brl.main(["--history-dir", str(tmp_path), "--out", str(outp)])
    assert rc == 0
    d = json.loads(outp.read_text(encoding="utf-8"))
    assert d["tickers"] == {} and d["generated_at"] and d["warnings"]
