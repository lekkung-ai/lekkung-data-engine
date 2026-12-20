"""
convert_to_json.py
แปลงผลลัพธ์ scan (CSV) เป็น JSON สำหรับให้ StockDesk dashboard อ่านใช้

วิธีใช้:
1. วางไฟล์นี้ไว้ใน folder ที่มีผลลัพธ์ CSV (เช่น Scan/results/)
2. แก้ INPUT_DIR / OUTPUT_DIR ด้านล่างให้ตรงกับ path จริงของคุณ
3. รัน: python convert_to_json.py
4. จะได้โฟลเดอร์ output ที่มีไฟล์ json พร้อม copy ไปวางใน dashboard/data/scans/
"""

import sys
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import pandas as pd
import json
import math
from pathlib import Path
from datetime import datetime, timezone, timedelta
import numpy as np

# data/results -> data_engine root (สำหรับ tools.scanner.utils.load_fund_tickers)
sys.path.append(str(Path(__file__).resolve().parents[2]))
from tools.scanner.utils import STALE_MAX_CUT_PCT, load_fund_tickers, load_symbol_sources  # noqa: E402
from config import HISTORY_DIR, IPO_STAGE, NEW_LISTING_DAYS  # noqa: E402

# ปรับ path ตรงนี้ให้ตรงกับเครื่องจริง
INPUT_DIR = Path(__file__).parent          # โฟลเดอร์ที่มีไฟล์ CSV ผลสแกน
OUTPUT_DIR = Path(__file__).parent / "output"  # โฟลเดอร์ที่จะเก็บไฟล์ JSON ที่แปลงแล้ว
DAILY_PRICES_FILE = INPUT_DIR / "daily_prices.csv"  # universe เต็ม พร้อม Revenue/NetProfit growth ราย ticker

FILES = {
    "sepa": "sepa_result.csv",
    "sepa_checklist": "sepa_checklist.csv",  # SEPA 8 ข้อของทุกหุ้น (รวมตัวไม่ผ่าน) → หน้า /stock/[ticker] เท่านั้น
    "oliver_kell": "oliver_kell_signals.csv",
    "kell_checklist": "kell_checklist.csv",  # Kell 7 ข้อของทุกหุ้น (รวมตัวไม่ผ่าน) → หน้า /stock/[ticker] เท่านั้น
    "market_stage": "pine_stages.csv",   # แก้บั๊กแล้ว verify ตรงกับต้นฉบับ Pine Script "Market Stage"
    "breakout": "accumulation_breakout.csv",
    "rs_ranking": "rs_ranking.csv",
    "stage_all": "stage_all.csv",        # Stage ทุกหุ้น (ไม่มี ADTV filter) สำหรับ SectorTickerGrid
    "ppbp": "ppbp_result.csv",           # Pocket Pivot Buy Point
    "lekkung": "lekkung_growth_scan.csv",
    "lekkung_incomplete": "lekkung_incomplete.csv",  # tickers past price/liquidity screen but with incomplete fundamentals - transparency list, not a scan result
    "oneil": "canslim_result.csv",
    "weinstein": "weinstein_stages_result.csv",
}

# Drop Guard — universe-wide scan ต้องคลุมทั้งตลาด (~850-880 ตัว)
# ถ้า CSV หาย/rows หล่นต่ำผิดปกติ = scanner ล่ม (ไม่ใช่ตลาดไม่มีหุ้นเข้า)
# → ไม่เขียน JSON รอบนี้ ปล่อยไฟล์ committed เดิมใน stockdesk ยืน (cp ไม่มี source = ไม่ทับ)
# selective scan (sepa/kell/breakout/ppbp/oneil/lekkung) ว่างได้ตามตลาด — ไม่อยู่ในนี้
UNIVERSE_SCANS = {"market_stage", "stage_all", "rs_ranking", "weinstein"}
MIN_UNIVERSE_ROWS = 500
# combined.json พึ่ง universe scan เหล่านี้เป็นแกน (market_stage→stage/combo,
# rs_ranking→rs_score/sort, weinstein→flag/combo). ถ้าตัวใดถูก drop แล้วยัง
# เขียน combined ต่อ = RS null / combo เพี้ยน / stage null ทั้งกระดาน หลุด Vercel
# → skip combined ถ้าตัวใดตัวหนึ่งหาย (คง combined.json เดิม)
COMBINED_DEPS = {"market_stage", "rs_ranking", "weinstein"}

