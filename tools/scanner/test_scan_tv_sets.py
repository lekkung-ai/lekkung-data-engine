"""Unit tests: scan_tv_sets.py (ไม่ใช้เน็ต)"""
import json
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
import scan_tv_sets as tv  # noqa: E402

DAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 18, 5, tzinfo=tv.BKK)
SESSIONS = pd.to_datetime(["2026-12-11", "2026-12-14", "2026-12-15", "2026-12-17", "2026-12-18", "2026-12-21"])
CONFIG = tv.load_config()
EFIN = next(s for s in CONFIG if s["id"] == "th_efin_formula")
HIGH52 = next(s for s in CONFIG if s["id"] == "th_52w_high")


def good_row(s: dict, name: str, **over) -> dict:
    """แถวที่ผ่านทุกเงื่อนไขของสูตร"""
    row = {"name": name, "description": f"{name} PCL", "close": 100.0, "change": 5.0, "Value.Traded": 2e7,
           "market_cap_basic": 5e9, "price_earnings_ttm": 10.0, "price_52_week_high": 100.0, "high": 100.0,
           "volume": 2e6, "average_volume_10d_calc": 2e6, "Recommend.All": 0.3, "TechRating_1D": "Buy",
           "EMA10": 95.0, "EMA50": 90.0, "EMA200": 80.0, "SMA150": 85.0, "SMA200": 80.0}
    for f in tv.filter_fields(s):
        row.setdefault(f, 1e8)
    return {**row, **over}


class FakeClient:
    """ตอบตาม sort + filter ของ payload · rows[id] = list แถว หรือ Exception"""

    def __init__(self, rows: dict, probe: list | None = None):
        self.rows, self.probe, self.requests = rows, probe or [], 0

    def post(self, market, payload):
        self.requests += 1
        if any(f["left"] == "name" for f in payload["filter"]):
            names = next(f["right"] for f in payload["filter"] if f["left"] == "name")
            rows = [good_row(EFIN, n) for n in names]
        else:
            s = next((s for s in CONFIG if payload["filter"][2:] == s["filter"]), None)
            rows = self.probe if s is None else self.rows.get(s["id"], [good_row(s, "AAA")])
        if isinstance(rows, Exception):
            raise rows
        return {"totalCount": len(rows), "data": [{"d": [r.get(c) for c in payload["columns"]]} for r in rows]}


def write_csv(path: Path, dates, close, volume):
    pd.DataFrame({"Date": [d.strftime("%Y-%m-%d") for d in dates], "Open": close, "High": close, "Low": close,
                  "Close": close, "Volume": volume}).to_csv(path, index=False)


@pytest.fixture
def env(tmp_path):
    hist, out, sd = tmp_path / "history", tmp_path / "out", tmp_path / "sd"
    for d in (hist, out, sd / "data" / "scans"):
        d.mkdir(parents=True)
    for name in tv.SCANNER_FILES:
        (out / name).write_text(json.dumps({"generated_at": "2026-12-21T18:07:00+07:00", "stocks": []}
                                           if name == "rs7.json" else []), encoding="utf-8")
    (out / "combined.json").write_text('{"data": []}', encoding="utf-8")
    write_csv(hist / "SET_INDEX.csv", SESSIONS, [1400.0] * 6, [1] * 6)
    (out / tv.LEKKUNG_NAME).write_text(json.dumps(
        {"generated_at": "2026-12-21T18:05:00+07:00", "data": [{"Ticker": "LEK"}]}), encoding="utf-8")
    return tmp_path


def go(env, client, now=NOW, init=True):
    a = tv.argparse.Namespace(stockdesk_dir=env / "sd", history_dir=env / "history", out_dir=env / "out",
                              lekkung=None, config=tv.CONFIG_FILE, init_history=init)
    tv.run(a, now, client)
    return (json.loads((env / "out" / tv.SCANS_NAME).read_text(encoding="utf-8")),
            env / "out" / tv.HIST_NAME, env / "sd" / "data" / "scans" / tv.HIST_NAME)


