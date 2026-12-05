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
    frames["LAG2"] = frame(IDX[:-2])                       # ช้า 2 วัน = ยังสด · วันท้ายหลังแท่งล่าสุดไม่ใช่รู
    frames["LAG1HOLE"] = frame([d for d in IDX[:-1] if d != IDX[-9]])
    scan = pg.detect_gaps(frames, IDX, **KW)
    assert scan.stale == {"OLD": IDX[-4]}
    assert "OLD" not in scan.gaps and "LAG2" not in scan.gaps
    assert scan.gaps["LAG1HOLE"] == [IDX[-9]]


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


def test_h16_refilled_from_tradingview_passes(tmp_path):
    items = [pg.gap_item("BANPU", IDX[-60:], type_=pg.YAHOO_MISSING, forced=True, tv_traded_days=60,
                         source_used=pg.SRC_TV, refill="ok")]
    (row,) = health.check_h16(write_payload(tmp_path, items), IDX[-1])
    assert row[2] is True and "BANPU" in row[3]


def test_h16_scan_error_warns(tmp_path):
    p = tmp_path / "price_gaps.json"
    pg.write_json(p, {"generated_at": "2026-12-04T18:00:00+07:00", "error": "ValueError: x", "items": []})
    (row,) = health.check_h16(p, IDX[-1])
    assert row[2] == "WARN" and "ValueError" in row[3]


# ---- TradingView rows -> frame (ไม่ต่อเครือข่าย) ----------------------------------------------------------

