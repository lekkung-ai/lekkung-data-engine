"""Unit tests สำหรับ research_luk_v2.py — ข้อมูลสังเคราะห์เท่านั้น"""
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
import research_luk_v2 as V  # noqa: E402
import scan_luk as L  # noqa: E402
import scan_rs7 as R  # noqa: E402
from luk_config import LUK_CONFIG  # noqa: E402

COST = 0.34
WIN_COST, LOSE_COST = -9.0, 9.0       # บังคับให้กฎในตลาดจำลองกำไร / ขาดทุนแน่ๆ


# ─────────────────────────────────────────── tick
@pytest.mark.parametrize("price,n,want", [
    (10.00, 3, 9.85), (5.00, 1, 4.98), (5.00, 3, 4.94), (5.05, 2, 4.98), (10.10, 2, 9.95),
    (25.00, 3, 24.70), (25.25, 2, 24.90), (100.0, 3, 99.25), (100.5, 2, 99.75), (50.0, 3, 49.25), (2.00, 1, 1.99),
    (200.0, 1, 199.5), (400.0, 1, 399.0)])
def test_step_down_uses_tick_of_lower_side(price, n, want):
    assert V.step_down(price, n) == pytest.approx(want)


@pytest.mark.parametrize("price,want", [(4.98, 5.00), (5.00, 5.05), (9.95, 10.00), (10.00, 10.10), (24.90, 25.00),
                                        (25.00, 25.25), (99.75, 100.0), (100.0, 100.5)])
def test_step_up_uses_tick_of_upper_side(price, want):
    assert V.step_up(price) == pytest.approx(want)


def test_stop_rules():
    assert V.stop_for("B1", 10.0, 0, 5) == pytest.approx(9.85)       # ไม่ใช่ 9.70
    assert V.stop_for("B1", 90.0, 0, 5) == pytest.approx(88.5)       # 1.5% = 88.65 → ปัดลงตาม tick
    assert V.stop_for("B2", 50.0, 48.0, 5) == pytest.approx(47.75)
    assert V.stop_for("B2", 50.0, 49.75, 5) == pytest.approx(49.25)  # ใกล้ไป → อย่างน้อย 3 tick
    assert V.stop_for("B3", 50.0, 48.0, 5) is None                   # 4.5% > 2.5%
    assert V.stop_for("B3", 50.0, 48.0, 9) == pytest.approx(47.75)   # เท่ากับครึ่ง ADR พอดี = ไม่เกิน


# ─────────────────────────────────────────── ไม้เดี่ยว
def bars(rows, ema=0.0, vol=None):
    """rows = [(o,h,l,c)] · EMA คงที่ = ema (0 = ไม่มีวันออกตาม EMA)"""
    a = np.array(rows, float)
    n = len(a)
    e = np.full(n, float(ema)) if np.isscalar(ema) else np.array(ema, float)
    v = np.ones(n) if vol is None else np.array(vol, float)
    return {"o": a[:, 0], "h": a[:, 1], "l": a[:, 2], "c": a[:, 3], "e9": e, "e21": e.copy(), "e50": e - 1,
            "adr": np.full(n, 6.0), "v": v, "ok": v > 0, "ci": np.arange(n)}


def trade(x, j, fill, stop, entry="A3", exit_="C1", last=None):
    return V.run_trade(x, j, fill, stop, entry, exit_, len(x["c"]) - 1 if last is None else last, COST)


def test_gap_below_stop_sells_at_open():
    x = bars([(50, 51, 49.5, 50), (45, 46, 44, 45)])
    t = trade(x, 0, 50, 48)
    assert t["reason"] == "stop_gap" and t["exit_i"] == 1
    assert t["sell"] == pytest.approx(44.75)                         # เปิด 45 ลบ slippage 1 tick ไม่ใช่ stop 48
    assert t["net"] == pytest.approx((44.75 / 50.25 - 1) * 100 - COST)