# ── payload
def test_payload_matches_stock_collector_scanners():
    """expected = build_payload(scanners.json) ของ stock-collector (ไม่รวม columns ที่เราขอเพิ่มเพื่อตรวจซ้ำ)"""
    expected = json.loads((_HERE / "fixtures" / "tv_sets_expected_payloads.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in CONFIG] == list(expected) and len(expected) == 5
    for s in CONFIG:
        p = tv.build_payload(s)
        assert set(tv.filter_fields(s)) <= set(p.pop("columns"))
        assert p == expected[s["id"]]


# ── ตรวจผล
def test_one_scan_fails_others_survive(env):
    out, hist, _ = go(env, FakeClient({"th_fin_and_volume": tv.ScanError("HTTP 500")}))
    bad = out["scans"]["th_fin_and_volume"]
    assert bad["ok"] is False and bad["total"] is None and bad["tickers"] == []
    assert [e["scan"] for e in out["errors"]] == ["th_fin_and_volume"]
    assert all(s["ok"] and s["tickers"] == ["AAA"] for k, s in out["scans"].items() if k != "th_fin_and_volume")
    saved = json.loads(hist.read_text(encoding="utf-8"))["scans"]
    assert "th_fin_and_volume" not in saved and len(saved) == 4


@pytest.mark.parametrize("over", [{"high": None}, {"high": 90.0}])
def test_null_field_or_unfiltered_row_is_failure(env, over):
    out, _, _ = go(env, FakeClient({"th_52w_high": [good_row(HIGH52, "AAA", **over)]}))
    assert out["scans"]["th_52w_high"]["ok"] is False


def test_zero_rows_ok_only_when_fields_exist(env):
    out, _, _ = go(env, FakeClient({"th_52w_high": []}, probe=[good_row(HIGH52, "ZZZ", high=1.0)]))
    assert out["scans"]["th_52w_high"] == {"label": HIGH52["label"], "desc": HIGH52["desc"], "ok": True, "total": 0, "tickers": []}
    out, _, _ = go(env, FakeClient({"th_52w_high": []}, probe=[good_row(HIGH52, "ZZZ", high=None)]))
    assert out["scans"]["th_52w_high"]["ok"] is False


def test_retries_then_gives_up(monkeypatch):
    waits = []
    monkeypatch.setattr(tv.requests, "post", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("x")))
    c = tv.Client(sleep=waits.append, clock=lambda: 0.0)
    with pytest.raises(tv.ScanError):
        c.post("thailand", {})
    assert waits == [5, 15, 45] and c.requests == 4


# ── AvgVal5
def test_avgval5_pass_fail_and_missing(env):
    h = env / "history"
    write_csv(h / "PASS.csv", SESSIONS, [10.0] * 6, [600_000] * 5 + [0])            # 6 ลบ. · วันนี้ 0 ไม่นับ
    write_csv(h / "FAIL.csv", SESSIONS, [10.0] * 6, [400_000] * 5 + [90_000_000])   # 4 ลบ. · วันนี้สูงมาก ไม่นับ
    write_csv(h / "GAP.csv", SESSIONS.delete(2), [10.0] * 5, [400_000] * 5)         # ขาด 1 วัน = ข้อมูลไม่ครบ
    rows = [good_row(EFIN, t) for t in ("PASS", "FAIL", "GAP", "NOFILE")]
    out, _, _ = go(env, FakeClient({"th_efin_formula": rows}))
    s = out["scans"]["th_efin_formula"]
    assert s["total"] == 4 and s["tickers"] == ["PASS", "GAP", "NOFILE"]
    assert s["avgval5"] == {"PASS": 6_000_000, "GAP": None, "NOFILE": None}
    assert "FAIL" not in out["stocks"]


# ── ไฟล์ออก
def test_scans_file_shape(env):
    write_csv(env / "history" / "AAA.csv", SESSIONS.delete(1), [10, 11, 12, 13, 14.123456], [1000] * 5)
    out, _, _ = go(env, FakeClient({}))
    assert out["trade_date"] == "2026-12-21" and out["dates"][-1] == "2026-12-21"
    assert set(out["stocks"]) == {"AAA", "LEK"}          # รวมหุ้นใน lekkung_daytrade
    a = out["stocks"]["AAA"]
    assert a["closes"] == [10, None, 11, 12, 13, 14.12] and len(a["ema50"]) == len(out["dates"]) == len(out["set_close"])
    assert a["value_mb"] == 20.0 and a["mcap_mb"] == 5000.0
    assert out["errors"] == []


def test_lekkung_from_other_round_is_ignored(env):
    (env / "out" / tv.LEKKUNG_NAME).write_text(json.dumps(
        {"generated_at": "2026-12-18T18:05:00+07:00", "data": [{"Ticker": "OLD"}]}), encoding="utf-8")
    out, _, _ = go(env, FakeClient({}))
    assert "OLD" not in out["stocks"] and out["errors"][0]["scan"] == "lekkung_daytrade"


def test_history_rerun_same_day_replaces_and_keeps_old(env):
    prev = env / "sd" / "data" / "scans" / tv.HIST_NAME
    old = {"2026-12-17": {"src": "efin", "tickers": ["BA"]}}
    prev.write_text(json.dumps({"generated_at": "x", "scans": {"th_efin_formula": old}}), encoding="utf-8")
    _, hist, _ = go(env, FakeClient({}))
    prev.write_bytes(hist.read_bytes())
    _, hist, _ = go(env, FakeClient({"th_efin_formula": [good_row(EFIN, "BBB")]}))
    days = json.loads(hist.read_text(encoding="utf-8"))["scans"]["th_efin_formula"]
    assert days == {**old, "2026-12-21": {"src": "tv", "tickers": ["BBB"]}}


@pytest.mark.parametrize("bad", ["{broken", "[]", '{"scans": {"a": []}}'])
def test_broken_history_not_overwritten(env, bad):
    prev = env / "sd" / "data" / "scans" / tv.HIST_NAME
    prev.write_text(bad, encoding="utf-8")
    out, hist, _ = go(env, FakeClient({}))
    assert prev.read_text(encoding="utf-8") == bad and not hist.exists()
    assert [e["scan"] for e in out["errors"]] == ["history"] and out["scans"]["th_52w_high"]["ok"]


def test_missing_history_not_created_unless_init(env, capsys):
    out, hist, prev = go(env, FakeClient({}), init=False)
    assert not hist.exists() and not prev.exists() and out["scans"]["th_52w_high"]["ok"]
    assert [e["scan"] for e in out["errors"]] == ["history"]
    assert "::warning::[TV scans] history" in (log := capsys.readouterr().out) and "git" in log
    _, hist, _ = go(env, FakeClient({}), init=True)
    assert len(json.loads(hist.read_text(encoding="utf-8"))["scans"]) == 5


# ── หุ้นที่หน้า /scanner รับ
def _scanner_files(env):
    o = env / "out"
    put = lambda name, d: (o / name).write_text(json.dumps(d), encoding="utf-8")  # noqa: E731
    put("sepa.json", [{"Ticker": "SEP"}, {"Ticker": "FUND"}, {"Ticker": "PENNY"}, {"Ticker": "AAA"}])
    put("oneil.json", [{"Ticker": "ONE"}])
    put("ppbp.json", [{"Ticker": "SEP"}, {"Ticker": "PPONLY"}])
    put("rs7.json", {"generated_at": "2026-12-21T18:07:00+07:00", "stocks": [{"ticker": "RSX"}]})
    put("combined.json", {"data": [{"ticker": "SEP", "price": 5.0}, {"ticker": "FUND", "price": 9.0, "Is_Fund": True},
                                   {"ticker": "PENNY", "price": 1.99}]})
    return put


def test_scanner_stocks_included_with_one_extra_request(env):
    _scanner_files(env)
    write_csv(env / "history" / "SEP.csv", SESSIONS, [10.0] * 6, [1000] * 6)
    c = FakeClient({})
    out, _, _ = go(env, c)
    assert set(out["stocks"]) == {"AAA", "LEK", "SEP", "ONE", "RSX"}      # ไม่มีกองทุน / ต่ำกว่า 2 บาท / PPBP อย่างเดียว
    assert out["stocks"]["SEP"]["closes"] == [10] * 6 and out["stocks"]["SEP"]["name"] == "SEP PCL"
    assert c.requests == 6 and out["errors"] == []                         # 5 สูตร + fetch_info 1 ครั้ง
    assert all("SEP" not in s["tickers"] for s in out["scans"].values())   # ไม่ปนเข้าผลสูตร


def test_unreadable_scan_file_is_skipped_with_warning(env, capsys):
    put = _scanner_files(env)
    (env / "out" / "sepa.json").write_text("{broken", encoding="utf-8")
    (env / "out" / "oneil.json").unlink()
    put("rs7.json", {"generated_at": "2026-12-18T18:07:00+07:00", "stocks": [{"ticker": "RSX"}]})
    out, _, _ = go(env, FakeClient({}))
    assert [e["scan"] for e in out["errors"]] == ["sepa.json", "oneil.json", "rs7.json"]
    assert set(out["stocks"]) == {"AAA", "LEK", "SEP", "PPONLY"}
    assert capsys.readouterr().out.count("::warning::") == 4               # + ค่าจริงของ PPBP (ไม่มีไฟล์ราคา)


def test_all_timeouts_finish_within_budget(env, monkeypatch):
    """TradingView timeout ทุกคำขอ: จบใน ~200 วินาที (นาฬิกาจำลอง) และยังเขียน tv_scans.json"""
    t = {"now": 0.0}

    def tick(sec):
        t["now"] += sec

    def post(*a, **k):
        tick(k["timeout"])
        raise tv.requests.Timeout("x")
    monkeypatch.setattr(tv.requests, "post", post)
    _scanner_files(env)
    out, hist, prev = go(env, tv.Client(sleep=tick, clock=lambda: t["now"]))
    assert 120 <= t["now"] <= 210
    assert not any(s["ok"] for s in out["scans"].values()) and "SEP" in out["stocks"]


# ── เงื่อนไข + ค่าจริง
def _bars(path: Path, n=260, close=None, open_=None, volume=1_000_000):
    d = pd.bdate_range(end="2026-12-21", periods=n)
    c = pd.Series(close if close is not None else [10 + i * 0.05 for i in range(n)])
    pd.DataFrame({"Date": d.strftime("%Y-%m-%d"), "Open": c - 0.1 if open_ is None else open_, "High": c + 0.1,
                  "Low": c - 0.2, "Close": c, "Volume": volume}).to_csv(path, index=False)
    return c


def test_conditions_carry_config_rules_and_passing_values(env):
    c = FakeClient({"th_efin_formula": [good_row(EFIN, "AAA"), good_row(EFIN, "NOPRICE")]})
    out, _, _ = go(env, c)
    assert c.requests == 6 and out["value_errors"] == [] and list(out["conditions"]) == [s["id"] for s in CONFIG]
    for s in CONFIG:
        cond = out["conditions"][s["id"]]
        want = [[f["left"], f["operation"], f["right"]] for f in s["filter"]]
        assert cond["rules"][:len(want)] == want and set(cond["values"]) == set(out["scans"][s["id"]]["tickers"])
        assert all(len(v) == len(cond["rules"]) for v in cond["values"].values())
    efin = out["conditions"]["th_efin_formula"]
    assert efin["rules"][-1] == ["avgval5", "greater", tv.AVGVAL5_MIN] and efin["values"]["NOPRICE"][-1] is None
    pair = next(i for i, x in enumerate(efin["rules"]) if isinstance(x[2], str))
    assert len(efin["values"]["AAA"][pair]) == 2


def test_value_that_stops_passing_after_rounding_is_left_out():
    vals, bad = tv.scan_conditions(HIGH52, [good_row(HIGH52, "AAA", high=1.0)])
    assert vals["values"]["AAA"] == [None] and len(bad) == 1


@pytest.mark.parametrize("broken", ["scan_conditions", "owner_values"])
def test_value_failure_keeps_scan_results(env, monkeypatch, capsys, broken):
    good, _, _ = go(env, FakeClient({}))
    monkeypatch.setattr(tv, broken, lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    out, hist, _ = go(env, FakeClient({}))
    assert out["scans"] == good["scans"] and out["stocks"] == good["stocks"] and out["errors"] == [] and hist.exists()
    assert out["value_errors"] and "::warning::" in capsys.readouterr().out
    assert not out["conditions" if broken == "scan_conditions" else "scan_values"]


def _owner(env, scan, *tickers):
    (env / "out" / f"{scan}.json").write_text(json.dumps([{"Ticker": t} for t in tickers]), encoding="utf-8")
    vals, bad = tv.owner_values(env / "out", env / "history", DAY)
    return vals[scan], bad


def test_owner_values_match_scan_formulas(env):
    c = _bars(env / "history" / "UP.csv")
    v, bad = _owner(env, "lekkung", "UP")
    assert bad == [] and v["UP"]["avgval5"] == pytest.approx((c * 1e6).tail(5).mean(), rel=1e-5)
    assert v["UP"]["ema200"] == pytest.approx(c.ewm(span=200, adjust=False).mean().iloc[-1], rel=1e-5)
    v, bad = _owner(env, "ppbp", "UP")
    assert bad == [] and v["UP"]["close"] > v["UP"]["open"]
    (env / "out" / "ppbp.json").write_text("[]", encoding="utf-8")
    flat = _bars(env / "history" / "FLAT.csv", close=[10 + (i % 2) * 0.1 for i in range(260)])
    v, bad = _owner(env, "breakout", "FLAT")
    sma = flat.rolling(150).mean()
    assert v["FLAT"]["slope_pct"] == pytest.approx((sma.iloc[-1] / sma.iloc[-20] - 1) * 100, abs=1e-5)


def test_owner_value_not_passing_or_stale_is_left_out_with_reason(env):
    _bars(env / "history" / "DOWN.csv", close=[30 - i * 0.05 for i in range(260)])
    write_csv(env / "history" / "OLD.csv", SESSIONS[:-1], [10.0] * 5, [1] * 5)
    for scan in tv.OWNER_VALUES:
        v, bad = _owner(env, scan, *(["DOWN"] if scan != "ppbp" else []), "OLD", "NOFILE", "../X")
        assert v == {} and [b[0] for b in bad] == [scan]
        assert all(t in bad[0][1] for t in ("OLD", "NOFILE", "../X"))
        (env / "out" / f"{scan}.json").write_text("[]", encoding="utf-8")


# ── วันที่
@pytest.mark.parametrize("hm, d, want", [
    ((18, 0), 21, date(2026, 12, 21)), ((9, 0), 22, date(2026, 12, 21)), ((11, 0), 22, None),
    ((12, 0), 20, date(2026, 12, 18)), ((18, 0), 16, date(2026, 12, 15)),   # อาทิตย์ · วันหยุดพิเศษ
])
def test_closed_trade_date(hm, d, want):
    assert tv.closed_trade_date(datetime(2026, 12, d, *hm, tzinfo=tv.BKK)) == want


def test_no_files_while_market_open(env):
    a = tv.argparse.Namespace(stockdesk_dir=env / "sd", history_dir=env / "history", out_dir=env / "out",
                              lekkung=None, config=tv.CONFIG_FILE, init_history=False)
    c = FakeClient({})
    tv.run(a, datetime(2026, 12, 21, 14, 0, tzinfo=tv.BKK), c)
    assert c.requests == 0 and not (env / "out" / tv.SCANS_NAME).exists()
