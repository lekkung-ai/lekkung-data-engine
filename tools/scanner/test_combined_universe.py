"""combined.json ตัด ticker ที่ไม่อยู่ใน active_symbols (เพิกถอน / เปลี่ยนชื่อ) — convert_to_json.drop_not_in_universe"""
import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))


def _conv():
    spec = importlib.util.spec_from_file_location("convert_to_json", ROOT / "data/results/convert_to_json.py")
    conv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conv)
    return conv


def _rows(*tickers):
    return [{"ticker": t, "price": 1.0} for t in tickers]


# universe จริงรอบ 2026-12-09: F&D / S&J พักซื้อขาย และ FE / KWC ไม่มีใน TradingView แต่อยู่ใน sector_map
# → อยู่ใน active_symbols (Source = sector_map) · THRE (เพิกถอน 1 ธ.ค.) / KOOL (→ CLV) / TR (ไทยเรยอน) ไม่อยู่
# + หุ้นปกติอีก 40 ตัว (ตัด 3/50 = 6% < STALE_MAX_CUT_PCT 10% แบบข้อมูลจริง 3/869)
OTHERS = [f"S{i:02d}" for i in range(40)]
SOURCES = {"PTT": "tv", "BANPU": "tv", "F&D": "sector_map", "S&J": "sector_map", "FE": "sector_map",
           "KWC": "sector_map", "THREH": "tv", "CLV": "tv", **{t: "tv" for t in OTHERS}}
COMBINED = _rows("PTT", "BANPU", "F&D", "S&J", "FE", "KWC", "THREH", "THRE", "KOOL", "TR", *OTHERS)


def test_delisted_and_renamed_are_cut_with_reason(capsys):
    conv = _conv()
    kept, excluded = conv.drop_not_in_universe(COMBINED, SOURCES)
    assert {r["ticker"] for r in kept} == set(SOURCES) - {"CLV"}  # CLV ยังไม่มีใน combined
    assert excluded["status"] == "ok" and excluded["count"] == 3
    assert [x["ticker"] for x in excluded["tickers"]] == ["KOOL", "THRE", "TR"]
    assert all(x["reason"] == conv.NOT_IN_UNIVERSE_REASON for x in excluded["tickers"])
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "KOOL, THRE, TR" in out  # log บรรทัดเดียว


def test_suspended_and_not_on_tradingview_are_kept():
    conv = _conv()
    kept, _ = conv.drop_not_in_universe(COMBINED, SOURCES)
    names = {r["ticker"] for r in kept}
    assert {"F&D", "S&J"} <= names      # พักซื้อขาย
    assert {"FE", "KWC"} <= names       # ไม่มีใน TradingView แต่ยังอยู่ใน sector_map
    assert [r["ticker"] for r in kept] == [r["ticker"] for r in COMBINED if r["ticker"] in SOURCES]  # ลำดับเดิม


def test_nothing_cut_when_everything_is_in_universe():
    conv = _conv()
    rows = _rows("PTT", "BANPU")
    kept, excluded = conv.drop_not_in_universe(rows, SOURCES)
    assert kept == rows and excluded == {"status": "ok", "count": 0, "tickers": []}


def test_missing_active_symbols_cuts_nothing_and_warns(capsys):
    conv = _conv()
    kept, excluded = conv.drop_not_in_universe(COMBINED, None)
    assert kept == COMBINED
    assert excluded == {"status": "skipped_no_active_symbols", "count": 0, "tickers": []}
    assert "WARNING" in capsys.readouterr().out


def test_broken_universe_file_cuts_nothing(capsys):
    """ต้องตัดเกิน STALE_MAX_CUT_PCT = active_symbols น่าจะเสีย → ไม่ตัด (เกณฑ์เดียวกับด่าน stale)"""
    conv = _conv()
    kept, excluded = conv.drop_not_in_universe(COMBINED, {"PTT": "tv"})
    assert kept == COMBINED
    assert excluded["status"] == "skipped_too_many" and excluded["count"] == 0
    assert "WARNING" in capsys.readouterr().out