def test_same_day_trigger_and_stop_is_stopped():
    x = bars([(49, 50, 48, 49), (49, 52, 47, 51)])
    j, ref, fill = V.find_entry(x, 0, "A1", 1)
    assert (j, ref, fill) == (1, 50.25, 50.25)
    t = trade(x, j, fill, V.stop_for("B1", ref, 48, 6), "A1")
    assert t["reason"] == "stop" and t["days"] == 0 and t["first_day_stop"]
    assert t["sell"] == pytest.approx(49.0)                          # stop 49.25 ลบ 1 tick


def test_entry_day_open_below_stop_still_sells_at_stop():
    x = bars([(49, 50, 48, 49), (45, 52, 44, 51)])                   # เปิดต่ำกว่า stop ก่อนวิ่งไปทะลุจุดเข้า
    t = trade(x, 1, 50.25, 49.25, "A1")
    assert t["sell"] == pytest.approx(49.0)


def test_a1_gap_up_fills_at_open_and_no_trigger_no_trade():
    x = bars([(49, 50, 48, 49), (51, 52, 50.5, 51)])
    assert V.find_entry(x, 0, "A1", 1) == (1, 50.25, 51)
    x = bars([(49, 50, 48, 49), (49, 50, 48, 49)])
    assert V.find_entry(x, 0, "A1", 1) is None


def test_a2_stop_starts_next_day_and_a3_same_day():
    x = bars([(50, 51, 40, 50), (50, 51, 40, 50)])
    a2 = trade(x, 0, 50, 48, "A2")
    assert a2["exit_i"] == 1 and a2["first_day_stop"]
    assert trade(x, 0, 50, 48, "A3")["exit_i"] == 0


def test_ema_exit_sells_next_open():
    x = bars([(50, 51, 50, 50), (50, 51, 48.5, 49), (52, 53, 51, 52)], ema=49.5)
    t = trade(x, 0, 50, 45)
    assert t["reason"] == "ema" and t["exit_i"] == 2 and t["sell"] == pytest.approx(51.75)


def test_partial_at_3r():
    x = bars([(50, 50, 50, 50), (50, 60, 50, 58), (58, 58, 58, 48), (55, 55, 55, 55)], ema=49)
    t = trade(x, 0, 50, 49, exit_="C3")                              # ซื้อ 50.25 · R 1.25 · เป้า 54
    want = 0.15 * (53.75 / 50.25 - 1) + 0.85 * (54.75 / 50.25 - 1)
    assert t["partial"] and t["net"] == pytest.approx(want * 100 - COST)
    x = bars([(50, 50, 50, 50), (50, 60, 48, 58)])                   # แตะทั้ง 3R และ stop → stop ทั้งไม้
    t = trade(x, 0, 50, 49, exit_="C3")
    assert t["reason"] == "stop" and not t["partial"]


def test_open_trade_marked_at_last_close_and_no_volume_day_cannot_sell():
    x = bars([(50, 50, 50, 50), (50, 55, 50, 55)])
    t = trade(x, 0, 50, 49)
    assert t["open"] and t["sell"] == pytest.approx(54.75)
    x = bars([(50, 50, 50, 50), (45, 45, 45, 45), (44, 44, 44, 44)], vol=[1, 0, 1])
    t = trade(x, 0, 50, 49)
    assert t["exit_i"] == 2 and t["sell"] == pytest.approx(43.75)


class FakePanel:
    t2s = {}

    def __init__(self, x):
        self.x = {"AAA": x, "BBB": x}

    def market_of(self, t):
        return "SET"


