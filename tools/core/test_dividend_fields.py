"""Div_Yield / Payout_Ratio (2_download_history.apply_dividend_fields + convert_to_json → market_stage.json)
ข้อมูลปลอมทั้งหมด (ไม่ต่อเครือข่าย)

    python -m pytest tools/core/test_dividend_fields.py
"""
import importlib.util
import math
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


dl = _load("download_history_div", "tools/core/2_download_history.py")
cj = _load("convert_to_json_div", "data/results/convert_to_json.py")


def tv_row(name="PTT", div_yield=None, payout=None):
    # index 0-4 คอลัมน์เดิม · 5-9 growth · 10-11 ปันผล (TV_DIV_COLUMNS)
    return [name, 7.4, 5.08, 12.3, 1e12, None, None, None, None, None, div_yield, payout]


def test_tv_columns_appended_after_growth():
    assert dl.TV_DIV_COLUMNS == ["dividends_yield_current", "dividend_payout_ratio_fy"]
    assert dl.TV_DIV_YIELD_IDX == 5 + len(dl.TV_GROWTH_COLUMNS)
    assert dl.TV_PAYOUT_IDX == dl.TV_DIV_YIELD_IDX + 1


def test_settrade_yield_wins_over_tradingview():
    row = {}
    dl.apply_dividend_fields(row, {"divYield": 6.12}, tv_row(div_yield=6.91, payout=66.75))
    assert row == {"Div_Yield": 6.12, "Div_Yield_Source": "settrade", "Payout_Ratio": 66.75}


def test_tradingview_fallback_when_settrade_missing():
    for sf in (None, {"divYield": None}, {"divYield": float("nan")}, {}):
        row = {}
        dl.apply_dividend_fields(row, sf, tv_row(div_yield=3.27, payout=53.2))
        assert row["Div_Yield"] == 3.27
        assert row["Div_Yield_Source"] == "tradingview"
        assert row["Payout_Ratio"] == 53.2


def test_no_source_is_none_and_zero_stays_zero():
    row = {}
    dl.apply_dividend_fields(row, None, None)
    assert row == {"Div_Yield": None, "Div_Yield_Source": None, "Payout_Ratio": None}

    row = {}
    dl.apply_dividend_fields(row, {"divYield": None}, tv_row(div_yield=None, payout=None))
    assert row == {"Div_Yield": None, "Div_Yield_Source": None, "Payout_Ratio": None}

    row = {}
    dl.apply_dividend_fields(row, {"divYield": 0}, tv_row(div_yield=4.0, payout=0))
    assert row == {"Div_Yield": 0.0, "Div_Yield_Source": "settrade", "Payout_Ratio": 0.0}  # Settrade 0 = ไม่จ่าย ไม่ fallback

    row = {}
    dl.apply_dividend_fields(row, {"divYield": None}, tv_row(div_yield=0, payout=None))
    assert row == {"Div_Yield": 0.0, "Div_Yield_Source": "tradingview", "Payout_Ratio": None}


def test_short_tv_row_and_inf():
    row = {}
    dl.apply_dividend_fields(row, None, ["PTT", 7.4, 5.0, 12.0, 1e12])  # แถวเก่าไม่มีช่องปันผล
    assert row == {"Div_Yield": None, "Div_Yield_Source": None, "Payout_Ratio": None}
    row = {}
    dl.apply_dividend_fields(row, {"divYield": float("inf")}, tv_row(div_yield=float("inf"), payout=float("-inf")))
    assert row == {"Div_Yield": None, "Div_Yield_Source": None, "Payout_Ratio": None}


def test_existing_fields_untouched():
    row = {"PE_Ratio": 7.38, "PBV": 0.89, "ROE": 0.123, "EPS": 5.08}
    dl.apply_dividend_fields(row, {"divYield": 6.12, "pe": 1, "pbv": 2}, tv_row(div_yield=6.9, payout=66.7))
    assert row["PE_Ratio"] == 7.38 and row["PBV"] == 0.89 and row["ROE"] == 0.123 and row["EPS"] == 5.08