# RS_Rating ของกองทุน/REIT เป็น null (3_calculate_rs.py) → pandas อ่านคอลัมน์เป็น float
# (99 → 99.0) · คืนเป็นจำนวนเต็ม + null เหมือนเดิมให้ไฟล์ที่เดิมเป็น int
# (oliver_kell ไม่อยู่ในนี้ — scan_oliver_kell.py เขียน RS_Rating เป็น float มาแต่เดิม)
INT_RS_RATING_SCANS = {"rs_ranking", "sepa", "weinstein", "sepa_checklist"}
INT_NULLABLE_COLS = ("Stage_Pending_Days", "Bar_Count_Confirmed")
# ไฟล์ใหญ่ (ทุกหุ้น) ที่ไม่มีใครอ่านด้วยตา → เขียน JSON แบบไม่เว้นวรรค ให้ไฟล์เล็ก
COMPACT_JSON_SCANS = {"sepa_checklist", "kell_checklist"}

# หมายเหตุ: ไฟล์ต่อไปนี้ "พักไว้ก่อน" ไม่ใช้ในรอบนี้
#   - wyckoff_stages.csv           -> logic คนละแบบกับ pine_stages, เก็บไว้เผื่ออนาคตแต่ไม่ใช้เป็น stage หลัก
#   - sepa_stage2_combo.csv        -> เป็นแค่ subset ของ sepa ∩ stage2 คำนวณเองได้จากไฟล์อื่น


def read_csv_safe(path: Path) -> pd.DataFrame | None:
    """อ่าน CSV โดยจัดการ BOM (﻿) ที่ Excel/Windows มักแถมมาให้อัตโนมัติ"""
    if not path.exists():
        print(f"  ⚠️  ไม่พบไฟล์: {path.name} (ข้าม)")
        return None
    return pd.read_csv(path, encoding="utf-8-sig")


def df_to_records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records"))


def build_individual_jsons() -> dict[str, list[dict]]:
    """แปลงแต่ละไฟล์ CSV เป็น JSON แยก เก็บไว้ใช้ในหน้า scanner sub-view"""
    results = {}
    for key, filename in FILES.items():
        df = read_csv_safe(INPUT_DIR / filename)
        row_count = 0 if df is None else len(df)

        # Drop Guard: universe scan หาย/น้อยผิดปกติ = ล่ม → ไม่ใส่ผลรอบนี้ (คงไฟล์เดิม)
        if key in UNIVERSE_SCANS and row_count < MIN_UNIVERSE_ROWS:
            print(f"  ❌ DROP GUARD: {filename} rows={row_count} < {MIN_UNIVERSE_ROWS} "
                  f"(universe scan ล่ม?) — ข้าม ไม่เขียน {key}.json คงไฟล์เดิม")
            continue  # ไม่ใส่ใน results → main ไม่เขียนไฟล์ → cp ไม่ทับ committed เดิม

        # Missing Guard: selective scan ที่ "CSV หายทั้งไฟล์" ≠ "รันจบแล้วไม่มีหุ้นผ่าน"
        # scanner เขียนไฟล์เสมอเมื่อรันจบ (แม้ 0 แถว) ดังนั้นไฟล์หาย = scan ล่ม/ไม่ได้รัน
        # → ไม่เขียนทับ ปล่อย JSON เดิมใน stockdesk ยืน (เหมือน drop guard ด้านบน)
        # เดิมเคสนี้เขียน [] ทับเงียบๆ ทำให้ oneil.json หายจาก 5 ตัวเหลือ 0 (2026-08-20)
        # โดยไม่มีใครแยกออกว่าเกิดจาก scanner ล่มหรือตลาดไม่มีหุ้นเข้าเกณฑ์จริง
        if df is None:
            print(f"  ❌ MISSING GUARD: ไม่พบ {filename} (scan ล่ม/ไม่ได้รัน?) — "
                  f"ข้าม ไม่เขียน {key}.json คงไฟล์เดิม")
            continue
        for col in INT_NULLABLE_COLS:  # Stage ยืนยัน (market_stage / stage_all): จำนวนเต็ม / null ไม่ใช่ 2.0
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").round().astype("Int64")
        if key in INT_RS_RATING_SCANS and "RS_Rating" in df.columns:
            df["RS_Rating"] = pd.to_numeric(df["RS_Rating"], errors="coerce").round().astype("Int64")
        records = df_to_records(df)
        results[key] = records
        print(f"  ✓ {filename}: {len(records)} แถว")
    return results