@pytest.mark.parametrize("entry", ["A1", "A2", "A3"])
def test_no_overlapping_trades_in_same_stock(entry):
    rng = np.random.default_rng(3)
    c = 50 + np.cumsum(rng.normal(0.02, 0.7, 200))
    x = bars([(a, a + 1, a - 1, a) for a in c], ema=pd.Series(c).ewm(span=9).mean().to_numpy())
    cands = [(t, i, i) for i in range(199) for t in ("AAA", "BBB")]
    ts = V.walk(FakePanel(x), cands, entry, "C1", 199, COST, lambda x, i, d, ref: ref * 0.97)
    mine = [t for t in ts if t["symbol"] == "AAA"]
    assert len(mine) > 5 and len(ts) == 2 * len(mine)                # คนละหุ้นถือพร้อมกันได้
    for a, b in zip(mine, mine[1:]):
        assert b["entry_d"] >= a["exit_d"] if entry == "A2" else b["entry_d"] > a["exit_d"]
        assert not a["open"]


# ─────────────────────────────────────────── ตลาดจำลองทั้งชุด
N, START = 420, 126
IDX = pd.bdate_range("2024-01-01", periods=N)
SUBS = ["Banking", "Energy & Utilities", None]


def universe(n=36, seed=11):
    rng = np.random.default_rng(seed)
    frames, t2s = {}, {}
    for k in range(n):
        ret = rng.normal(0.0025 * math.sin(k), 0.022, N) + 0.004 * np.sin(np.arange(N) / 17 + k)
        c = 40 * np.exp(np.cumsum(ret))
        o = c * (1 + rng.normal(0, 0.008, N))
        h = np.maximum(o, c) * (1 + rng.uniform(0.004, 0.035, N))
        lo = np.minimum(o, c) * (1 - rng.uniform(0.004, 0.035, N))
        t = f"S{k:02d}"
        frames[t] = pd.DataFrame({"Open": o, "High": h, "Low": lo, "Close": c,
                                  "Volume": rng.uniform(5e6, 2e7, N)}, index=IDX)
        sub = SUBS[k % 3]
        t2s[t] = {"sector": "Tech", "subsector": sub, "market": "SET" if sub else "MAI"}
    return frames, t2s


def make_panel(frames, t2s, upto=N):
    cal = IDX[:upto]
    fr = {t: f[f.index <= cal[-1]] for t, f in frames.items()}
    s = pd.DataFrame({"Close": np.linspace(1300, 1500, upto)}, index=cal)
    rsr = R.rs_rating_history({t: f["Close"] for t, f in fr.items()}, set(), list(cal[START:]))
    return V.Panel(s, fr, rsr, t2s, START)


@pytest.fixture(scope="module")
def uni():
    return universe()


@pytest.fixture(scope="module")
def panel(uni):
    return make_panel(*uni)


ALL_RULES = [V.Rule(entry=a, market=m, group=g, adr=f) for a in V.ENTRIES for m in V.MARKETS for g in V.GROUPS for f in V.ADRS]


def test_future_days_do_not_change_past_signals(uni, panel):
    frames, t2s = uni
    cut = 300
    old = make_panel(frames, t2s, cut)
    # อนาคตที่เปลี่ยนแรงมาก ก็ต้องไม่กระทบสัญญาณเก่า
    wild = {t: f.copy() for t, f in frames.items()}
    for k, f in enumerate(wild.values()):
        f.iloc[cut:, :4] *= 3.0 if k % 2 else 0.3
    wild_panel = make_panel(wild, t2s)
    total = 0
    for rule in ALL_RULES:
        want = old.signals(rule, cut - 1)
        total += len(want)
        assert panel.signals(rule, cut - 1) == want == wild_panel.signals(rule, cut - 1)
    assert total > 100


def test_selection_cannot_see_holdout(uni, panel):
    frames, t2s = uni
    split = V.split_index(START, N)
    wild = {t: f.copy() for t, f in frames.items()}
    for f in wild.values():
        f.iloc[split:, :4] *= 5.0
    p2 = make_panel(wild, t2s)
    for a in V.ENTRIES:
        r1 = V.run_selection_variant(panel, V.Rule(entry=a, stop="B2"), split, COST)
        r2 = V.run_selection_variant(p2, V.Rule(entry=a, stop="B2"), split, COST)
        assert r1["trades"] == r2["trades"]
        assert all(t["exit_d"] < split for t in r1["used"])