def test_csv_to_market_stage(tmp_path, monkeypatch):
    rows = []
    for t, sf, tv in [
        ("PTT", {"divYield": 6.12}, tv_row("PTT", 6.914893, 66.751430)),
        ("CPALL", None, tv_row("CPALL", 3.267326, 53.236110)),
        ("JCK", {"divYield": None}, tv_row("JCK", 0, None)),
        ("NOTV", None, None),
    ]:
        r = {"Ticker": t, "PE_Ratio": 10.0, "ROE": 0.1, "PBV": 1.0, "EPS": 1.0}
        dl.apply_dividend_fields(r, sf, tv)
        rows.append(r)
    df = pd.DataFrame(rows)
    assert [r["Div_Yield_Source"] for r in rows] == ["settrade", "tradingview", "tradingview", None]
    for col in ["Div_Yield", "Payout_Ratio"]:  # ขั้นปัดเศษเดิมใน 2_download_history
        df[col] = pd.to_numeric(df[col], errors="coerce").round(2)
    csv = tmp_path / "daily_prices.csv"
    df.to_csv(csv, index=False, encoding="utf-8-sig")
    monkeypatch.setattr(cj, "DAILY_PRICES_FILE", csv)

    fund = cj.build_fundamentals_map()
    recs = [{"Ticker": t, "Stage": "Bull", "Price": 1.0} for t in ("PTT", "CPALL", "JCK", "NOTV", "MISSING")]
    out = {r["Ticker"]: r for r in cj.enrich_market_stage(recs, fund)}

    assert out["PTT"]["Div_Yield"] == 6.12 and out["PTT"]["Payout_Ratio"] == 66.75
    assert out["CPALL"]["Div_Yield"] == 3.27 and out["CPALL"]["Payout_Ratio"] == 53.24
    assert out["JCK"]["Div_Yield"] == 0.0 and out["JCK"]["Payout_Ratio"] is None
    assert out["NOTV"]["Div_Yield"] is None and out["NOTV"]["Payout_Ratio"] is None
    assert out["MISSING"]["Div_Yield"] is None and out["MISSING"]["Payout_Ratio"] is None
    assert {t: r["Div_Yield_Source"] for t, r in out.items()} == {
        "PTT": "settrade", "CPALL": "tradingview", "JCK": "tradingview", "NOTV": None, "MISSING": None}
    # ฟิลด์เดิมครบ + เพิ่มแค่ 2 ฟิลด์
    assert set(out["PTT"]) == {"Ticker", "Stage", "Price", "PE_Ratio", "ROE", "PBV",
                              "Div_Yield", "Payout_Ratio", "Div_Yield_Source"}
    assert out["PTT"]["PE_Ratio"] == 10.0 and out["PTT"]["PBV"] == 1.0 and out["PTT"]["ROE"] == 0.1
    for r in out.values():
        for k in ("Div_Yield", "Payout_Ratio"):
            assert r[k] is None or math.isfinite(r[k])


# --- ข้อมูลผิดรูป: ฟิลด์ปันผล = null · ไม่โยน exception · ฟิลด์เดิมครบ ---

class Weird:
    def get(self, k):
        raise RuntimeError("boom")


class BadSeq(list):
    def __getitem__(self, i):
        raise KeyError(i)


def test_malformed_sources_give_null_and_no_exception():
    base = {"PE_Ratio": 7.38, "PBV": 0.89, "ROE": 0.12, "EPS": 5.08}
    cases = [
        (Weird(), tv_row(div_yield=6.9, payout=66.7)),       # Settrade dict แปลก (get โยน)
        (["divYield", 6.1], tv_row(div_yield=6.9, payout=66.7)),  # Settrade ไม่ใช่ dict
        (None, BadSeq(["PTT"] * 12)),                        # แถว TV เข้าถึงไม่ได้
        (None, 12345),                                       # แถว TV ชนิดผิด (ไม่มี len)
    ]
    for sf, tv in cases:
        row = dict(base)
        assert dl.apply_dividend_fields(row, sf, tv) is False
        assert row == {**base, "Div_Yield": None, "Div_Yield_Source": None, "Payout_Ratio": None}

    row = dict(base)  # แถว TV เป็น dict (key หาย) → อ่านไม่ได้ = null ปกติ
    dl.apply_dividend_fields(row, None, {"name": "PTT"})
    assert row == {**base, "Div_Yield": None, "Div_Yield_Source": None, "Payout_Ratio": None}


def test_odd_values_are_null_not_errors():
    row = {}
    ok = dl.apply_dividend_fields(row, {"divYield": "n/a"}, ["PTT", 1, 2, 3, 4, 5, 6, 7, 8, 9, {"x": 1}, 10 ** 400])
    assert ok is True
    assert row == {"Div_Yield": None, "Div_Yield_Source": None, "Payout_Ratio": None}


def test_dividend_fields_converter_guards():
    assert cj.dividend_fields(Weird()) == (dict(cj.DIVIDEND_NULL), False)
    div, ok = cj.dividend_fields({"Div_Yield": "abc", "Payout_Ratio": [1], "Div_Yield_Source": ["settrade"]})
    assert ok and div == cj.DIVIDEND_NULL


def test_old_csv_without_dividend_columns(tmp_path, monkeypatch, capsys):
    csv = tmp_path / "daily_prices.csv"
    pd.DataFrame([{"Ticker": "PTT", "PE_Ratio": 7.38, "ROE": 0.12, "PBV": 0.89, "EPS": 5.08}]).to_csv(
        csv, index=False, encoding="utf-8-sig")
    monkeypatch.setattr(cj, "DAILY_PRICES_FILE", csv)
    out = cj.enrich_market_stage([{"Ticker": "PTT", "Stage": "Bull", "Price": 37.6}], cj.build_fundamentals_map())
    assert out == [{"Ticker": "PTT", "Stage": "Bull", "Price": 37.6, "PE_Ratio": 7.38, "ROE": 0.12, "PBV": 0.89,
                    "Div_Yield": None, "Payout_Ratio": None, "Div_Yield_Source": None}]
    import json
    json.dumps(out, allow_nan=False)  # เขียน market_stage.json ได้
    assert "ปันผลผิดรูป" not in capsys.readouterr().out  # ไฟล์เก่า = ไม่ใช่ข้อผิดพลาด