def build_growth_map() -> dict[str, dict]:
    """
    Revenue_Growth_YoY / NetProfit_Growth_QoQY ราย ticker จาก daily_prices.csv (universe เต็ม
    ทุกหุ้นที่ผ่าน step ดาวน์โหลดราคา ไม่ใช่แค่ตัวที่ผ่าน scan_lekkung_growth.py ซึ่งกรองเฉพาะหุ้นที่
    Growth เป็นบวกทั้งคู่แล้ว - ใช้อันนี้แทนเวลาต้องแยก แดง/ม่วง/เขียว ของหุ้นทั้ง universe)
    NaN ของ Yahoo (รู้ปัญหาอยู่แล้ว) ถูกเก็บเป็น None ไม่ปัดเป็น 0 เพื่อไม่ให้ปนกับ "ไม่โต"
    """
    df = read_csv_safe(DAILY_PRICES_FILE)
    if df is None or "Ticker" not in df.columns:
        return {}
    growth_map = {}
    for _, row in df.iterrows():
        yoy = row.get("Revenue_Growth_YoY")
        qoq = row.get("NetProfit_Growth_QoQY")
        growth_map[row["Ticker"]] = {
            "growth_yoy": None if pd.isna(yoy) else float(yoy),
            "growth_qoq": None if pd.isna(qoq) else float(qoq),
        }
    return growth_map


def finite_or_none(v) -> float | None:
    """ตัวเลขจำกัด → float (รวม 0) · NaN / inf / ว่าง / ไม่ใช่ตัวเลข → None"""
    try:
        f = float(v)
    except Exception:
        return None
    return f if math.isfinite(f) else None


def yield_source_or_none(v) -> str | None:
    """แหล่งของ Div_Yield: "settrade" / "tradingview" · ค่าอื่น (ว่าง / NaN จาก csv) → None"""
    return v if isinstance(v, str) and v in ("settrade", "tradingview") else None


DIVIDEND_NULL = {"Div_Yield": None, "Payout_Ratio": None, "Div_Yield_Source": None}


def dividend_fields(src) -> tuple[dict, bool]:
    """ฟิลด์ปันผลจากแถว csv / fund_map · csv เก่าไม่มีคอลัมน์ → null · ผิดรูปใดๆ → null + False (ไม่โยน)"""
    try:
        return {
            "Div_Yield": finite_or_none(src.get("Div_Yield")),
            "Payout_Ratio": finite_or_none(src.get("Payout_Ratio")),
            "Div_Yield_Source": yield_source_or_none(src.get("Div_Yield_Source")),
        }, True
    except Exception:
        return dict(DIVIDEND_NULL), False


