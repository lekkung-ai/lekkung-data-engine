"""Unit tests สำหรับ scan_luk.py — series สังเคราะห์ (pytest หรือ `python test_scan_luk.py`)"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
import scan_luk as L  # noqa: E402
from luk_config import LUK_CONFIG as CFG, LUK_STRATEGY as SCFG  # noqa: E402
from vcp import thai_tick  # noqa: E402

N = 160


def path(points, n=N):
    xs, ys = zip(*points)
    return np.interp(np.arange(n), xs, ys)


def frame(close, vol=1_000_000.0, spread=0.01, opens=None, start="2025-01-01"):
    close = np.asarray(close, float)
    v = np.full(len(close), vol) if np.isscalar(vol) else np.asarray(vol, float)
    o = close.copy() if opens is None else np.asarray(opens, float)
    return pd.DataFrame({"Open": o, "High": np.maximum(close, o) * (1 + spread), "Low": np.minimum(close, o) * (1 - spread),
                         "Close": close, "Volume": v}, index=pd.bdate_range(start, periods=len(close)))


def arr(df):
    return L.stock_arrays(df, CFG), len(df) - 1


# ───────────────────────────────────────────── tick / stop
def test_long_stop_at_least_three_ticks_for_5_to_25_baht():
    for price in np.arange(5.0, 25.0, 0.35):
        r = L.long_risk(close=price, high=price * 1.005, low=price * 0.995, risk_pct=0.3)
        t = thai_tick(r["entry_trigger"])
        assert r["stop_ticks"] >= CFG["min_stop_ticks"], (price, r)
        assert r["entry_trigger"] - r["stop_price"] >= CFG["min_stop_ticks"] * t - 1e-9
        assert r["stop_pct"] >= CFG["intraday_stop_pct"]


def test_entry_trigger_is_high_plus_one_tick_on_tick_grid():
    r = L.long_risk(close=10.0, high=10.1, low=9.9, risk_pct=0.3)
    assert r["entry_trigger"] == 10.2                    # tick 0.10
    r2 = L.long_risk(close=108.0, high=108.255, low=107.0, risk_pct=0.3)
    assert r2["entry_trigger"] == 109.0                  # ราคาปรับปันผล 108.255 → ปัดขึ้น 108.5 + tick 0.5
    assert r["size_pct_intraday_stop"] <= CFG["max_position_pct"]


# ───────────────────────────────────────────── setups
def test_long_pullback_into_ema():
    c = path([(0, 40), (N - 6, 100), (N - 1, 97.5)])
    df = frame(c)
    x, i = arr(df)
    r = L.long_pullback(x, i, CFG)
    assert r is not None and r["setup"] == "LONG_PULLBACK" and r["side"] == "long"
    assert r["ref_name"] in ("EMA9", "EMA21", "AVWAP")
    # ไม่ได้ย่อ (ทำ high วันนี้) → ไม่ใช่
    x2, i2 = arr(frame(path([(0, 40), (N - 1, 100)])))
    assert L.long_pullback(x2, i2, CFG) is None


def test_episodic_pivot_gap_and_volume():
    c = np.full(N, 10.0)
    c[-1] = 11.2
    o = c.copy()
    o[-1] = 10.9                                         # gap +9%
    v = np.full(N, 1_000_000.0)
    v[-1] = 5_000_000
    x, i = arr(frame(c, v, opens=o))
    r = L.episodic_pivot(x, i, CFG)
    assert r and r["setup"] == "EPISODIC_PIVOT" and r["ref_name"] == "OPEN"
    v[-1] = 2_000_000                                    # วอลุ่ม 2 เท่า < 3
    x, i = arr(frame(c, v, opens=o))
    assert L.episodic_pivot(x, i, CFG) is None


def test_short_weak_bounce():
    # ผู้นำ (ขึ้นแรง 6 เดือน) → หลุด EMA21 พร้อมวอลุ่มเมื่อ 8 แท่งก่อน → ลงต่อถึง low 3 แท่งก่อน → เด้งเบาๆ
    c = path([(0, 40), (N - 9, 100)])
    c[N - 8:] = [93, 88, 85, 83, 81, 82.5, 83.5, 84.5]
    v = np.full(N, 1_000_000.0)
    v[N - 8] = 2_500_000
    v[N - 3:] = 600_000
    x, i = arr(frame(c, v, spread=0.02))
    r = L.short_weak_bounce(x, i, CFG)
    assert r and r["side"] == "weak" and r["setup"] == "SHORT_WEAK_BOUNCE"


def test_parabolic_short_uses_pre_run_adr_for_distance():
    c = np.full(N, 10.0)
    c[-7:] = [10.4, 10.9, 11.6, 12.5, 13.4, 14.4, 15.5]   # 7/7 แท่งขึ้น · +43% ใน 5 วัน
    x, i = arr(frame(c, spread=0.005))
    r = L.parabolic_short(x, i, CFG)
    assert r and r["side"] == "weak"
    pre = 0.005 * 2 / 0.995                              # base: High/Low − 1 = (1.005/0.995 − 1)
    expect = (15.5 - x["e9"][i]) / (pre * 15.5)
    assert abs(r["dist_ref_adr"] - round(expect, 2)) < 0.02
    assert f"{expect:.1f}" in r["note"]                  # note กับ dist_ref_adr ใช้ ADR ก่อนวิ่งตัวเดียวกัน


# ───────────────────────────────────────────── filters / regime / themes
def test_filters_without_market_cap():
    x, i = arr(frame(np.full(N, 10.0), vol=10_000_000, spread=0.02))   # มูลค่า 100 ลบ. ADR ~4%
    assert L.passes_filters(x, i, CFG) == {"price": True, "value20": True, "adr": True}
    x, i = arr(frame(np.full(N, 10.0), vol=10_000_000, spread=0.005))  # ADR ~1%
    assert L.passes_filters(x, i, CFG)["adr"] is False
    x, i = arr(frame(np.full(N, 1.5), vol=100_000_000, spread=0.02))   # ราคา < 2
    assert L.passes_filters(x, i, CFG) == {"price": False, "value20": False, "adr": False}
    assert not any("mcap" in k or "market_cap" in k for k in CFG)


def test_regime_long_and_short():
    up = [arr(frame(path([(0, 50), (N - 1, 100)]))) for _ in range(5)]
    set_up = pd.Series(path([(0, 1300), (N - 1, 1600)]), index=pd.bdate_range("2025-01-01", periods=N))
    r = L.regime(up, set_up, CFG)
    assert r["mode"] == "LONG" and r["suggested_risk_pct"] == CFG["risk_pct"]
    dn = [arr(frame(path([(0, 100), (N - 1, 50)]))) for _ in range(5)]
    set_dn = pd.Series(path([(0, 1600), (N - 1, 1300)]), index=set_up.index)
    r = L.regime(dn, set_dn, CFG)
    assert r["mode"] == "SHORT" and r["set"]["above_ema21"] is False
    mixed = L.regime(up, set_dn, CFG)
    assert mixed["mode"] in ("MIXED", "DEFENSIVE") and mixed["suggested_risk_pct"] == round(CFG["risk_pct"] * CFG["reg_half_risk_mult"], 3)


def test_theme_alerts_subsector_threshold():
    rows = [{"symbol": s, "subsector": "Electronic Components", "sector": "Technology"} for s in ("A", "B", "C")]
    rows += [{"symbol": "D", "subsector": None, "sector": "Industrials"}, {"symbol": "E", "subsector": "Banking", "sector": "Financials"}]
    a = L.theme_alerts(rows, CFG)
    assert a == [{"subsector": "Electronic Components", "count": 3, "symbols": ["A", "B", "C"]}]
    assert L.theme_alerts(rows[:2], CFG) == []


# ───────────────────────────────────────────── build end-to-end (ไฟล์สังเคราะห์)
def _write_history(d: Path):
    idx = pd.bdate_range("2025-01-01", periods=N)
    pd.DataFrame({"Open": path([(0, 1300), (N - 1, 1600)]), "High": path([(0, 1310), (N - 1, 1610)]),
                  "Low": path([(0, 1290), (N - 1, 1590)]), "Close": path([(0, 1300), (N - 1, 1600)]),
                  "Volume": 1e10}, index=idx).to_csv(d / "SET_INDEX.csv")
    # LEAD: leader pulling back (long) · WEAKP: parabolic (weak) · THIN: illiquid
    lead = frame(path([(0, 40), (N - 6, 100), (N - 1, 97.5)]), vol=2_000_000, spread=0.02)
    cp = np.full(N, 10.0); cp[-7:] = [10.4, 10.9, 11.6, 12.5, 13.4, 14.4, 15.5]
    para = frame(cp, vol=10_000_000, spread=0.02)
    thin = frame(path([(0, 40), (N - 1, 100)]), vol=1_000, spread=0.02)
    for name, df in (("LEAD", lead), ("WEAKP", para), ("THIN", thin)):
        df.to_csv(d / f"{name}.csv")
    pd.DataFrame({"Ticker": ["LEAD", "WEAKP", "THIN"], "RS_Rating": [99, 50, 98]}).to_csv(d / "rs.csv", index=False)


def test_build_end_to_end(tmp_path=None):
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _write_history(d)
        L.load_fund_tickers = lambda: {"FUNDX"}
        L.load_sector_map = lambda: {"LEAD": {"sector": "Technology", "subsector": "Electronic Components"}}
        out = L.build(d, d / "SET_INDEX.csv", d / "rs.csv", CFG, log=lambda *_: None)
        assert out["funnel"] == {"universe": 3, "price": 3, "value20": 2, "adr": 2}
        assert [l["symbol"] for l in out["leaders"]] == ["LEAD", "WEAKP"]
        assert [c["symbol"] for c in out["candidates"]] == ["LEAD"]
        assert [w["symbol"] for w in out["weak"]] == ["WEAKP"]
        assert not any(k.startswith("size") or k.startswith("stop") for k in out["weak"][0])     # ฝั่งอ่อนแรงไม่มีขนาด/stop
        c = out["candidates"][0]
        assert {"entry_trigger", "stop_price", "stop_ticks", "size_pct_daily_stop", "size_pct_intraday_stop"} <= set(c)
        assert out["regime"]["mode"] in ("LONG", "MIXED", "DEFENSIVE", "SHORT") and out["generated_at"]
        h = L.hits_from(out)
        assert h["generated_at"] and h["fields"][0] == "symbol" and len(h["rows"]) == 2
        L.write_json(out, d / "luk.json")
        assert json.load(open(d / "luk.json", encoding="utf-8"))["config"]["leader_top_n"] == CFG["leader_top_n"]


def test_build_never_crashes_without_set_index():
    with tempfile.TemporaryDirectory() as td:
        out = L.build(Path(td), Path(td) / "missing.csv", Path(td) / "rs.csv", CFG, log=lambda *_: None)
        assert out["candidates"] == [] and out["warnings"] and out["generated_at"]
        assert "strategy" in out and out["strategy"] is None


# ───────────────────────────────────────────── strategy (หน้าเฝ้าหุ้น)
STOCK_KEYS = {"symbol", "sector", "subsector", "rs_rating", "bucket", "bars", "close", "low", "adr_pct", "perf_1m",
              "ema9", "ema21", "ema50", "ema150", "squeeze_adr", "ext_adr", "run", "drawdown_pct", "trap",
              "group_excess_1m", "chart"}
CHART_KEYS = {"date", "open", "high", "low", "close", "ema9", "ema21", "ema50"}
UP, DOWN = [(0, 40), (299, 100)], [(0, 100), (299, 40)]


def liquid(points, n=300, start="2025-01-01"):
    return frame(path(points, n), vol=10_000_000, spread=0.02, start=start)


def strat(frames, cal=None, sector_flow=None, t2s=None, warnings=None):
    """build_strategy จาก {ticker: df} ที่มีแท่งวันล่าสุดของปฏิทิน"""
    cal = pd.bdate_range("2025-01-01", periods=300) if cal is None else cal
    arrays = {t: arr(df) for t, df in frames.items()}
    return L.build_strategy(arrays, {t: 50 for t in frames}, t2s or {}, cal, cal[-1],
                            [] if warnings is None else warnings, sector_flow or Path("no_such_sector_flow.json"))


def fl(offset, leading, mediocre, lagging):
    n = leading + mediocre + lagging
    return {"offset": offset, "counted": n, "leading": leading, "mediocre": mediocre, "lagging": lagging}


def test_strategy_bucket_edges():
    assert L._bucket(11, 10, 9) == "leading"
    assert L._bucket(10, 10, 9) == "mediocre"            # เท่ากับเส้นพอดี = ไม่เหนือ
    assert L._bucket(10, 9, 10) == "mediocre"
    assert L._bucket(10, 10, 10) == "lagging"
    assert L._bucket(8, 10, 9) == "lagging"
    assert L._bucket(float("nan"), 10, 9) is None


def test_strategy_short_history_is_null_and_not_counted():
    cal = pd.bdate_range("2025-01-01", periods=300)
    short = liquid([(0, 40), (148, 100)], 149, start=cal[-149])
    edge = liquid([(0, 40), (149, 100)], 150, start=cal[-150])
    s = strat({"SHORT": short, "EDGE": edge, "FULL": liquid(UP)}, cal)
    row = {r["symbol"]: r for r in s["stocks"]}
    assert len(row) == 3 and row["SHORT"]["bars"] == 149
    assert all(row["SHORT"][k] is None for k in ("bucket", "ema150", "run", "drawdown_pct", "trap"))
    assert row["SHORT"]["squeeze_adr"] is not None and row["SHORT"]["ext_adr"] is not None
    assert row["EDGE"]["bucket"] == "leading" and row["EDGE"]["trap"] is False
    assert [f["counted"] for f in s["flow"]] == [1, 1, 2]                 # EDGE ครบ 150 แท่งเฉพาะวันนี้
    assert s["market"] == "unknown"


def test_strategy_run_drawdown():
    assert L._run_drawdown([10, 8, 5]) == (1.0, -50.0)                    # ยอดอยู่แท่งแรก
    assert L._is_trap(1.0, -50.0) is False
    run, dd = L._run_drawdown([10, 5, 20, 12, 18])
    assert run == 4.0 and abs(dd + 40) < 1e-9
    assert L._run_drawdown([10, 5, 20, 12, 20]) == (4.0, 0.0)             # สูงเท่ากัน → วันล่าสุด
    assert L._run_drawdown([10, float("nan"), 20]) == (None, None)
    assert L._is_trap(None, None) is None
    # หน้าต่าง trap_win: ราคาต่ำก่อนหน้านั้นไม่นับ · ประวัติ 150–239 แท่งใช้เท่าที่มี
    c = np.r_[np.full(60, 5.0), path([(0, 40), (239, 80)], 240)]
    s = strat({"A": frame(c, vol=10_000_000, spread=0.02)})
    assert s["stocks"][0]["run"] == 2.0
    cal = pd.bdate_range("2025-01-01", periods=300)
    s = strat({"B": liquid([(0, 40), (199, 100)], 200, start=cal[-200])}, cal)
    assert s["stocks"][0]["run"] == 2.5 and s["stocks"][0]["trap"] is False


def test_strategy_trap_in_out_and_cleared_by_new_high():
    assert L._is_trap(2.0, -25.0) is True                                 # ขอบเกณฑ์พอดี = เข้า
    assert L._is_trap(1.99, -40.0) is False
    assert L._is_trap(5.0, -24.9) is False
    trapped = [(0, 20), (200, 100), (260, 65), (299, 80)]
    assert strat({"A": liquid(trapped)})["stocks"][0]["trap"] is True
    cleared = [(0, 20), (200, 100), (260, 65), (299, 101)]
    r = strat({"A": liquid(cleared)})["stocks"][0]
    assert r["trap"] is False and r["drawdown_pct"] == 0.0


def test_strategy_flow_ignores_future_bars():
    cal = pd.bdate_range("2025-01-01", periods=320)
    pts = {"A": [(0, 40), (250, 100), (299, 60), (319, 120)], "B": [(0, 100), (280, 40), (299, 90), (319, 30)]}
    full = {t: liquid(p, 320) for t, p in pts.items()}
    early = strat({t: df.iloc[:300] for t, df in full.items()}, cal[:300])
    late = strat(full, cal)
    a, b = early["flow"][-1], late["flow"][0]                             # วันเดียวกัน: วันนี้ของชุดสั้น = ย้อน 20 ของชุดยาว
    assert a["date"] == b["date"] and {k: v for k, v in a.items() if k != "offset"} == {k: v for k, v in b.items() if k != "offset"}


def test_strategy_flow_uses_set_calendar_not_stock_bars():
    cal = pd.bdate_range("2025-01-01", periods=300)
    gap = liquid(UP).drop(cal[[-3, -4, -6]])                              # ขาดแท่งบางวัน รวมวันย้อน 5
    s = strat({"FULL": liquid(UP), "GAP": gap}, cal)
    assert [f["date"] for f in s["flow"]] == [L._d(cal[-21]), L._d(cal[-6]), L._d(cal[-1])]
    assert [f["counted"] for f in s["flow"]] == [2, 1, 2]
    assert [f["offset"] for f in strat({"A": liquid(UP).iloc[-300:]}, cal[-10:])["flow"]] == [5, 0]   # ปฏิทินย้อนไม่ถึง 20


def test_strategy_market_four_states():
    m = L.strategy_market
    assert m([fl(5, 2, 0, 0), fl(0, 4, 0, 0)]) == "unknown"               # นับได้ 4 < 5
    assert m([]) == "unknown"
    assert m([fl(5, 1, 4, 0), fl(0, 2, 5, 3)]) == "weak"
    assert m([fl(5, 5, 5, 0), fl(0, 5, 5, 0)]) == "strong"                # 50% พอดี และเท่าเดิม
    assert m([fl(5, 1, 9, 0), fl(0, 4, 4, 2)]) == "mixed"                 # < 50%
    assert m([fl(5, 6, 2, 0), fl(0, 8, 4, 0)]) == "mixed"                 # จำนวนเพิ่ม 6→8 แต่สัดส่วนลด 75%→67%
    assert m([fl(0, 8, 2, 0)]) == "mixed"                                 # ไม่มีข้อมูล 5 วันก่อน
    assert m([fl(5, 0, 0, 0), fl(0, 8, 2, 0)]) == "mixed"
    # เทียบสัดส่วนที่ยังไม่ปัด: 667/1000 < 2/3 แม้ปัด 1 ตำแหน่งแล้วเท่ากัน (66.7)
    assert m([fl(5, 667, 333, 0), fl(0, 2 * 5, 5, 0)]) == "mixed"


def test_strategy_group_excess_from_sector_flow():
    cal = pd.bdate_range("2025-01-01", periods=300)
    t2s = {"A": {"sector": "Technology", "subsector": "Electronic Components"}, "M": {"sector": "Industrials"},
           "X": {"sector": "Services", "subsector": "Unknown Group"}}
    frames = {t: liquid(UP) for t in t2s}
    with tempfile.TemporaryDirectory() as td:
        fp = Path(td) / "sector_flow.json"

        def got(as_of):
            fp.write_text(json.dumps({"as_of": as_of, "subsectors": [
                {"subsector": "Electronic Components", "excess_1m": 6.38}]}), encoding="utf-8")
            return {r["symbol"]: r["group_excess_1m"] for r in strat(frames, cal, fp, t2s)["stocks"]}
        assert got(L._d(cal[-1])) == {"A": 6.38, "M": None, "X": None}
        assert got(L._d(cal[-2])) == {"A": None, "M": None, "X": None}    # as_of ไม่ตรง
        fp.write_text("not json", encoding="utf-8")
        assert all(r["group_excess_1m"] is None for r in strat(frames, cal, fp, t2s)["stocks"])
    s = strat(frames, cal, None, t2s)                                     # ไม่มีไฟล์
    assert all(r["group_excess_1m"] is None for r in s["stocks"])
    assert {r["symbol"]: r["subsector"] for r in s["stocks"]}["M"] is None


def test_strategy_one_bad_stock_is_skipped():
    w = []
    bad, i = arr(liquid(UP))
    bad = {**bad, "p1": None}
    cal = pd.bdate_range("2025-01-01", periods=300)
    s = L.build_strategy({"BAD": (bad, i), "OK": arr(liquid(UP))}, {}, {}, cal, cal[-1], w, Path("none.json"))
    assert [r["symbol"] for r in s["stocks"]] == ["OK"] and s["flow"][-1]["counted"] == 1
    assert len(w) == 1 and "BAD" in w[0]


def test_strategy_nonfinite_values_become_null():
    df = liquid(UP)
    df.iloc[-1, df.columns.get_loc("Open")] = np.nan
    s = strat({"A": df})
    assert s["stocks"][0]["chart"][-1]["open"] is None
    json.dumps(s, allow_nan=False, default=L._json_default)


def _run_main(d: Path) -> tuple[int, dict, dict]:
    code = L.main(["--history-dir", str(d), "--rs-file", str(d / "rs.csv"), "--out", str(d / "luk.json"),
                   "--hits-out", str(d / "luk_hits.json"), "--sector-flow", str(d / "sector_flow.json")])
    read = lambda n: json.load(open(d / n, encoding="utf-8"))  # noqa: E731
    return code, read("luk.json"), read("luk_hits.json")


def test_strategy_failure_never_breaks_luk_json():
    keep = L.build_strategy, L.load_fund_tickers, L.load_sector_map, L.build
    L.load_fund_tickers, L.load_sector_map = lambda: {"FUNDX"}, lambda: {}
    try:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_history(d)
            code, good, good_hits = _run_main(d)
            assert code == 0 and good["strategy"]["version"] == 1

            def boom(*_a, **_k):
                raise RuntimeError("boom")
            for fake in (boom, lambda *_a, **_k: {"x": float("nan")}, lambda *_a, **_k: {"x": object()}):
                L.build_strategy = fake
                code, out, hits = _run_main(d)
                assert code == 0 and out["strategy"] is None
                assert out["warnings"][:-1] == good["warnings"] and "strategy" in out["warnings"][-1]
                skip = ("generated_at", "strategy", "warnings")
                assert {k: v for k, v in out.items() if k not in skip} == {k: v for k, v in good.items() if k not in skip}
                assert hits["rows"] == good_hits["rows"] and hits["rows"]
            L.build = boom                                                # except ใน main()
            code, out, _ = _run_main(d)
            assert code == 0 and "strategy" in out and out["strategy"] is None
    finally:
        L.build_strategy, L.load_fund_tickers, L.load_sector_map, L.build = keep


def test_strategy_contract_and_config():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _write_history(d)
        keep = L.load_fund_tickers, L.load_sector_map
        L.load_fund_tickers, L.load_sector_map = lambda: {"FUNDX"}, lambda: {}
        try:
            code, out, _ = _run_main(d)
        finally:
            L.load_fund_tickers, L.load_sector_map = keep
    s = out["strategy"]
    assert set(s) == {"version", "as_of", "config", "market", "flow", "stocks"}
    assert s["config"] == SCFG and out["config"] == CFG and s["as_of"] == out["as_of"]
    assert len(s["stocks"]) == out["funnel"]["adr"] == 2
    for r in s["stocks"]:
        assert set(r) == STOCK_KEYS and len(r["chart"]) == SCFG["chart_bars"]
        assert all(set(b) == CHART_KEYS for b in r["chart"])
        assert r["chart"][-1]["date"] == s["as_of"] and r["chart"][-1]["close"] == r["close"]
    assert [f["offset"] for f in s["flow"]] == SCFG["flow_offsets"]
    assert all(set(f) == {"offset", "date", "counted", "leading", "mediocre", "lagging", "leading_pct"} for f in s["flow"])
    assert s["flow"][0]["counted"] == 0 and s["flow"][0]["leading_pct"] is None      # 160 แท่ง ย้อน 20 = 140 < 150


if __name__ == "__main__":
    fns = [v for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
    print(f"OK {len(fns)} tests")
