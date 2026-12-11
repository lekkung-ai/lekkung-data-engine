"""Unit tests สำหรับ build_market_regime_history.py (ไฟสัญญาณย้อนหลังทุกวัน) + calculate_breadth.breadth_frames
รันด้วย pytest · SET จริงจาก fixtures/rs7/SET_INDEX_2026-11-27.csv · หุ้นสังเคราะห์ (ขึ้น/ลงเป็นเส้นตรง)
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
import build_market_regime_history as R  # noqa: E402
import build_overview as B  # noqa: E402
import calculate_breadth as cb  # noqa: E402
from scan_rs7 import read_set_index  # noqa: E402

FIX_SET = _HERE / "fixtures" / "rs7" / "SET_INDEX_2026-11-27.csv"
AS_OF = pd.Timestamp("2026-11-27")
DAYS = pd.bdate_range(end=AS_OF, periods=300)


def stock_csv(path: Path, close):
    close = np.asarray(close, dtype=float)
    df = pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995, "Close": close,
                       "Volume": 2_000_000.0}, index=DAYS)
    df.index.name = "Date"
    df.to_csv(path)


def make_env(tmp: Path, rising: bool = False):
    hist, sd = tmp / "hist", tmp / "sd"
    hist.mkdir()
    (sd / "data" / "history").mkdir(parents=True)
    line = np.linspace(5, 10, len(DAYS)) if rising else np.linspace(10, 5, len(DAYS))
    for i in range(6):
        stock_csv(hist / f"S{i}.csv", line * (1 + i / 100))
    s = read_set_index(FIX_SET)
    s = s[s.index <= AS_OF].reindex(DAYS).ffill()
    s.index.name = "Date"
    s.to_csv(hist / "SET_INDEX.csv")
    return hist, sd


def snapshot(sd: Path, day: str, rows):
    p = sd / "data" / "history" / day
    p.mkdir(parents=True, exist_ok=True)
    (p / "breadth.json").write_text(json.dumps({"set_index": [{"date": d, "volume": v} for d, v in rows]}))


def ds(i):
    return DAYS[i].strftime("%Y-%m-%d")


def test_red_on_2026_11_27_same_as_overview(tmp_path):
    hist, sd = make_env(tmp_path)
    out = R.build(hist, hist / "SET_INDEX.csv", sd, log=lambda *_: None)
    last = out["days"][-1]
    assert last["date"] == "2026-11-27" and out["as_of"] == "2026-11-27"
    assert (last["n_pass"], last["color"], last["phase"]) == (0, "red", "A")
    assert not (last["a"] or last["b"] or last["c"])
    assert out["format"] == 1 and out["generated_at"] and out["criteria"] == R.C.LIGHT


def test_every_day_equals_build_light_with_breadth_json_inputs(tmp_path):
    """ทุกวัน = build_light(SET ถึงวันนั้น, breadth แบบที่ calculate_breadth.main เขียนถ้ารันวันนั้น)"""
    hist, sd = make_env(tmp_path, rising=True)
    out = R.build(hist, hist / "SET_INDEX.csv", sd, log=lambda *_: None)
    assert len(out["days"]) == len(DAYS) - R.WARMUP_BARS
    closes = cb.load_universe_closes(hist)
    set_ov = read_set_index(hist / "SET_INDEX.csv")
    for row in out["days"][::7] + out["days"][-1:]:
        d = pd.Timestamp(row["date"])
        set_cb = cb.read_set_index_csv(hist / "SET_INDEX.csv")
        set_tr, br, _ = cb.breadth_frames(closes, set_cb[set_cb.index <= d])   # main() ณ วันนั้น
        ms = cb.classify_market_stage(br, set_tr["marker"].tolist())
        bj = {"market_stage": {"stage": ms["stage"], "dd_count_25d": ms["dd_count_25d"]},
              "breadth": [{"date": row["date"], "pct_above_ma50": float(br["pct_above_ma50"].iloc[-1]),
                           "pct_above_ma200": None}]}
        lt = B.build_light(set_ov[set_ov.index <= d], d, bj, [])
        assert (row["n_pass"], row["color"], row["stage"]) == (lt["n_pass"], lt["color"], ms["stage"])
        assert [row["a"], row["b"], row["c"]] == [c["pass"] for c in lt["checks"]]


def test_flag_own_snapshot_window_and_fallback(tmp_path):
    hist, sd = make_env(tmp_path)
    i0 = len(DAYS) - 40
    # snapshot ของวัน i0+5: วอลุ่ม 0 วัน i0 อยู่ใน 25 แท่งล่าสุด → ติดธง
    snapshot(sd, ds(i0 + 5), [(ds(i0 + k), 0 if k == 0 else 1) for k in range(6)])
    # snapshot ของวัน i0+35: 25 แท่งล่าสุดไม่มี 0 → ไม่ติดธง แม้ fallback จะเจอ (มี snapshot ของตัวเองแล้ว)
    snapshot(sd, ds(i0 + 35), [(ds(i0 + k), 1) for k in range(11, 36)])
    out = R.build(hist, hist / "SET_INDEX.csv", sd, log=lambda *_: None)
    flag = {x["date"]: x.get("flag") for x in out["days"]}
    assert flag[ds(i0 + 5)] == R.FLAG_VOLUME_ZERO
    assert flag[ds(i0 + 10)] == R.FLAG_VOLUME_ZERO          # ไม่มี snapshot · วัน i0 อยู่ใน 25 วันทำการล่าสุด
    assert flag[ds(i0 + 35)] is None                         # snapshot ของตัวเองบอกไม่มี 0
    assert flag[ds(i0 + 30)] is None                         # ไม่มี snapshot · วัน i0 เลย 25 วันแล้ว
    assert flag[ds(i0 - 1)] is None
    assert "flag" not in out["days"][0]


def test_no_stockdesk_history_no_flags_with_warning(tmp_path):
    hist, _ = make_env(tmp_path)
    out = R.build(hist, hist / "SET_INDEX.csv", tmp_path / "missing", log=lambda *_: None)
    assert not any(x.get("flag") for x in out["days"])
    assert any("ไม่มี flag" in w for w in out["warnings"])


def test_check_overview(tmp_path):
    out = {"days": [{"date": "2026-11-27", "n_pass": 0}]}
    ov = tmp_path / "overview.json"
    ov.write_text(json.dumps({"as_of": "2026-11-27", "light": {"n_pass": 0}}))
    assert R.check_overview(out, ov) is None
    ov.write_text(json.dumps({"as_of": "2026-11-27", "light": {"n_pass": 2}}))
    assert "ไม่ตรง" in R.check_overview(out, ov)
    ov.write_text(json.dumps({"as_of": "2026-11-30", "light": {"n_pass": 0}}))
    assert "เทียบ overview.json ไม่ได้" in R.check_overview(out, ov)
    assert "เทียบ overview.json ไม่ได้" in R.check_overview(out, tmp_path / "nope.json")


def test_main_writes_one_day_per_line_and_warns_on_mismatch(tmp_path, capsys):
    hist, sd = make_env(tmp_path)
    ov = tmp_path / "overview.json"
    ov.write_text(json.dumps({"as_of": "2026-11-27", "light": {"n_pass": 3}}))
    out_p = tmp_path / "out" / "market_regime_history.json"
    assert R.main(["--history-dir", str(hist), "--stockdesk-dir", str(sd), "--overview", str(ov),
                   "--out", str(out_p)]) == 0
    text = out_p.read_text(encoding="utf-8")
    data = json.loads(text)
    assert len(text.splitlines()) == len(data["days"]) + 2
    assert any("ไม่ตรง overview.json" in w for w in data["warnings"])
    assert "ไม่ตรง overview.json" in capsys.readouterr().out


def test_main_missing_set_index_writes_nothing_exit_0(tmp_path):
    hist, sd = make_env(tmp_path)
    (hist / "SET_INDEX.csv").unlink()
    out_p = tmp_path / "x.json"
    assert R.main(["--history-dir", str(hist), "--stockdesk-dir", str(sd), "--out", str(out_p)]) == 0
    assert not out_p.exists()


def test_breadth_frames_drops_thin_day():
    idx = pd.bdate_range("2026-01-01", periods=80)
    set_df = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1e9}, index=idx)
    closes = {f"T{i}": pd.Series(np.linspace(1, 2, 80), index=idx, name=f"T{i}") for i in range(10)}
    thin_day = idx[60]
    for i in range(8):
        closes[f"T{i}"] = closes[f"T{i}"].drop(thin_day)
    set_tr, br, thin = cb.breadth_frames(closes, set_df)
    assert thin == [thin_day.strftime("%Y-%m-%d")]
    assert thin_day not in set_tr.index and thin_day not in br.index and "marker" in set_tr.columns
    assert len(br) == len(set_tr) == 79