def build_fundamentals_map() -> dict[str, dict]:
    """
    อ่าน PE_Ratio, ROE และ PBV ราย ticker จาก daily_prices.csv
    หาก EPS <= 0, EPS เป็น None, PE เป็น NaN/null, <= 0 (ขาดทุน) หรือ inf/nan จะเก็บเป็น None (null ใน JSON)
    หาก ROE เป็น NaN, null หรือ inf/nan จะเก็บเป็น None (null ใน JSON)
    หาก PBV เป็น NaN, null, <= 0 หรือ inf/nan จะเก็บเป็น None (null ใน JSON)
    """
    df = read_csv_safe(DAILY_PRICES_FILE)
    if df is None or "Ticker" not in df.columns:
        print("  ⚠️ WARNING: ไม่พบไฟล์ daily_prices.csv หรือคอลัมน์ Ticker — กำหนด PE_Ratio/ROE/PBV เป็น null")
        return {}

    fund_map = {}
    valid_pe_count = 0
    div_errors = 0

    for _, row in df.iterrows():
        ticker = row["Ticker"]
        pe_val = row.get("PE_Ratio")
        roe_val = row.get("ROE")
        pbv_val = row.get("PBV") if "PBV" in row else None
        eps_val = row.get("EPS") if "EPS" in row else None

        # EPS Guard: ถ้า EPS <= 0 หรือ EPS เป็น None/NaN/inf ให้ถือว่าไม่ผ่าน PE guard
        eps_valid = True
        if eps_val is not None and pd.notna(eps_val):
            try:
                eps_float = float(eps_val)
                if eps_float <= 0 or not math.isfinite(eps_float):
                    eps_valid = False
            except (ValueError, TypeError):
                eps_valid = False

        # PE Guard: ถ้าเป็น NaN, null, <= 0 (ขาดทุน) หรือ inf/nan ให้เป็น None
        pe = None
        if eps_valid and pd.notna(pe_val):
            try:
                pe_float = float(pe_val)
                if pe_float > 0 and math.isfinite(pe_float):
                    pe = pe_float
                    valid_pe_count += 1
            except (ValueError, TypeError):
                pe = None

        # ROE Guard: ถ้าเป็น NaN, null หรือ inf/nan ให้เป็น None
        roe = None
        if pd.notna(roe_val):
            try:
                roe_float = float(roe_val)
                if math.isfinite(roe_float):
                    roe = roe_float
            except (ValueError, TypeError):
                roe = None

        # PBV Guard: ถ้าเป็น NaN, null, <= 0 หรือ inf/nan ให้เป็น None
        pbv = None
        if pd.notna(pbv_val):
            try:
                pbv_float = float(pbv_val)
                if pbv_float > 0 and math.isfinite(pbv_float):
                    pbv = pbv_float
            except (ValueError, TypeError):
                pbv = None

        # ปันผล (%) จาก 2_download_history.apply_dividend_fields · 0 = ไม่จ่าย · ว่าง/inf/ผิดรูป → None
        div, ok = dividend_fields(row)
        div_errors += not ok
        fund_map[ticker] = {
            "PE_Ratio": pe,
            "ROE": roe,
            "PBV": pbv,
            **div,
        }

    if div_errors:
        print(f"  ⚠️ WARNING: ข้อมูลปันผลผิดรูป {div_errors} แถวใน daily_prices.csv → Div_Yield / Payout_Ratio / Div_Yield_Source = null")

    if valid_pe_count == 0:
        print("  ⚠️ WARNING: ไม่พบข้อมูล PE ที่มีค่า > 0 จาก daily_prices.csv เลย — PE_Ratio ทุกตัวจะเป็น null")

    return fund_map


def enrich_market_stage(records: list[dict], fund_map: dict[str, dict]) -> list[dict]:
    """แนบ PE_Ratio, ROE, PBV, Div_Yield และ Payout_Ratio ต่อท้ายแต่ละ record ของ market_stage พร้อมตรวจสอบ inf/nan"""
    enriched = []
    div_errors = 0
    for r in records:
        ticker = r.get("Ticker")
        fund = fund_map.get(ticker, {})
        new_rec = dict(r)

        pe = fund.get("PE_Ratio")
        if pe is not None:
            try:
                pe_float = float(pe)
                if pe_float <= 0 or not math.isfinite(pe_float):
                    pe = None
            except (ValueError, TypeError):
                pe = None

        roe = fund.get("ROE")
        if roe is not None:
            try:
                roe_float = float(roe)
                if not math.isfinite(roe_float):
                    roe = None
            except (ValueError, TypeError):
                roe = None

        pbv = fund.get("PBV")
        if pbv is not None:
            try:
                pbv_float = float(pbv)
                if pbv_float <= 0 or not math.isfinite(pbv_float):
                    pbv = None
            except (ValueError, TypeError):
                pbv = None

        new_rec["PE_Ratio"] = pe
        new_rec["ROE"] = roe
        new_rec["PBV"] = pbv
        div, ok = dividend_fields(fund)
        div_errors += not ok
        new_rec.update(div)
        enriched.append(new_rec)
    if div_errors:
        print(f"  ⚠️ WARNING: ข้อมูลปันผลผิดรูป {div_errors} แถวใน market_stage → ฟิลด์ปันผล = null")
    return enriched


