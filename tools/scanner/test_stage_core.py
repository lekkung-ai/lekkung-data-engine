"""Stage ยืนยันแบบ D (stage_core) + scan_pine_stages / scan_stage_all ใช้สูตรเดียวกัน + เติมย้อนหลังใน transitions"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import stage_core as sc  # noqa: E402
import stage_confirm_history as sch  # noqa: E402


def confirmed(raw):
    return [x and x["Stage_Confirmed"] for x in sc.confirm_sequence(raw)]


def test_up_waits_three_days_then_counts_from_raw_start():
    seq = sc.confirm_sequence(["Warning", "Bull", "Bull", "Bull", "Bull"])
    assert [x["Stage_Confirmed"] for x in seq] == ["Warning", "Warning", "Warning", "Bull", "Bull"]
    assert [(x["Stage_Pending"], x["Stage_Pending_Days"]) for x in seq] == \
        [(None, None), ("Bull", 1), ("Bull", 2), (None, None), (None, None)]
    assert [x["Bar_Count_Confirmed"] for x in seq] == [1, 2, 3, 3, 4]   # รอ = Warning ยังแสดงอยู่ · ยืนยันวันนี้ = 3 วัน


def test_down_is_immediate():
    assert confirmed(["Bull", "Warning"]) == ["Bull", "Warning"]
    assert confirmed(["Accumulation", "Bear"]) == ["Accumulation", "Bear"]
    assert confirmed(["S.Bull", "Distribution"]) == ["S.Bull", "Distribution"]


def test_up_then_back_before_three_days_is_not_confirmed():
    seq = sc.confirm_sequence(["Warning", "Bull", "Bull", "Warning", "Bull"])
    assert [x["Stage_Confirmed"] for x in seq] == ["Warning"] * 5
    assert seq[3]["Stage_Pending"] is None                          # กลับมา → ล้างการรอ
    assert (seq[4]["Stage_Pending"], seq[4]["Stage_Pending_Days"]) == ("Bull", 1)   # นับใหม่


def test_within_family_is_immediate_and_bull_counts_sbull_days():
    seq = sc.confirm_sequence(["S.Bull", "S.Bull", "Bull", "S.Bull", "Warning", "Distribution"])
    assert [x["Stage_Confirmed"] for x in seq] == ["S.Bull", "S.Bull", "Bull", "S.Bull", "Warning", "Distribution"]
    assert seq[2]["Bar_Count_Confirmed"] == 3 and seq[3]["Bar_Count_Confirmed"] == 1


def test_recovery_by_direction_and_accumulation_always_waits():
    assert confirmed(["Bear", "Recovery"]) == ["Bear", "Bear"]          # ขึ้น → รอ
    assert confirmed(["Warning", "Recovery"]) == ["Warning", "Warning"]
    assert confirmed(["Bull", "Recovery"]) == ["Bull", "Recovery"]      # ลง → ทันที
    assert confirmed(["Bull", "Accumulation"]) == ["Bull", "Accumulation"]   # ลง → ทันที (แก้ 2026-12-10)
    assert confirmed(["S.Bull", "Accumulation"]) == ["S.Bull", "Accumulation"]
    assert confirmed(["Recovery", "Accumulation"]) == ["Recovery", "Recovery"]  # ขึ้น → รอ
    assert confirmed(["Warning", "Bull"]) == ["Warning", "Warning"]             # ขึ้น → รอ
    assert sc.needs_wait("Bear", "Warning") is False


def test_direction_table_every_pair():
    """ตารางทิศทุกคู่ = ที่ผู้ใช้ตัดสิน: รอเฉพาะ "ขึ้น" · ต่างจากงาน 0112e69 เฉพาะ Bull / S.Bull → Accumulation"""
    up, weak = ("S.Bull", "Bull"), ("Warning", "Distribution", "Bear")
    wait = {(f, t) for f in ("Accumulation", "Recovery") + weak for t in up}          # → Bull / S.Bull
    wait |= {(f, "Accumulation") for f in ("Recovery",) + weak}                       # → Accumulation
    wait |= {(f, "Recovery") for f in weak}                                           # → Recovery
    stages = list(sc.STAGE_LEVEL)
    for f in stages:
        for t in stages:
            assert sc.needs_wait(f, t) == ((f, t) in wait), (f, t)
    assert sc.needs_wait("IPO", "Bull") is False and sc.needs_wait("Bear", "IPO") is False


def test_pending_restarts_when_target_group_changes():
    seq = sc.confirm_sequence(["Bear", "Recovery", "Accumulation", "Bull", "S.Bull", "Bull"])
    assert [x["Stage_Confirmed"] for x in seq] == ["Bear"] * 5 + ["Bull"]
    assert [x["Stage_Pending_Days"] for x in seq][1:5] == [1, 1, 1, 2]


def test_missing_days_and_unknown_do_not_crash():
    assert confirmed([None, "Bull", None, "Warning"]) == [None, "Bull", None, "Warning"]
    assert sc.confirmed_today([])["Stage_Confirmed"] is None
    assert confirmed(["IPO", "Bull"]) == ["IPO", "Bull"]                 # IPO ไม่มีทิศ → ทันที


def _write_hist(d: Path, n_tickers=12, n=320, seed=1):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2025-06-02", periods=n)
    for i in range(n_tickers):
        c = 10 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
        pd.DataFrame({"Date": days.strftime("%Y-%m-%d"), "Open": c, "High": c, "Low": c, "Close": np.round(c, 2),
                      "Volume": 1e6}).to_csv(d / f"T{i:02d}.csv", index=False)


def test_stage_all_matches_market_stage_raw_and_confirmed(tmp_path, monkeypatch):
    import config
    hist = tmp_path / "hist"; hist.mkdir()
    _write_hist(hist)
    monkeypatch.setattr(config, "HISTORY_DIR", hist)
    monkeypatch.setattr(config, "PINE_STAGES_FILE", tmp_path / "pine_stages.csv")
    for m in ("scan_pine_stages", "scan_stage_all"):
        sys.modules.pop(m, None)
    import scan_pine_stages
    import scan_stage_all
    monkeypatch.setattr(scan_stage_all, "OUTPUT_FILE", tmp_path / "stage_all.csv")
    scan_pine_stages.scan_pine_script_stages()
    scan_stage_all.scan_stage_all()
    a = pd.read_csv(tmp_path / "pine_stages.csv").set_index("Ticker").sort_index()
    b = pd.read_csv(tmp_path / "stage_all.csv").set_index("Ticker").sort_index()
    assert len(a) == 12
    for col in ("Stage", "Stage_Confirmed", "Stage_Pending", "Stage_Pending_Days"):
        pd.testing.assert_series_equal(a[col], b[col], check_names=False)
    import csv
    for f in ("pine_stages.csv", "stage_all.csv"):                                    # จำนวนเต็ม ไม่ใช่ 2.0
        rows = list(csv.DictReader(open(tmp_path / f, encoding="utf-8-sig")))
        assert all("." not in r["Stage_Pending_Days"] for r in rows)
    # ทุกตัว: ค่ายืนยันตรงกับการไล่กติกาบน Stage ดิบย้อนหลังเอง
    for t in a.index:
        c = pd.read_csv(hist / f"{t}.csv")["Close"]
        e15, e50, e200 = sc.emas(c)
        assert a.at[t, "Stage_Confirmed"] == sc.confirmed_today(sc.raw_stages(c, e15, e50, e200, 252))["Stage_Confirmed"]


def _transitions():
    return {"generatedAt": "x", "scan": "market-stage", "dates": ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"],
            "tickers": [{"ticker": "AAA", "runs": [["Warning", "2026-12-01", "2026-12-01"], ["Bull", "2026-12-02", "2026-12-04"]],
                         "closeByDate": {}},
                        {"ticker": "BBB", "runs": [["Bull", "2026-12-01", "2026-12-02"], ["Warning", "2026-12-03", "2026-12-04"]],
                         "closeByDate": {}}]}


def test_transitions_backfill_adds_confirmed_runs_only(tmp_path):
    root = tmp_path / "sd"; (root / "data" / "scans").mkdir(parents=True)
    data = _transitions()
    (root / "data" / "scans" / "market_stage_transitions.json").write_text(json.dumps(data), encoding="utf-8")
    assert sch.main(["--stockdesk-dir", str(root)]) == 0
    out = json.loads((root / "data" / "scans" / "market_stage_transitions.json").read_text(encoding="utf-8"))
    t = {x["ticker"]: x for x in out["tickers"]}
    assert t["AAA"]["runs"] == data["tickers"][0]["runs"]                     # ดิบไม่แตะ
    assert t["AAA"]["confirmedRuns"] == [["Warning", "2026-12-01", "2026-12-03"], ["Bull", "2026-12-04", "2026-12-04"]]
    assert t["BBB"]["confirmedRuns"] == t["BBB"]["runs"]                      # ลงทันที
    assert out["dates"] == data["dates"] and out["confirmed"]["upDays"] == 3 and out["confirmed"]["generated_at"]


def test_transitions_snapshot_value_wins_for_days_that_have_it(tmp_path):
    root = tmp_path / "sd"; (root / "data" / "scans").mkdir(parents=True)
    (root / "data" / "scans" / "market_stage_transitions.json").write_text(json.dumps(_transitions()), encoding="utf-8")
    snap = root / "data" / "history" / "2026-12-03"; snap.mkdir(parents=True)
    (snap / "market_stage.json").write_text(json.dumps([{"Ticker": "AAA", "Stage": "Bull", "Stage_Confirmed": "Bull"}]))
    sch.main(["--stockdesk-dir", str(root)])
    out = json.loads((root / "data" / "scans" / "market_stage_transitions.json").read_text(encoding="utf-8"))
    aaa = next(x for x in out["tickers"] if x["ticker"] == "AAA")
    assert aaa["confirmedRuns"] == [["Warning", "2026-12-01", "2026-12-02"], ["Bull", "2026-12-03", "2026-12-04"]]


def test_transitions_close_added_for_confirmed_run_start_only(tmp_path):
    root = tmp_path / "sd"; (root / "data" / "scans").mkdir(parents=True)
    data = _transitions(); data["tickers"][0]["closeByDate"] = {"2026-12-01": 9.0, "2026-12-02": 10.0}
    (root / "data" / "scans" / "market_stage_transitions.json").write_text(json.dumps(data), encoding="utf-8")
    snap = root / "data" / "history" / "2026-12-04"; snap.mkdir(parents=True)
    (snap / "market_stage.json").write_text(json.dumps([{"Ticker": "AAA", "Stage": "Bull", "Price": 11.5}]))
    sch.main(["--stockdesk-dir", str(root)])
    out = json.loads((root / "data" / "scans" / "market_stage_transitions.json").read_text(encoding="utf-8"))
    aaa = next(x for x in out["tickers"] if x["ticker"] == "AAA")
    assert aaa["confirmedRuns"][-1][1] == "2026-12-04"
    assert aaa["closeByDate"] == {"2026-12-01": 9.0, "2026-12-02": 10.0, "2026-12-04": 11.5}   # เดิมคงไว้ + วันเริ่มยืนยัน


@pytest.mark.parametrize("content", [None, "{not json", json.dumps({"dates": []})])
def test_transitions_missing_or_broken_file_warns_and_exits_zero(tmp_path, capsys, content):
    root = tmp_path / "sd"; (root / "data" / "scans").mkdir(parents=True)
    if content is not None:
        (root / "data" / "scans" / "market_stage_transitions.json").write_text(content, encoding="utf-8")
    assert sch.main(["--stockdesk-dir", str(root)]) == 0
    assert "WARNING" in capsys.readouterr().out