def test_leaders_and_pullback_match_live_scan(panel, uni):
    """ผู้นำและ LONG_PULLBACK ต้องตรงกับ scan_luk.evaluate_day (โค้ดสแกนจริง)"""
    frames, t2s = uni
    rsr = R.rs_rating_history({t: f["Close"] for t, f in frames.items()}, set(), list(IDX[START:]))
    found = 0
    for d in range(START, N, 9):
        arrays = {t: (x, d) for t, x in panel.x.items()}
        rs = {t: int(v) for t, v in rsr.loc[IDX[d]].dropna().items()}
        for code, adr in V.ADRS.items():
            day = L.evaluate_day(arrays, rs, pd.Series(np.linspace(1300, 1500, d + 1)), t2s,
                                 {**LUK_CONFIG, "min_adr_pct": adr})
            assert [r["symbol"] for r in day["leaders"]] == [t for t, _ in panel.leaders[code][d]]
            if code == "F1":
                pb = {r["symbol"]: r for r in day["candidates"] if r["setup"] == "LONG_PULLBACK"}
                mine = [t for t, i in panel.leaders["F1"][d] if panel.is_signal("A1", t, i)]
                assert set(pb) == set(mine)
                assert day["regime"]["pct_above_ema21"] == round(panel.market_pct[d], 1)
                found += len(mine)
    assert found > 0


def test_reclaim_same_line():
    x = {"e9": [10], "e21": [9], "e50": [8], "l": [9.5], "c": [10.5]}
    assert V.reclaim(x, 0)
    assert not V.reclaim({**x, "c": [9.8]}, 0)                       # หลุด EMA9 แล้วไม่ปิดกลับ · ไม่แตะ EMA21
    assert V.reclaim({**x, "l": [8.5], "c": [9.8]}, 0)               # ปิดกลับเหนือ EMA21
    assert not V.reclaim({**x, "e50": [9.5]}, 0)


def test_group_filter_mai_uses_sector_and_adr3_base(panel):
    assert V.group_key({"sector": "Tech", "subsector": None, "market": "MAI"}) == ("MAI", "Tech")
    assert V.group_key({"sector": "Tech", "subsector": "X", "market": "SET"}) == ("sub", "X")
    assert V.group_key(None) is None
    # ชุดนับกลุ่มเป็นชุดเดียวกันทุก ADR: สัญญาณ E2 ที่ ADR 4% = สัญญาณ E1 ที่ ADR 4% ที่กลุ่ม (ชุด 3%) ผ่าน
    e1 = panel.signals(V.Rule("A2", adr="F2"), N - 1)
    e2 = panel.signals(V.Rule("A2", adr="F2", group="E2"), N - 1)
    assert e2 == [s for s in e1 if panel.groups[s[2]][V.group_key(panel.t2s[s[0]])] >= 3]


def test_control_same_days_and_stop(panel):
    rule = V.Rule("A3", "B2")
    ts = V.simulate(panel, rule, N - 1, COST)
    ct = V.simulate_control(panel, rule, ts, N - 1, COST)
    assert {t["entry_d"] for t in ct} <= {t["entry_d"] for t in ts} and len(ct) > len(ts)
    d = ct[0]["signal_d"]
    assert ct[0]["stop_pct"] == pytest.approx(np.median([t["stop_pct"] for t in ts if t["signal_d"] == d]))


# ─────────────────────────────────────────── สถิติ / ตัดสิน
def tr(net, d=0, open_=False):
    return {"net": net, "r": net, "days": 1, "first_day_stop": False, "open": open_, "entry_d": d, "exit_d": d,
            "symbol": "A"}