def history_days(ticker: str) -> int | None:
    """จำนวนแถวราคา (วันทำการ) ในไฟล์ history ของ ticker · ไม่มีไฟล์ → None
    นับเฉพาะบรรทัดที่ขึ้นต้นด้วยวันที่ (รองรับหัวตาราง 2-3 ชั้นของ yfinance)"""
    path = HISTORY_DIR / f"{ticker}.csv"
    try:
        with open(path, encoding="utf-8") as f:
            return sum(1 for line in f if line[:4].isdigit())
    except OSError:
        return None


def confirmed_fields(ms_row: dict | None) -> dict:
    """ฟิลด์ Stage ยืนยันของ combined.json จากแถว market_stage (Stage_Confirmed / Stage_Pending / Stage_Pending_Days)
    → stage_confirmed / stage_pending / stage_pending_days · ไม่มีแถวหรือไม่มีฟิลด์ = null (ไม่คำนวณเอง · สูตรอยู่ที่ stage_core.py)"""
    r = ms_row or {}

    def s(v):
        return v if isinstance(v, str) and v.strip() else None

    days = r.get("Stage_Pending_Days")
    days = int(days) if isinstance(days, (int, float)) and not isinstance(days, bool) and days == days else None
    return {"stage_confirmed": s(r.get("Stage_Confirmed")), "stage_pending": s(r.get("Stage_Pending")),
            "stage_pending_days": days}


