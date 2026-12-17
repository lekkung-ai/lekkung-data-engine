"""หุ้นเปลี่ยนชื่อ (tools/core/ticker_renames.py + 2_download_history ส่วน [Rename] / ดึงซ้ำทีละตัว) + health_check H18
ข้อมูลปลอมทั้งหมด (ไม่ต่อเครือข่าย)

    python -m pytest tools/core/test_ticker_renames.py
"""
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.core import ticker_renames as tr  # noqa: E402


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


health = _load("health_check_renames", "scripts/health_check.py")
dl = _load("download_history_renames", "tools/core/2_download_history.py")


def frame(start: str, end: str, base: float = 1.0) -> pd.DataFrame:
    idx = pd.bdate_range(start, end)
    close = base + np.arange(len(idx)) * 0.01
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": 1000}, index=idx)


def multi(df: pd.DataFrame, sym: str) -> pd.DataFrame:
    """รูปแบบที่ yfinance 1.x คืนเมื่อดึงตัวเดียว (Price, Ticker)"""
    out = df.copy()
    out.columns = pd.MultiIndex.from_product([df.columns, [sym]], names=["Price", "Ticker"])
    return out


# ------------------------------------------------------------------ ticker_renames
def test_load_renames_reads_file_and_ignores_bad_rows(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"renames": [{"new": "clv", "old": "KOOL"}, {"new": "X"}, {"new": "A", "old": "A"}, "junk"]}),
                 encoding="utf-8")
    assert tr.load_renames(p) == {"CLV": "KOOL"}
    assert tr.load_renames(tmp_path / "missing.json") == {}


def test_repo_rename_file_has_clv_and_no_merger():
    renames = tr.load_renames()
    assert renames.get("CLV") == "KOOL"
    assert "BANPU" not in renames and "THREH" not in renames  # ควบรวม / ปรับโครงสร้าง ห้ามต่อราคา


def test_needs_alias():
    assert tr.needs_alias(None, 200)
    assert tr.needs_alias(frame("2026-12-11", "2026-12-17"), 200)
    assert not tr.needs_alias(frame("2025-01-01", "2026-12-17"), 200)


def test_stitch_prefers_new_name_on_overlap():
    old = frame("2026-01-01", "2026-12-15", base=5.0)
    new = frame("2026-12-11", "2026-12-17", base=9.0)
    out = tr.stitch(old, new)
    assert out.index.is_unique and out.index.is_monotonic_increasing
    assert out.index[0] == old.index[0] and out.index[-1] == new.index[-1]
    assert out.loc["2026-12-11", "Close"] == 9.0  # วันซ้ำ = ชื่อใหม่
    assert len(out) == len(old[old.index < new.index[0]]) + len(new)


def test_pick_with_alias_only_when_longer():
    full_new = frame("2024-01-01", "2026-12-17")
    assert tr.pick_with_alias(full_new, frame("2026-07-01", "2026-12-15")) is None  # Yahoo ย้ายประวัติแล้ว
    assert len(tr.pick_with_alias(frame("2026-12-11", "2026-12-17"), frame("2024-01-01", "2026-12-15"))) > 200
    assert len(tr.pick_with_alias(None, frame("2024-01-01", "2026-12-10"))) > 200


# ------------------------------------------------------------------ 2_download_history
def test_retry_single_ticker_handles_multiindex_columns(monkeypatch):
    """yfinance 1.x ตัวเดียว = คอลัมน์ 2 ชั้น · เดิม dropna(subset=["Close"]) เป็น KeyError → ดึงซ้ำล้มทุกตัว"""
    monkeypatch.setattr(dl.yf, "download", lambda *a, **k: multi(frame("2025-01-01", "2026-12-17"), "ABC.BK"))
    monkeypatch.setattr(dl, "RETRY_SLEEP_SEC", 0)
    df = dl.retry_single_ticker_download("ABC")
    assert df is not None and "Close" in df.columns and len(df) > 200


def _fake_yahoo(data):
    def fake(sym, **k):
        return multi(data[sym], sym) if sym in data else pd.DataFrame()
    return fake


def test_apply_rename_aliases_stitches_old_name(monkeypatch, tmp_path):
    monkeypatch.setattr(dl.ticker_renames, "load_renames", lambda: {"CLV": "KOOL"})
    monkeypatch.setattr(dl, "HISTORY_DIR", tmp_path)
    monkeypatch.setattr(dl, "RETRY_SLEEP_SEC", 0)
    monkeypatch.setattr(dl.yf, "download", _fake_yahoo({"CLV.BK": frame("2026-12-11", "2026-12-17"),
                                                        "KOOL.BK": frame("2026-07-17", "2026-12-15")}))
    frame("2024-01-01", "2026-12-10").to_csv(tmp_path / "KOOL.csv")  # cache ของ CI (ประวัติเต็มชื่อเดิม)
    fresh, failed = {}, ["CLV", "OTHER"]
    used = dl.apply_rename_aliases(fresh, failed, ["CLV", "OTHER"])
    assert used == ["CLV"] and failed == ["OTHER"]
    df = fresh["CLV"]
    assert df.index[0] == pd.Timestamp("2024-01-01") and df.index[-1] == pd.Timestamp("2026-12-17")
    assert len(df) >= dl.FULL_HISTORY_MIN_ROWS