def test_stats_and_top2_days():
    s = V.stats([tr(10, 0), tr(5, 1), tr(-1, 2), tr(-1, 3), tr(2, 4)])
    assert s["avg"] == 3 and s["pf"] == 8.5 and s["streak"] == 2 and s["win"] == 60 and s["ex_top2"] == 0


def test_judge_verdicts():
    good = V.stats([tr(3 if k % 2 else -1, k) for k in range(120)])
    ctrl = V.stats([tr(0.1, k) for k in range(120)])
    assert V.judge(V.Rule("A3"), good, ctrl, None)["verdict"] == "ผ่าน"
    assert V.judge(V.Rule("A2"), good, ctrl, V.stats([tr(-1)]))["verdict"] == "ไม่ผ่าน"
    assert V.judge(V.Rule("A3"), good, good, None)["verdict"] == "ไม่ผ่าน"
    assert V.judge(V.Rule("A3"), V.stats([tr(3, k) for k in range(99)]), ctrl, None)["verdict"] == "ข้อมูลไม่พอ"


def test_pick_ignores_small_samples():
    small = {"stats": V.stats([tr(9, k) for k in range(99)])}
    big = {"stats": V.stats([tr(-1, k) for k in range(100)])}
    assert V.pick([small, big]) is big and V.pick([small]) is None


def test_full_run_writes_report(panel, tmp_path):
    res = V.run(panel, tmp_path, WIN_COST, want_open=True, log=lambda *_: None)
    assert res["sel"]["winner"] and res["hold"] and res["status"] == "open"
    md = (tmp_path / V.REPORT_FILE).read_text(encoding="utf-8")
    assert md.startswith("# ผลสรุป: ") and "None" not in md and "nan" not in md
    halves = [c.strip() for ln in md.splitlines() if ln.startswith("| แบบ | 20") for c in ln.split("|")[2:-1]]
    assert halves == ["2024 ครึ่งแรก", "2024 ครึ่งหลัง", "2025 ครึ่งแรก"][-len(halves):] and halves
    for a in V.ENTRIES:
        for b in V.STOPS:
            assert f"| {a}+{b}" in md
    for code in (*V.EXITS, *V.MARKETS, *V.GROUPS, *V.ADRS):
        assert f"| {code} " in md
    lock = json.loads((tmp_path / V.LOCK_FILE).read_text(encoding="utf-8"))
    assert V.Rule(**lock["rule"]) == res["sel"]["winner"]["rule"]
    rows = list(csv.DictReader(open(tmp_path / V.TRADES_FILE, encoding="utf-8-sig")))
    n = sum(r["period"] == "check30" and r["role"] == "rule" for r in rows)
    assert n == res["hold"]["incl"]["stats"]["rule"]["n"]


def test_warning_when_open_trades_flip_verdict(panel, tmp_path):
    res = V.run(panel, tmp_path, WIN_COST, want_open=True, log=lambda *_: None)
    h = res["hold"]
    h["incl"]["verdict"], h["excl"]["verdict"] = "ผ่าน", "ไม่ผ่าน"
    assert "⚠️" in "\n".join(V.build_report(res["meta"], res["sel"], h).split("\n")[:4])


# ─────────────────────────────────────────── ด่านก่อนเปิด 30% หลัง
def no_open(monkeypatch):
    monkeypatch.setattr(V, "open_holdout", lambda *a: pytest.fail("เปิดดู 30% หลัง"))


@pytest.mark.parametrize("avg,want,status", [(-0.01, True, "failed_selection"), (0.0, True, "failed_selection"),
                                             (-1, False, "failed_selection"), (0.01, False, "not_requested"),
                                             (0.01, True, "open")])
def test_holdout_status(avg, want, status):
    assert V.holdout_status({"stats": {"avg": avg}}, want) == status
    assert V.holdout_status(None, want) == "no_rule"