def build_combined(individual: dict[str, list[dict]], growth_map: dict[str, dict]) -> list[dict]:
    """
    รวมผลทุก scan เป็นตารางเดียวต่อ 1 ticker (สำหรับหน้า Scanner 'ทั้งหมด')
    universe = หุ้นที่ผ่านอย่างน้อย 1 scan (sepa / kell / wyckoff_stage / breakout)
    """
    sepa_set = {r["Ticker"] for r in individual.get("sepa", [])}
    kell_set = {r["Ticker"] for r in individual.get("oliver_kell", [])}
    breakout_set = {r["Ticker"] for r in individual.get("breakout", [])}
    lekkung_set = {r["Ticker"] for r in individual.get("lekkung", [])}
    oneil_set = {r["Ticker"] for r in individual.get("oneil", [])}
    # แถว stage "IPO" (ประวัติสั้น ไม่มี MA30) ไม่ใช่ผล Weinstein — ไม่นับเป็น flag / combo
    weinstein_set = {r["Ticker"] for r in individual.get("weinstein", []) if r.get("Stage") != IPO_STAGE}

    # ADTV floor ไม่ใช่ confluence axis เดียวกับ combo_score — หุ้น low-liquidity
    # ที่ผ่าน sepa/kell ยัง +1 คะแนนเหมือนเดิม (combo_score ไม่เปลี่ยน) แค่ propagate
    # flag มาให้ UI (Sector Map ฯลฯ) ติด marker ได้ แหล่งความจริง = Low_Liquidity
    # ที่ scan_sepa.py/scan_oliver_kell.py คำนวณแล้ว ไม่คำนวณ ADTV ซ้ำที่นี่
    low_liquidity_set = (
        {r["Ticker"] for r in individual.get("sepa", []) if r.get("Low_Liquidity")}
        | {r["Ticker"] for r in individual.get("oliver_kell", []) if r.get("Low_Liquidity")}
    )

    stage_map = {r["Ticker"]: r["Stage"] for r in individual.get("market_stage", [])}
    # Stage ยืนยัน (แบบ D · stage_core.py) จาก market_stage.json · เพิ่มเป็นฟิลด์ใหม่ ไม่เขียนทับ "stage" (ค่าดิบ)
    # ไฟล์ที่ยังไม่มีฟิลด์ → ไม่มีคีย์ในแผนที่ → stage_confirmed = null และ combo ใช้ค่าดิบเหมือนเดิม
    stage_ms = {r["Ticker"]: r for r in individual.get("market_stage", [])}
    price_map_stage = {r["Ticker"]: r["Price"] for r in individual.get("market_stage", [])}
    price_map_sepa = {r["Ticker"]: r["Price"] for r in individual.get("sepa", [])}
    price_map_kell = {r["Ticker"]: r["Price"] for r in individual.get("oliver_kell", [])}
    price_map_breakout = {r["Ticker"]: r["Price"] for r in individual.get("breakout", [])}
    price_map_lekkung = {r["Ticker"]: r["Price"] for r in individual.get("lekkung", []) if "Price" in r}
    price_map_oneil = {r["Ticker"]: r["Price"] for r in individual.get("oneil", []) if "Price" in r}
    rs_map = {r["Ticker"]: r["RS_Rating"] for r in individual.get("rs_ranking", [])}
    rs_raw_map = {r["Ticker"]: r.get("RS_Raw") for r in individual.get("rs_ranking", [])}
    fund_tickers = load_fund_tickers()
    price_map_weinstein = {r["Ticker"]: r["Price"] for r in individual.get("weinstein", []) if "Price" in r}

    universe = sepa_set | kell_set | breakout_set | lekkung_set | oneil_set | weinstein_set | set(stage_map.keys())

    combined = []
    for ticker in sorted(universe):
        stage = stage_map.get(ticker)
        confirmed = confirmed_fields(stage_ms.get(ticker))
        # pine_stages ใช้ชื่อ Bull / S.Bull แทน "Stage 2" แบบ Weinstein/Wyckoff
        # combo_score นับขาขึ้นจาก Stage ยืนยัน (ไม่มีค่ายืนยัน = ค่าดิบ) — ดิบเพิ่งเป็น Bull ยังไม่ยืนยัน D+10 −1.54% vs ยืนยัน +0.21%
        is_uptrend = (confirmed["stage_confirmed"] or stage) in ("Bull", "S.Bull")

        price = (
            price_map_stage.get(ticker)
            or price_map_sepa.get(ticker)
            or price_map_kell.get(ticker)
            or price_map_breakout.get(ticker)
            or price_map_lekkung.get(ticker)
            or price_map_oneil.get(ticker)
            or price_map_weinstein.get(ticker)
            or 0.0
        )

        flags = [ticker in sepa_set, ticker in kell_set, ticker in breakout_set, is_uptrend, ticker in weinstein_set]
        combo_score = sum(flags)

        combined.append({
            "ticker": ticker,
            "price": price,
            "sepa": ticker in sepa_set,
            "kell": ticker in kell_set,
            "breakout": ticker in breakout_set,
            "lekkung": ticker in lekkung_set,
            "oneil": ticker in oneil_set,
            "weinstein": ticker in weinstein_set,
            "stage": stage,
            **confirmed,
            "rs_score": rs_map.get(ticker),
            "RS_Raw": rs_raw_map.get(ticker),
            "Is_Fund": str(ticker).upper() in fund_tickers,
            "combo_score": combo_score,
            "growth_yoy": growth_map.get(ticker, {}).get("growth_yoy"),
            "growth_qoq": growth_map.get(ticker, {}).get("growth_qoq"),
            "Low_Liquidity": ticker in low_liquidity_set,
            "History_Days": (hd := history_days(ticker)),
            "Is_New_Listing": hd is not None and hd < NEW_LISTING_DAYS,
        })

    # เรียงตาม combo_score มาก -> น้อย แล้วตาม rs_score มาก -> น้อย
    combined.sort(key=lambda r: (-r["combo_score"], -(r["rs_score"] or 0)))
    return combined