def test_apply_rename_aliases_leaves_full_new_history(monkeypatch, tmp_path):
    monkeypatch.setattr(dl.ticker_renames, "load_renames", lambda: {"CLV": "KOOL"})
    monkeypatch.setattr(dl, "HISTORY_DIR", tmp_path)
    called = []
    monkeypatch.setattr(dl.yf, "download", lambda *a, **k: called.append(a) or pd.DataFrame())
    full = frame("2024-01-01", "2026-12-17")
    fresh = {"CLV": full}
    assert dl.apply_rename_aliases(fresh, [], ["CLV"]) == []
    assert fresh["CLV"] is full and called == []  # ไม่ดึงอะไรเพิ่ม


def test_apply_rename_aliases_nothing_usable_keeps_old_path(monkeypatch, tmp_path):
    monkeypatch.setattr(dl.ticker_renames, "load_renames", lambda: {"CLV": "KOOL"})
    monkeypatch.setattr(dl, "HISTORY_DIR", tmp_path)
    monkeypatch.setattr(dl, "RETRY_SLEEP_SEC", 0)
    monkeypatch.setattr(dl.yf, "download", lambda *a, **k: pd.DataFrame())
    fresh, failed = {}, ["CLV"]
    assert dl.apply_rename_aliases(fresh, failed, ["CLV"]) == []
    assert failed == ["CLV"] and "CLV" not in fresh


# ------------------------------------------------------------------ health_check H18
class FakeGit:
    def __init__(self, files):
        self.files = files

    def read(self, path, rev=None):
        v = self.files.get(path)
        return None if v is None else json.dumps(v).encode()


def _h18(tmp_path, combined, sources, dropped=(), short=None, history=None, sector_map=None):
    sym = tmp_path / "active_symbols.csv"
    pd.DataFrame({"Ticker": list(sources), "Source": list(sources.values())}).to_csv(sym, index=False)
    fr = tmp_path / "price_freshness.json"
    fr.write_text(json.dumps({"dropped_tickers": list(dropped)}), encoding="utf-8")
    sh = tmp_path / "short_history.json"
    sh.write_text(json.dumps({"tickers": short or {}}), encoding="utf-8")
    hist = tmp_path / "history"
    hist.mkdir(exist_ok=True)
    for t, df in (history or {}).items():
        df.to_csv(hist / f"{t}.csv")
    git = FakeGit({"data/scans/combined.json": {"data": [{"ticker": t} for t in combined]},
                   "data/scans/sector_map.json": {"ticker_to_sector": sector_map or {}}})
    return health.check_h18(git, sym, fr, sh, hist, date(2026, 12, 17))


def test_h18_pass_when_universe_all_in_combined(tmp_path):
    [(hid, _, ok, value)] = _h18(tmp_path, ["PTT", "AOT"], {"PTT": "tv", "AOT": "tv"})
    assert hid == "H18" and ok is True and "missing (on TradingView + in sector_map)=none" in value


def test_h18_warns_with_stage_for_missing(tmp_path):
    stock = {"sector": "Services", "subsector": ""}
    res = _h18(tmp_path, ["PTT"], {"PTT": "tv", "CLV": "tv", "NEWIPO": "tv", "OLD": "grace", "SUSP": "sector_map",
                                   "XREIT": "tv", "VAYU1": "tv"},
               dropped=["CLV", "VAYU1"], short={"NEWIPO": 12},
               history={"OLD": frame("2026-01-01", "2026-11-02")},
               sector_map={"XREIT": {"sector": "Property", "subsector": "Property Fund & REITs"}, "PTT": stock,
                           "CLV": stock, "NEWIPO": stock, "OLD": stock, "SUSP": stock})
    [(hid, _, ok, value)] = res
    assert ok == health.WARN
    assert "CLV (tv): ดาวน์โหลด Yahoo ไม่ได้" in value
    assert "NEWIPO (tv): ประวัติสั้น 12 แถว" in value
    assert "OLD (grace): ไฟล์ราคาค้าง" in value
    assert "['SUSP']" in value          # sector_map อย่างเดียว: แสดง ไม่เตือน
    assert "XREIT" not in value          # กองทุน/REIT ไม่นับ
    assert "not in sector_map (no warn)=['VAYU1']" in value   # ตัดประจำ ไม่อยู่ใน sector_map: แสดง ไม่เตือน


def test_h18_only_unmapped_missing_does_not_warn(tmp_path):
    [(_, _, ok, value)] = _h18(tmp_path, ["PTT"], {"PTT": "tv", "VAYU1": "tv"}, dropped=["VAYU1"])
    assert ok is True and "['VAYU1']" in value


def test_h18_only_sector_map_missing_does_not_warn(tmp_path):
    [(_, _, ok, value)] = _h18(tmp_path, ["PTT"], {"PTT": "tv", "FE": "sector_map"})
    assert ok is True and "['FE']" in value


def test_h18_no_symbols_file_warns_not_fails(tmp_path):
    git = FakeGit({"data/scans/combined.json": {"data": []}})
    [(_, _, ok, _)] = health.check_h18(git, tmp_path / "nope.csv", tmp_path / "f.json", tmp_path / "s.json",
                                       tmp_path, date(2026, 12, 17))
    assert ok == health.WARN


def test_h18_wired_into_main_and_skipped_on_non_trading_day():
    src = (ROOT / "scripts" / "health_check.py").read_text(encoding="utf-8")
    main = src[src.index("def main()"):]
    assert "check_h18(" in main
    i = main.index("check_h18(")
    assert "if not args.non_trading_day" in main[i - 120:i]