def test_losing_rule_never_opens_holdout_even_when_requested(panel, tmp_path, monkeypatch):
    no_open(monkeypatch)
    res = V.run(panel, tmp_path, LOSE_COST, want_open=True, log=lambda *_: None)
    assert res["sel"]["winner"]["stats"]["avg"] < 0 and res["hold"] is None
    md = (tmp_path / V.REPORT_FILE).read_text(encoding="utf-8")
    assert md.startswith("# ผลสรุป: ไม่ผ่านตั้งแต่ช่วงเลือกกฎ")
    assert "check30" not in (tmp_path / V.TRADES_FILE).read_text(encoding="utf-8-sig")


def test_winning_rule_stays_closed_by_default(panel, tmp_path, monkeypatch):
    no_open(monkeypatch)
    res = V.run(panel, tmp_path, WIN_COST, log=lambda *_: None)
    assert res["sel"]["winner"]["stats"]["avg"] > 0 and res["hold"] is None and res["status"] == "not_requested"
    assert "check30" not in (tmp_path / V.TRADES_FILE).read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("args,want", [([], False), (["--select-only"], False), (["--open-holdout"], True)])
def test_cli_flag(args, want, monkeypatch, tmp_path):
    got = {}
    monkeypatch.setattr(V, "load_panel", lambda *a, **k: None)
    monkeypatch.setattr(V, "run", lambda p, o, c, w: got.update(w=w) or {"hold": None, "status": "not_requested"})
    assert V.main(["--out-dir", str(tmp_path), *args]) == 0 and got["w"] is want


def test_cli_rejects_both_flags():
    with pytest.raises(SystemExit):
        V.main(["--select-only", "--open-holdout"])


def test_workflow_defaults_to_closed_holdout():
    y = (_HERE.parents[1] / ".github" / "workflows" / "research-luk-v2.yml").read_text(encoding="utf-8")
    block = y.split("      open_holdout:")[1].split("\npermissions")[0]
    assert "type: boolean" in block and "default: false" in block
    assert 'if [ "$OPEN_HOLDOUT" = "true" ]; then ARGS+=(--open-holdout); else ARGS+=(--select-only); fi' in y


# ─────────────────────────────────────────── ตารางวินิจฉัย
def test_gross_excludes_commission_and_slippage():
    x = bars([(50, 51, 49.5, 50), (45, 46, 44, 45)])
    t = trade(x, 0, 50, 48)
    assert t["gross"] == pytest.approx(-10.0) and t["net"] < t["gross"] - COST


def test_price_buckets_and_half_year():
    got = [V.price_bucket({"fill": p}) for p in (4.99, 5, 9.99, 10, 25, 99.9, 100)]
    assert got == ["ต่ำกว่า 5", "5-10", "5-10", "10-25", "25-100", "25-100", "100 ขึ้นไป"]
    meta = {"cal": ["2025-06-30", "2025-07-01"]}
    assert [V.half_year(meta, {"entry_d": k}) for k in (0, 1)] == ["2025 ครึ่งแรก", "2025 ครึ่งหลัง"]


def test_diagnostics_only_use_first_70_and_do_not_change_rule(uni, panel):
    split = V.split_index(START, N)
    sel = V.select_rule(panel, split, COST, log=lambda *_: None)
    before = sel["winner"]["rule"]
    diag = V.diagnose(panel, sel, split, COST)
    assert sel["winner"]["rule"] == before and len(diag["control"]) == 9
    assert all(t["exit_d"] < split and not t["open"] for ts in diag["control"].values() for t in ts)
    frames, t2s = uni
    wild = {t: f.copy() for t, f in frames.items()}
    for f in wild.values():
        f.iloc[split:, :4] *= 5.0
    p2 = make_panel(wild, t2s)
    assert V.diagnose(p2, V.select_rule(p2, split, COST, log=lambda *_: None), split, COST) == diag