NOT_IN_UNIVERSE_REASON = "ไม่อยู่ใน active_symbols (ไม่มีใน TradingView และ sector_map) — เพิกถอน / เปลี่ยนชื่อ"


def drop_not_in_universe(combined: list[dict], sources: dict[str, str] | None) -> tuple[list[dict], dict]:
    """ตัดแถวของ ticker ที่ไม่อยู่ใน active_symbols (universe ของรอบนี้จาก 1_get_symbols.py) ออกจาก combined

    ที่มา: ไฟล์ราคาของหุ้นที่เพิกถอน / เปลี่ยนชื่อ ยังค้างใน cache ของ data/history → scanner ยังอ่าน (ด่าน stale
    20 วันทำการค่อยตัด · THCOM → GST ค้าง 4 สัปดาห์) · active_symbols = TradingView ∪ sector_map ∪ grace
    จึงยังมีหุ้นที่พักซื้อขาย (F&D, S&J) / ไม่มีใน TradingView แต่อยู่ใน sector_map ครบ — ด่าน stale เดิมไม่แตะ

    ไม่ตัดอะไรเลย (+ เตือน) เมื่อ: อ่าน active_symbols ไม่ได้ · ต้องตัดเกิน STALE_MAX_CUT_PCT ของ combined
    (= ไฟล์ universe น่าจะเสีย ใช้เกณฑ์เดียวกับด่าน stale) · คืน (แถวที่เหลือ, บันทึกสำหรับ combined.json)"""
    if sources is None:
        print("  ⚠️ WARNING: อ่าน active_symbols ไม่ได้ — ไม่ตัด ticker ที่ไม่อยู่ใน universe ออกจาก combined.json รอบนี้")
        return combined, {"status": "skipped_no_active_symbols", "count": 0, "tickers": []}
    universe = {str(t).upper() for t in sources}
    cut = sorted({r["ticker"] for r in combined if str(r["ticker"]).upper() not in universe})
    if len(cut) > STALE_MAX_CUT_PCT * len(combined):
        print(f"  ⚠️ WARNING: ticker ใน combined ที่ไม่อยู่ใน active_symbols มี {len(cut)}/{len(combined)} ตัว "
              f"(> {STALE_MAX_CUT_PCT:.0%} — active_symbols น่าจะเสีย) — ไม่ตัดรอบนี้")
        return combined, {"status": "skipped_too_many", "count": 0, "tickers": [],
                          "not_in_universe": cut}
    if cut:
        print(f"  ✂️ combined.json: ตัด {len(cut)} ticker ที่ไม่อยู่ใน active_symbols (เพิกถอน / เปลี่ยนชื่อ): {', '.join(cut)}")
    drop = set(cut)
    kept = [r for r in combined if r["ticker"] not in drop]
    return kept, {"status": "ok", "count": len(cut),
                  "tickers": [{"ticker": t, "reason": NOT_IN_UNIVERSE_REASON} for t in cut]}