def test_tv_bars_to_frame_keeps_volume_and_uses_bar_date():
    from tools.core.stock_tv_source import bars_to_frame, tv_symbol
    rows = [{"v": [1796263200, 13.0, 13.3, 12.9, 13.15, 25_000_000]},   # 2026-12-03 02:00 UTC (เปิดตลาดไทย)
            {"v": [1796349600, 13.1, 13.2, 12.9, 13.0, 18_000_000.0]},
            {"v": [1796436000, 0, 0, 0, 0, 0]},                         # ราคา 0 = แถวเสีย → ตัด
            {"v": [1796176800, 12.8, 13.0, 12.7, 12.9]}]                # ไม่มี volume → 0
    df = bars_to_frame(rows)
    assert [d.date() for d in df.index] == [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]
    assert list(df.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert df.loc["2026-12-03", "Close"] == 13.15 and df.loc["2026-12-03", "Volume"] == 25_000_000
    assert df.loc["2026-12-02", "Volume"] == 0
    assert tv_symbol("F&D") == "SET:F&D"


# ---- เติมจาก TradingView (unit) ---------------------------------------------------------------------------

TODAY = IDX[-1]


def tv_frame(days, seed=50, vol0=()) -> pd.DataFrame:
    df = frame(days, seed=seed)
    df.loc[[pd.Timestamp(d) for d in vol0], "Volume"] = 0
    return df


def refill(frames, scan, fetcher, *, forced=(), cap=15, prev=None, hist=None, universe=None):
    return pg.refill_from_tradingview(
        frames, scan, universe or list(frames) + list(forced), forced=forced, cap=cap, fetcher=fetcher,
        prev_sources=prev or {}, history_dir=hist or Path("."), today=TODAY, max_stale_bdays=5)


def counting(fetch):
    calls = []

    def f(t):
        calls.append(t)
        return fetch(t)
    return f, calls


def test_yahoo_missing_uses_whole_tradingview_series_never_spliced():
    frames = normal_universe()
    holes = IDX[-30:-20]
    frames["GAPPY"] = frame([d for d in IDX if d not in holes])
    frames["GAPPY"].loc[pd.Timestamp("2026-06-01"), "Close"] = 999.0   # ค่าเฉพาะของ Yahoo — ต้องไม่หลุดเข้าไฟล์
    tv = tv_frame(IDX[-120:])                                           # TV มีน้อยกว่า Yahoo (ไม่เติมช่วงเก่าจาก Yahoo)
    scan = pg.detect_gaps(frames, IDX, **KW)
    fetch, calls = counting(lambda t: tv)
    res = refill(frames, scan, fetch)
    assert calls == ["GAPPY"]
    out = res.replaced["GAPPY"]
    pd.testing.assert_frame_equal(out, tv)                              # ทั้งไฟล์ = TV ตรงทุกแถว
    assert (out["Close"] != 999.0).all() and out.index[0] == pd.Timestamp(IDX[-120])
    (item,) = res.items
    assert item["type"] == pg.YAHOO_MISSING and item["tv_traded_days"] == 10 and item["source_used"] == pg.SRC_TV
    assert item["refill"] == "ok" and res.sources == {"GAPPY": pg.SRC_TV}


def test_no_trading_keeps_yahoo_and_only_labels():
    frames = normal_universe()
    holes = IDX[-30:-27]
    frames["ILLIQ"] = frame([d for d in IDX if d not in holes])
    tv_missing = tv_frame([d for d in IDX if d not in holes[:2]], vol0=[holes[2]])   # TV ไม่มีแท่ง 2 วัน + Volume 0 1 วัน
    res = refill(frames, pg.detect_gaps(frames, IDX, **KW), lambda t: tv_missing)
    assert res.replaced == {} and res.sources == {} and res.to_stale == []
    (item,) = res.items
    assert item["type"] == pg.NO_TRADING and item["source_used"] == pg.SRC_YAHOO and item["refill"] == "not_needed"


def test_forced_ticker_with_stale_yahoo_is_refilled():
    frames = normal_universe()
    frames["BANPU"] = frame(IDX[:-80])                                  # Yahoo หยุดก่อน (แท่งล่าสุดไม่สด)
    tv = tv_frame(IDX[-85:])                                            # TV เริ่มหลังกลับมาซื้อขาย
    scan = pg.detect_gaps(frames, IDX, **KW)
    assert "BANPU" in scan.stale and "BANPU" not in scan.gaps
    res = refill(frames, scan, lambda t: tv, forced=["BANPU"])
    pd.testing.assert_frame_equal(res.replaced["BANPU"], tv)
    (item,) = res.items
    assert item["forced"] and item["type"] == pg.YAHOO_STOPPED and item["missing_days"] == 60
    assert item["detected_as"] == pg.STALE_TAIL


def test_forced_ticker_outside_universe_is_ignored():
    fetch, calls = counting(lambda t: tv_frame(IDX))
    res = refill(normal_universe(), pg.detect_gaps(normal_universe(), IDX, **KW), fetch, forced=["BANPU"],
                 universe=list(normal_universe()))
    assert calls == [] and res.items == []


def _prev_tv_file(hist: Path, ticker: str, last: date):
    hist.mkdir(exist_ok=True)
    frame([d for d in IDX if d <= last]).to_csv(hist / f"{ticker}.csv")


def test_tv_failure_uses_previous_tradingview_file_when_recent(tmp_path):
    frames = normal_universe()
    frames["GAPPY"] = frame([d for d in IDX if d not in IDX[-10:-8]])
    _prev_tv_file(tmp_path, "GAPPY", IDX[-2])                           # ไฟล์เดิมจาก TV ช้า 1 วันทำการ
    res = refill(frames, pg.detect_gaps(frames, IDX, **KW), lambda t: (_ for _ in ()).throw(TimeoutError("tv")),
                 prev={"GAPPY": pg.SRC_TV}, hist=tmp_path)
    assert res.to_stale == ["GAPPY"] and res.replaced == {}
    (item,) = res.items
    assert item["refill"] == "failed" and item["source_used"] == pg.SRC_TV_STALE and "TimeoutError" in item["note"]


def test_tv_failure_without_recent_tradingview_file_keeps_gappy_yahoo_and_says_so(tmp_path):
    frames = normal_universe()
    frames["GAPPY"] = frame([d for d in IDX if d not in IDX[-10:-8]])
    frames["OLDTV"] = frame([d for d in IDX if d not in IDX[-10:-8]])
    _prev_tv_file(tmp_path, "OLDTV", IDX[-10])                          # ไฟล์ TV เดิมเก่า 9 วันทำการ > 5
    res = refill(frames, pg.detect_gaps(frames, IDX, **KW), lambda t: (_ for _ in ()).throw(RuntimeError("down")),
                 prev={"OLDTV": pg.SRC_TV}, hist=tmp_path)
    assert res.to_stale == [] and res.replaced == {}
    assert {x["ticker"]: (x["source_used"], x["refill"], x["type"]) for x in res.items} == {
        "GAPPY": (pg.SRC_YAHOO_GAPPY, "failed", pg.UNCHECKED), "OLDTV": (pg.SRC_YAHOO_GAPPY, "failed", pg.UNCHECKED)}


def test_tradingview_older_than_yahoo_counts_as_failure():
    frames = normal_universe()
    frames["GAPPY"] = frame([d for d in IDX if d != IDX[-20]])
    res = refill(frames, pg.detect_gaps(frames, IDX, **KW), lambda t: tv_frame(IDX[:-3]))
    assert res.replaced == {} and res.items[0]["refill"] == "failed" and "older than Yahoo" in res.items[0]["note"]


def test_over_cap_fetches_nothing_and_warns():
    frames = normal_universe(40)
    for i in range(16):                                                 # 16 ตัวมีรูคนละวัน (ไม่ถึงเกณฑ์ทั้งตลาด)
        frames[f"G{i:02d}"] = frame([d for d in IDX if d != IDX[-2 - i]])
    scan = pg.detect_gaps(frames, IDX, **KW)
    assert len(scan.gaps) == 16 and not scan.market_wide
    fetch, calls = counting(lambda t: tv_frame(IDX))
    res = refill(frames, scan, fetch, forced=["BANPU"], universe=list(frames) + ["BANPU"])
    assert calls == [] and res.over_cap and res.fetch_count == 0 and res.replaced == {}
    status = {x["ticker"]: x["refill"] for x in res.items}
    assert status.pop("BANPU") == "failed" and set(status.values()) == {"skipped_over_cap"} and len(status) == 16


def test_next_sources_tracks_which_files_came_from_tradingview():
    prev = {"A": pg.SRC_TV, "B": pg.SRC_TV, "C": pg.SRC_TV}
    # A ถูกเขียนใหม่จาก Yahoo · B ไม่ถูกแตะ (ใช้ไฟล์ TV เดิม) · D เขียนจาก TV รอบนี้
    assert pg.next_sources(prev, tv_written=["D"], yahoo_written=["A", "X"]) == {
        "B": pg.SRC_TV, "C": pg.SRC_TV, "D": pg.SRC_TV}


# ---- ขั้นดาวน์โหลดทั้งขั้น (mock Yahoo / TradingView · ไม่ต่อเครือข่าย) ------------------------------------------

dl = _load("dl_history_gaps", "tools/core/2_download_history.py")


def _days(n: int):
    return [d.date() for d in pd.bdate_range(end=pd.Timestamp(date.today()), periods=n)]


def _env(tmp_path, monkeypatch, yahoo: dict, tv: dict, *, set_days, disable_gaps=False, prev_sources=None,
         old_files=None, forced=("BANPU",), symbol_sources=None):
    hist = tmp_path / "history"
    hist.mkdir(parents=True)
    syms = tmp_path / "active_symbols.csv"
    pd.DataFrame({"Ticker": sorted(set(yahoo) | set(tv))}).to_csv(syms, index=False)
    pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1},
                 index=pd.DatetimeIndex(pd.to_datetime(set_days))).to_csv(hist / "SET_INDEX.csv")
    for t, df in (old_files or {}).items():
        dl.add_indicator_columns(df).to_csv(hist / f"{t}.csv")
    if prev_sources:
        pg.write_sources(hist / "_price_sources.json", prev_sources)

    def fake_download(yf_tickers, **kw):
        got = {f"{t}.BK": yahoo[t] for t in (y[:-3] for y in yf_tickers) if t in yahoo}
        return pd.concat(got, axis=1) if got else pd.DataFrame()

    tv_calls = []

    def fake_tv(t):
        tv_calls.append(t)
        v = tv.get(t)
        if isinstance(v, Exception) or v is None:
            raise v or RuntimeError("symbol_error")
        return v

    monkeypatch.setattr(dl.yf, "download", fake_download)
    monkeypatch.setattr(dl, "retry_single_ticker_download", lambda t: None)
    monkeypatch.setattr(dl.time, "sleep", lambda s: None)
    monkeypatch.setattr(dl, "download_set_index", lambda: None)
    monkeypatch.setattr(dl, "update_set_index_volume", lambda d: None)
    monkeypatch.setattr(dl, "load_symbol_sources", lambda: ({t: "tv" for t in set(yahoo) | set(tv)}, True))
    monkeypatch.setattr(dl, "fetch_fundamentals", lambda t: (t, {}))
    monkeypatch.setattr(dl, "apply_growth_cache_fallback", lambda d: None)
    monkeypatch.setattr(dl, "apply_growth_freshness", lambda rows, tv_, today: None)
    monkeypatch.setattr(dl, "get_authenticated_session", lambda: (_ for _ in ()).throw(RuntimeError("no network")))
    monkeypatch.setattr("requests.post", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no network")))
    monkeypatch.setattr(dl, "fetch_tv_stock", fake_tv)
    for name, rel in [("SYMBOLS_FILE", syms.name), ("DAILY_FILE", "daily.csv"), ("SHORT_HISTORY_FILE", "short.json"),
                      ("MISSING_DATA_FILE", "missing.json"), ("PRICE_GAPS_FILE", "price_gaps.json")]:
        monkeypatch.setattr(dl, name, tmp_path / rel)
    monkeypatch.setattr(dl, "HISTORY_DIR", hist)
    monkeypatch.setattr(dl, "PRICE_SOURCES_FILE", hist / "_price_sources.json")
    monkeypatch.setattr(dl, "PRICE_FRESHNESS_FILE", tmp_path / "meta" / "price_freshness.json")
    monkeypatch.setattr(dl, "PRICE_GAP_TV_FORCED", list(forced))
    if symbol_sources is not None:
        monkeypatch.setattr(dl, "load_symbol_sources", lambda: ({**{t: "tv" for t in set(yahoo) | set(tv)},
                                                                 **symbol_sources}, True))
    if disable_gaps:  # พฤติกรรมก่อนมีตัวตรวจรู (ไว้เทียบไฟล์ทีละไบต์)
        monkeypatch.setattr(dl, "scan_price_gaps", lambda fresh, sf, tk, today: pg.RefillResult())
    dl.download_history_and_build_snapshot()
    return hist, tv_calls


def _universe(days):
    return {f"N{i:02d}": frame(days, seed=i) for i in range(20)}


def _read_bytes(hist: Path) -> dict:
    return {p.name: p.read_bytes() for p in hist.glob("*.csv") if p.name != "SET_INDEX.csv"}


def test_no_gaps_output_is_byte_identical(tmp_path, monkeypatch):
    days = _days(260)
    h_new, calls = _env(tmp_path / "new", monkeypatch, _universe(days), {}, set_days=days)
    h_old, _ = _env(tmp_path / "old", monkeypatch, _universe(days), {}, set_days=days, disable_gaps=True)
    assert calls == []
    assert _read_bytes(h_new) == _read_bytes(h_old) and len(_read_bytes(h_new)) == 20
    d = pg.read_json(tmp_path / "new" / "price_gaps.json")
    assert d["generated_at"] and d["gap_count"] == 0 and d["items"] == [] and d["checked_count"] == 20
    fr = json_load(tmp_path / "new" / "meta" / "price_freshness.json")
    assert fr["price_sources"] == {} and fr["tv_refilled_count"] == 0 and fr["price_source_default"] == "yahoo"


def json_load(p: Path) -> dict:
    import json
    return json.loads(p.read_text(encoding="utf-8"))


def test_end_to_end_refill_banpu_gappy_and_illiquid(tmp_path, monkeypatch):
    days = _days(260)
    yahoo = _universe(days)
    holes = days[-30:-20]
    yahoo["GAPPY"] = frame([d for d in days if d not in holes], seed=70)
    yahoo["ILLIQ"] = frame([d for d in days if d not in days[-15:-13]], seed=71)
    yahoo["BANPU"] = frame(days[:-80], seed=72)                          # Yahoo หยุด 80 วันก่อน
    tv = {"GAPPY": tv_frame(days, seed=80),
          "ILLIQ": tv_frame([d for d in days if d not in days[-15:-13]], seed=81),
          "BANPU": tv_frame(days[-85:], seed=82)}                         # TV มีแค่ 85 แท่ง (หลังกลับมาซื้อขาย)
    h_new, calls = _env(tmp_path / "new", monkeypatch, yahoo, tv, set_days=days)
    h_old, _ = _env(tmp_path / "old", monkeypatch, yahoo, tv, set_days=days, disable_gaps=True)
    assert sorted(calls) == ["BANPU", "GAPPY", "ILLIQ"]
    new, old = _read_bytes(h_new), _read_bytes(h_old)
    for t in [f"N{i:02d}" for i in range(20)] + ["ILLIQ"]:              # ตัวปกติ + no_trading: ไฟล์เดิมทุกไบต์
        assert new[f"{t}.csv"] == old[f"{t}.csv"], t
    for t in ("GAPPY", "BANPU"):                                       # ทั้งไฟล์ = TradingView (ไม่มีวันของ Yahoo ปน)
        got = pd.read_csv(h_new / f"{t}.csv", index_col=0, parse_dates=True)
        assert list(got.index) == list(tv[t].index), t
        np.testing.assert_allclose(got["Close"].to_numpy(), tv[t]["Close"].to_numpy())
    short = json_load(tmp_path / "new" / "short.json")["tickers"]
    assert short == {"BANPU": 85}                                      # < 200 แถว → ประวัติสั้นตามกติกาเดิม
    d = pg.read_json(tmp_path / "new" / "price_gaps.json")
    by = {x["ticker"]: x for x in d["items"]}
    assert by["GAPPY"]["type"] == pg.YAHOO_MISSING and by["GAPPY"]["missing_days"] == 10
    assert by["ILLIQ"]["type"] == pg.NO_TRADING and by["ILLIQ"]["source_used"] == pg.SRC_YAHOO
    assert by["BANPU"]["forced"] and by["BANPU"]["source_used"] == pg.SRC_TV
    assert d["yahoo_missing_count"] == 1 and d["yahoo_stopped_count"] == 1                # GAPPY / BANPU
    assert d["refill_failed_count"] == 0 and d["tv_fetch_count"] == 3
    fr = json_load(tmp_path / "new" / "meta" / "price_freshness.json")
    assert fr["price_sources"] == {"BANPU": "tradingview", "GAPPY": "tradingview"} and fr["tv_refilled_count"] == 2
    assert pg.read_sources(h_new / "_price_sources.json") == {"BANPU": "tradingview", "GAPPY": "tradingview"}
    (row,) = health.check_h16(tmp_path / "new" / "price_gaps.json", days[-1])
    assert row[2] is True


def test_end_to_end_calendar_rules_count_original_yahoo(tmp_path, monkeypatch):
    """แถวสำเนา 2/21 = 9.5% (ไม่ใช่วันข้อมูลหาย) — ถ้านับจากชุดที่ BANPU / GAPPY เป็น TV แล้ว (ไม่มีวันนั้น) จะเป็น
    2/19 = 10.5% แล้วไฟล์ของหุ้นอื่นถูกตัดแถว · ต้องนับจาก Yahoo ชุดเดิม → ไฟล์ตัวอื่นเหมือนเดิมทุกไบต์"""
    days = _days(260)
    x = days[-200]
    yahoo = {f"N{i:02d}": frame(days, seed=i) for i in range(18)}
    for t in ("N00", "N01"):                                            # แถวสำเนาวัน x
        df = yahoo[t]
        prev = df["Close"].shift(1).loc[pd.Timestamp(x)]
        df.loc[pd.Timestamp(x), ["Open", "High", "Low", "Close", "Volume"]] = [prev, prev, prev, prev, 0]
    yahoo["GAPPY"] = frame([d for d in days if d not in days[-30:-20]], seed=70)
    yahoo["ILLIQ"] = frame(days, seed=71)
    yahoo["BANPU"] = frame(days[:-80], seed=72)
    tv = {"GAPPY": tv_frame(days[-120:], seed=80), "BANPU": tv_frame(days[-85:], seed=82)}
    h_new, calls = _env(tmp_path / "new", monkeypatch, yahoo, tv, set_days=days)
    h_old, _ = _env(tmp_path / "old", monkeypatch, yahoo, tv, set_days=days, disable_gaps=True)
    assert sorted(calls) == ["BANPU", "GAPPY"]
    new, old = _read_bytes(h_new), _read_bytes(h_old)
    for t in [f"N{i:02d}" for i in range(18)] + ["ILLIQ"]:
        assert new[f"{t}.csv"] == old[f"{t}.csv"], t
    assert json_load(tmp_path / "new" / "missing.json") == {**json_load(tmp_path / "old" / "missing.json"),
                                                           "generated_at": json_load(tmp_path / "new" / "missing.json")["generated_at"]}


def test_nan_close_stats_counts_traded_rows_without_close():
    df = frame(IDX[-10:])
    df.loc[pd.Timestamp(IDX[-3]), "Close"] = np.nan                    # Volume > 0, Close ว่าง → นับ
    df.loc[pd.Timestamp(IDX[-1]), "Close"] = np.nan
    df.loc[pd.Timestamp(IDX[-5]), ["Close", "Volume"]] = [np.nan, 0]   # Volume 0 → ไม่นับ
    assert pg.nan_close_stats(df) == (2, IDX[-3], IDX[-1])
    two_level = pd.concat({"BANPU.BK": df}, axis=1).swaplevel(axis=1)  # คอลัมน์ (Price, Ticker) ของ yfinance
    assert pg.nan_close_stats(two_level) == (2, IDX[-3], IDX[-1])
    assert pg.nan_close_stats(frame(IDX[-10:])) is None and pg.nan_close_stats(None) is None


def test_end_to_end_nan_close_rows_recorded_and_dropna_unchanged(tmp_path, monkeypatch):
    days = _days(260)
    yahoo = _universe(days)
    yahoo["N05"] = yahoo["N05"].copy()
    yahoo["N05"].loc[pd.Timestamp(days[-40]), "Close"] = np.nan          # Yahoo: มี volume ไม่มีราคา
    h_new, _ = _env(tmp_path / "new", monkeypatch, yahoo, {}, set_days=days)
    h_old, _ = _env(tmp_path / "old", monkeypatch, yahoo, {}, set_days=days, disable_gaps=True)
    assert _read_bytes(h_new) == _read_bytes(h_old)                     # dropna เหมือนเดิม → ไฟล์ราคาเดิมทุกไบต์
    d = pg.read_json(tmp_path / "new" / "price_gaps.json")
    assert d["nan_close_count"] == 1
    assert d["nan_close_rows"] == {"N05": {"rows": 1, "first": str(days[-40]), "last": str(days[-40])}}


def test_end_to_end_tv_failure_falls_back_to_previous_tv_file(tmp_path, monkeypatch):
    days = _days(260)
    yahoo = _universe(days)
    yahoo["BANPU"] = frame(days[:-80], seed=72)
    prev_tv = tv_frame(days[-86:-1], seed=82)                           # ไฟล์ TV ของเมื่อวาน
    hist, calls = _env(tmp_path, monkeypatch, yahoo, {"BANPU": TimeoutError("tv down")}, set_days=days,
                       prev_sources={"BANPU": "tradingview"}, old_files={"BANPU": prev_tv})
    assert calls == ["BANPU"]
    got = pd.read_csv(hist / "BANPU.csv", index_col=0, parse_dates=True)
    assert list(got.index) == list(prev_tv.index)                      # ไฟล์ TV เดิม ไม่ถูกเขียนทับด้วย Yahoo ที่มีรู
    fr = json_load(tmp_path / "meta" / "price_freshness.json")
    assert fr["fallback_tickers"] == ["BANPU"] and fr["price_sources"] == {"BANPU": pg.SRC_TV_STALE}
    assert fr["price_gap_refill_failed"] == ["BANPU"]
    assert pg.read_sources(hist / "_price_sources.json") == {"BANPU": "tradingview"}
    (row,) = health.check_h16(tmp_path / "price_gaps.json", days[-1])
    assert row[2] == "WARN" and "BANPU" in row[3]


def test_end_to_end_tv_failure_without_tv_file_uses_gappy_yahoo_with_warning(tmp_path, monkeypatch):
    days = _days(260)
    yahoo = _universe(days)
    yahoo["GAPPY"] = frame([d for d in days if d not in days[-30:-20]], seed=70)
    hist, calls = _env(tmp_path, monkeypatch, yahoo, {"GAPPY": RuntimeError("symbol_error")}, set_days=days)
    got = pd.read_csv(hist / "GAPPY.csv", index_col=0, parse_dates=True)
    assert len(got) == 250                                             # Yahoo ที่มีรู (ไม่มีอะไรมาต่อ)
    fr = json_load(tmp_path / "meta" / "price_freshness.json")
    assert fr["price_sources"] == {"GAPPY": pg.SRC_YAHOO_GAPPY} and fr["price_gap_refill_failed"] == ["GAPPY"]
    (row,) = health.check_h16(tmp_path / "price_gaps.json", days[-1])
    assert row[2] == "WARN"


def test_end_to_end_over_cap_fetches_nothing(tmp_path, monkeypatch, capsys):
    days = _days(260)
    yahoo = {f"N{i:02d}": frame(days, seed=i) for i in range(200)}
    for i in range(16):
        yahoo[f"G{i:02d}"] = frame([d for d in days if d != days[-2 - i]], seed=300 + i)
    hist, calls = _env(tmp_path, monkeypatch, yahoo, {}, set_days=days)
    assert calls == []
    d = pg.read_json(tmp_path / "price_gaps.json")
    assert d["over_cap"] is True and d["tv_fetch_count"] == 0
    assert "cap" in capsys.readouterr().out
    assert json_load(tmp_path / "meta" / "price_freshness.json")["price_gap_over_cap"] is True


# ---- Yahoo หยุดส่ง (แท่งล่าสุดไม่สด) ---------------------------------------------------------------------------

from tools.core.stock_tv_source import TVSymbolError  # noqa: E402

LISTED = {"tv", "grace", "listed"}


def stale_universe():
    frames = normal_universe()
    frames["STOP"] = frame(IDX[:-20], seed=90)                          # Yahoo หยุด 20 วันทำการก่อน
    return frames


def cands(frames, sources=None, nan_close=None, max_age=60):
    scan = pg.detect_gaps(frames, IDX, **KW)
    src = {t: "tv" for t in frames} if sources is None else sources
    return scan, pg.stale_candidates(scan, IDX, sources=src, listed=LISTED, max_age=max_age, nan_close=nan_close)


def test_stale_candidates_listed_recent_only_and_nan_close_extends_age():
    frames = stale_universe()
    frames["OLDSTOP"] = frame(IDX[:-70], seed=91)                       # 70 วัน > 60 → ด่านเดิมตัดอยู่แล้ว
    frames["NANSTOP"] = frame(IDX[:-80], seed=92)                       # 80 วัน แต่ Yahoo ยังส่งแถว Close ว่างเมื่อวาน
    frames["SMAP"] = frame(IDX[:-10], seed=93)
    src = {t: "tv" for t in frames} | {"SMAP": "sector_map"}
    nan = {"NANSTOP": (1, IDX[-2], IDX[-2])}
    _, (order, skipped) = cands(frames, src, nan)
    assert order == ["NANSTOP", "STOP"]                                 # มีแถว Close ว่างได้ก่อน
    assert set(skipped) == {"OLDSTOP", "SMAP"}
    assert "sector_map" in skipped["SMAP"] and "> 60" in skipped["OLDSTOP"]


def test_stale_order_more_nan_rows_then_newer_first():
    frames = normal_universe()
    frames["A"] = frame(IDX[:-30], seed=1); frames["B"] = frame(IDX[:-10], seed=2); frames["C"] = frame(IDX[:-5], seed=3)
    frames["D"] = frame(IDX[:-40], seed=4)
    nan = {"D": (3, IDX[-9], IDX[-2]), "A": (1, IDX[-2], IDX[-2])}
    _, (order, _) = cands(frames, nan_close=nan)
    assert order == ["D", "A", "C", "B"]


def test_yahoo_stopped_with_tradingview_bars_is_refilled_whole():
    frames = stale_universe()
    tv = tv_frame(IDX, seed=95)
    res, _ = _refill_stale(frames, lambda t: tv)
    pd.testing.assert_frame_equal(res.replaced["STOP"], tv)
    (item,) = res.items
    assert item["type"] == pg.YAHOO_STOPPED and item["detected_as"] == pg.STALE_TAIL
    assert item["tv_traded_days"] == 20 and item["source_used"] == pg.SRC_TV and not item["forced"]


def _refill_stale(frames, fetcher, *, forced=(), cap=15):
    scan, (order, skipped) = cands(frames)
    fetch, calls = counting(fetcher)
    res = pg.refill_from_tradingview(frames, scan, list(frames) + list(forced), forced=forced, cap=cap, fetcher=fetch,
                                     prev_sources={}, history_dir=Path("."), today=TODAY, max_stale_bdays=5,
                                     stale=order)
    return res, calls


def test_yahoo_stopped_but_tradingview_has_no_new_bars_is_label_only():
    frames = stale_universe()
    res, _ = _refill_stale(frames, lambda t: tv_frame(IDX[:-20], seed=96))   # TV หยุดวันเดียวกัน
    assert res.replaced == {} and res.sources == {}
    (item,) = res.items
    assert item["type"] == pg.SUSPENDED and item["refill"] == "not_needed" and item["source_used"] == pg.SRC_YAHOO


def test_yahoo_stopped_unknown_symbol_is_label_only():
    frames = stale_universe()
    res, _ = _refill_stale(frames, lambda t: (_ for _ in ()).throw(TVSymbolError("invalid symbol")))
    (item,) = res.items
    assert item["type"] == pg.SUSPENDED and item["refill"] == "not_needed" and "ไม่รู้จักสัญลักษณ์" in item["note"]
    assert res.sources == {}


def test_yahoo_stopped_network_failure_warns():
    frames = stale_universe()
    res, _ = _refill_stale(frames, lambda t: (_ for _ in ()).throw(TimeoutError("tv")))
    (item,) = res.items
    assert item["refill"] == "failed" and item["detected_as"] == pg.STALE_TAIL and item["source_used"] == pg.SRC_YAHOO_GAPPY


def test_priority_forced_and_holes_before_stale_within_cap():
    frames = normal_universe(30)
    for i in range(3):
        frames[f"G{i}"] = frame([d for d in IDX if d != IDX[-5 - i]], seed=40 + i)
    for i in range(4):
        frames[f"S{i}"] = frame(IDX[:-(10 + i)], seed=50 + i)              # S0 ใหม่สุด → ส่องก่อน
    res, calls = _refill_stale(frames, lambda t: tv_frame(IDX, seed=60), forced=["BANPU"], cap=6)
    assert calls[:4] == ["BANPU", "G0", "G1", "G2"] and calls[4:] == ["S0", "S1"]
    assert res.stale_skipped == ["S2", "S3"] and not res.over_cap
    skipped = {x["ticker"]: x["refill"] for x in res.items if x["refill"] == "skipped_over_cap"}
    assert skipped == {"S2": "skipped_over_cap", "S3": "skipped_over_cap"}


def test_holes_over_cap_fetch_nothing_including_stale():
    frames = normal_universe(40)
    for i in range(16):
        frames[f"G{i:02d}"] = frame([d for d in IDX if d != IDX[-2 - i]], seed=100 + i)
    frames["STOP"] = frame(IDX[:-20], seed=90)
    res, calls = _refill_stale(frames, lambda t: tv_frame(IDX))
    assert calls == [] and res.over_cap and res.stale_skipped == ["STOP"]


def test_h16_stale_skipped_and_failed_warn_suspended_does_not(tmp_path):
    ok = [pg.gap_item("F&D", [], type_=pg.SUSPENDED, detected_as=pg.STALE_TAIL)]
    (row,) = health.check_h16(write_payload(tmp_path, ok), IDX[-1])
    assert row[2] is True and "F&D" in row[3]
    p = tmp_path / "price_gaps.json"
    pg.write_json(p, pg.build_payload(pg.GapScan(window=IDX[-60:], checked=880), [], settings=SETTINGS,
                                      reference_date=IDX[-1], stale_skipped=["XYZ"]))
    (row,) = health.check_h16(p, IDX[-1])
    assert row[2] == "WARN" and "XYZ" in row[3]
    bad = [pg.gap_item("STOP", IDX[-20:], type_=pg.UNCHECKED, detected_as=pg.STALE_TAIL, refill="failed",
                       source_used=pg.SRC_YAHOO_GAPPY)]
    (row,) = health.check_h16(write_payload(tmp_path, bad), IDX[-1])
    assert row[2] == "WARN" and "STOP" in row[3]


def _banpu_case(days):
    yahoo = _universe(days)
    banpu = frame(days[:-80], seed=72)
    last = pd.DataFrame({"Open": [np.nan], "High": [np.nan], "Low": [np.nan], "Close": [np.nan],
                         "Volume": [11_394_861]}, index=pd.DatetimeIndex([pd.Timestamp(days[-1])]))
    yahoo["BANPU"] = pd.concat([banpu, last])                           # แท่งสุดท้ายที่มีราคา 80 วันก่อน + แถว Close ว่างวันนี้
    yahoo["SUSP"] = frame(days[:-12], seed=73)                          # พักการซื้อขาย
    yahoo["GONE"] = frame(days[:-14], seed=74)                          # TradingView ไม่รู้จัก
    tv = {"BANPU": tv_frame(days[-85:], seed=82), "SUSP": tv_frame(days[:-12], seed=83), "GONE": TVSymbolError("x")}
    return yahoo, tv


def test_end_to_end_banpu_caught_without_forced_list_same_bytes(tmp_path, monkeypatch):
    days = _days(260)
    yahoo, tv = _banpu_case(days)
    h_auto, calls = _env(tmp_path / "auto", monkeypatch, yahoo, tv, set_days=days, forced=())
    h_forced, _ = _env(tmp_path / "forced", monkeypatch, yahoo, tv, set_days=days, forced=("BANPU",))
    h_old, _ = _env(tmp_path / "old", monkeypatch, yahoo, tv, set_days=days, disable_gaps=True)
    assert calls[0] == "BANPU" and sorted(calls) == ["BANPU", "GONE", "SUSP"]      # มีแถว Close ว่าง → ส่องก่อน
    auto, forced, old = _read_bytes(h_auto), _read_bytes(h_forced), _read_bytes(h_old)
    assert auto["BANPU.csv"] == forced["BANPU.csv"]                     # ไม่มีรายชื่อบังคับก็ได้ผลเท่าเดิมทุกไบต์
    assert auto["BANPU.csv"] != old["BANPU.csv"]
    for name in old:
        if name != "BANPU.csv":
            assert auto[name] == old[name], name                        # SUSP / GONE / หุ้นปกติ เหมือนเดิมทุกไบต์
    d = pg.read_json(tmp_path / "auto" / "price_gaps.json")
    by = {x["ticker"]: x for x in d["items"]}
    assert by["BANPU"]["type"] == pg.YAHOO_STOPPED and not by["BANPU"]["forced"]
    assert by["SUSP"]["type"] == pg.SUSPENDED and by["GONE"]["type"] == pg.SUSPENDED
    assert d["yahoo_stopped_count"] == 1 and d["suspended_count"] == 2 and d["stale_checked_count"] == 3
    assert d["nan_close_rows"]["BANPU"]["rows"] == 1
    assert json_load(tmp_path / "auto" / "short.json")["tickers"] == {"BANPU": 85}   # เกณฑ์ 200 แท่งเดิม
    (row,) = health.check_h16(tmp_path / "auto" / "price_gaps.json", days[-1])
    assert row[2] is True


def test_end_to_end_stale_not_listed_is_not_checked(tmp_path, monkeypatch):
    days = _days(260)
    yahoo, tv = _banpu_case(days)
    _, calls = _env(tmp_path, monkeypatch, yahoo, tv, set_days=days, forced=(),
                    symbol_sources={"SUSP": "sector_map", "GONE": "sector_map", "BANPU": "sector_map"})
    assert calls == []
    d = pg.read_json(tmp_path / "price_gaps.json")
    assert set(d["stale_not_checked"]) == {"BANPU", "SUSP", "GONE"} and d["items"] == []