def test_unreadable_active_symbols_file_returns_none(tmp_path, monkeypatch):
    """load_symbol_sources() อ่านไฟล์ไม่ได้ → None → drop_not_in_universe ไม่ตัดอะไร (job ไม่แดง)"""
    import config
    from tools.scanner import utils
    monkeypatch.setattr(config, "SYMBOLS_FILE", tmp_path / "missing.csv")
    assert utils.load_symbol_sources() == (None, False)
    (tmp_path / "ok.csv").write_text("Ticker,Source\nPTT,tv\nF&D,sector_map\n", encoding="utf-8")
    monkeypatch.setattr(config, "SYMBOLS_FILE", tmp_path / "ok.csv")
    assert utils.load_symbol_sources() == ({"PTT": "tv", "F&D": "sector_map"}, True)


def test_main_writes_excluded_field(tmp_path, monkeypatch):
    """main(): combined.json ไม่มีตัวที่ถูกตัด + มีฟิลด์ excluded_not_in_universe + generated_at"""
    conv = _conv()
    stage = pd.DataFrame({"Ticker": ["PTT", "THRE"] * 300, "Stage": "Bull", "Price": 1.0})
    for name in ("pine_stages.csv", "rs_ranking.csv", "weinstein_stages_result.csv", "stage_all.csv"):
        df = stage.copy()
        if name == "rs_ranking.csv":
            df = pd.DataFrame({"Ticker": stage.Ticker, "RS_Rating": 50, "RS_Raw": 0.1})
        df.to_csv(tmp_path / name, index=False)
    monkeypatch.setattr(conv, "INPUT_DIR", tmp_path)
    monkeypatch.setattr(conv, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(conv, "DAILY_PRICES_FILE", tmp_path / "daily_prices.csv")
    monkeypatch.setattr(conv, "load_symbol_sources", lambda: ({"PTT": "tv"}, True))
    monkeypatch.setattr(conv, "STALE_MAX_CUT_PCT", 0.9)
    conv.main()
    out = json.loads((tmp_path / "output" / "combined.json").read_text(encoding="utf-8"))
    assert out["generated_at"]
    assert [r["ticker"] for r in out["data"]] == ["PTT"]
    assert out["excluded_not_in_universe"]["tickers"] == [{"ticker": "THRE", "reason": conv.NOT_IN_UNIVERSE_REASON}]


def _individual(ms_rows):
    return {"market_stage": ms_rows, "rs_ranking": [], "weinstein": []}


def test_combined_adds_confirmed_stage_and_keeps_raw(monkeypatch):
    """combined.json: stage = ดิบเดิม · stage_confirmed / stage_pending / stage_pending_days จาก market_stage
    · combo_score นับขาขึ้นจาก Stage ยืนยัน (ไม่มีค่ายืนยัน = ดิบ)"""
    conv = _conv()
    monkeypatch.setattr(conv, "load_fund_tickers", lambda: set())
    monkeypatch.setattr(conv, "history_days", lambda t: 500)
    ms = [{"Ticker": "OR", "Price": 12.45, "Stage": "S.Bull", "Stage_Confirmed": "Warning",
           "Stage_Pending": "S.Bull", "Stage_Pending_Days": 1},
          {"Ticker": "UP", "Price": 5.0, "Stage": "Warning", "Stage_Confirmed": "Bull",
           "Stage_Pending": None, "Stage_Pending_Days": None},
          {"Ticker": "OLD", "Price": 3.0, "Stage": "Bull"}]          # ไฟล์เก่าไม่มีฟิลด์
    rows = {r["ticker"]: r for r in conv.build_combined(_individual(ms), {})}
    assert rows["OR"]["stage"] == "S.Bull" and rows["OR"]["stage_confirmed"] == "Warning"
    assert rows["OR"]["stage_pending"] == "S.Bull" and rows["OR"]["stage_pending_days"] == 1
    assert rows["OR"]["combo_score"] == 0                            # ดิบขึ้นแต่ยังไม่ยืนยัน → ไม่ได้คะแนน
    assert rows["UP"]["stage"] == "Warning" and rows["UP"]["combo_score"] == 1
    assert rows["UP"]["stage_pending"] is None and rows["UP"]["stage_pending_days"] is None
    assert rows["OLD"]["stage_confirmed"] is None and rows["OLD"]["combo_score"] == 1   # ไม่มีค่ายืนยัน = ดิบ
    assert list(rows["OR"])[:10] == ["ticker", "price", "sepa", "kell", "breakout", "lekkung", "oneil",
                                     "weinstein", "stage", "stage_confirmed"]