def build_nvdr(output_dir: Path):
    nvdr_path = Path(__file__).resolve().parents[1] / 'nvdr_history.csv'
    if not nvdr_path.exists():
        print("  ⚠️ ไม่พบไฟล์ nvdr_history.csv (ข้ามการสร้าง nvdr.json)")
        return
        
    df = pd.read_csv(nvdr_path)
    if df.empty:
        return
        
    # หาวันที่ล่าสุด
    latest_date = df['Date'].max()
    df_today = df[df['Date'] == latest_date].copy()
    
    # 5-day aggregate (all rows in the file up to 30 days are there, we just take the last 5 unique dates)
    unique_dates = sorted(df['Date'].unique(), reverse=True)
    dates_5d = unique_dates[:5]
    df_5d = df[df['Date'].isin(dates_5d)].copy()
    
    agg_5d = df_5d.groupby('Symbol').agg({
        'Buy': 'sum',
        'Sell': 'sum',
        'Total': 'sum',
        'Net': 'sum'
    }).reset_index()
    
    out = {
        "latest_date": latest_date,
        "today": json.loads(df_today.to_json(orient="records")),
        "5d": json.loads(agg_5d.to_json(orient="records"))
    }
    
    out_file = output_dir / "nvdr.json"
    out_file.write_text(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(f"  ✓ nvdr.json: {len(df_today)} ticker (today), {len(agg_5d)} ticker (5d)")



def main():
    OUTPUT_DIR.mkdir(exist_ok=True)
    print("กำลังแปลง CSV เป็น JSON...\n")

    # Single timestamp for every file this run produces. Individual scan
    # files (lekkung.json etc.) stay bare arrays for backward compatibility -
    # their own freshness is tracked in the sibling generated_at.json
    # manifest below instead of a wrapper object, so each scan page can show
    # ITS OWN data's actual generation time instead of borrowing
    # combined.json's (which used to silently drift out of sync whenever a
    # partial/manual copy updated one but not the other - see the
    # 2026-07-14/15 "header says yesterday, table says today" incident).
    generated_at = datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%dT%H:%M:%S+07:00")

    individual = build_individual_jsons()

    # แนบข้อมูล PE_Ratio และ ROE ลงใน market_stage
    fund_map = build_fundamentals_map()
    if "market_stage" in individual and individual["market_stage"]:
        individual["market_stage"] = enrich_market_stage(individual["market_stage"], fund_map)

    for key, records in individual.items():
        out_path = OUTPUT_DIR / f"{key}.json"
        fmt = {"separators": (",", ":")} if key in COMPACT_JSON_SCANS else {"indent": 2}
        out_path.write_text(json.dumps(records, ensure_ascii=False, allow_nan=False, **fmt), encoding="utf-8")

    generated_at_manifest = {key: generated_at for key in individual.keys()}
    (OUTPUT_DIR / "generated_at.json").write_text(
        json.dumps(generated_at_manifest, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    print(f"  ✓ generated_at.json: {len(generated_at_manifest)} scan keys stamped {generated_at}")

    # combined พึ่ง market_stage เป็นแกน (stage/is_uptrend/combo_score) — ถ้า stage ถูก drop
    # แล้วยังเขียน combined ต่อ = universe หด + stage=null ทั้งกระดาน + combo_score เพี้ยน หลุดไป Vercel
    # → ถ้า market_stage ไม่ผ่าน guard รอบนี้ ให้ skip combined ด้วย (คง combined.json เดิม)
    missing_deps = [k for k in COMBINED_DEPS if k not in individual]
    if missing_deps:
        print(f"  ❌ DROP GUARD: combined dep ถูก drop {missing_deps} — ข้ามเขียน combined.json (กัน silent corruption: RS null / combo เพี้ยน / stage null) คงไฟล์เดิม")
    else:
        print("\nกำลังรวมข้อมูลทุก scan เข้าตารางเดียว (combined.json)...")
        growth_map = build_growth_map()
        combined = build_combined(individual, growth_map)
        combined, excluded = drop_not_in_universe(combined, load_symbol_sources()[0])
        combined_path = OUTPUT_DIR / "combined.json"
        combined_out = {
            "generated_at": generated_at,
            "data": combined,
            # เพิ่ม: ticker ที่ตัดออกเพราะไม่อยู่ใน universe รอบนี้ (เพิกถอน / เปลี่ยนชื่อ) พร้อมเหตุผล
            "excluded_not_in_universe": excluded,
        }
        combined_path.write_text(json.dumps(combined_out, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        print(f"  ✓ combined.json: {len(combined)} ticker (ผ่านอย่างน้อย 1 scan)")
    
    print("\nกำลังประมวลผล NVDR...")
    build_nvdr(OUTPUT_DIR)

    print(f"\n✅ เสร็จแล้ว ไฟล์ JSON ทั้งหมดอยู่ที่: {OUTPUT_DIR.resolve()}")
    print("ขั้นต่อไป: copy ไฟล์ทั้งหมดในโฟลเดอร์ output/ ไปวางที่ dashboard/data/scans/")


if __name__ == "__main__":
    main()
