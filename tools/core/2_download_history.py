import json
import math
import os
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Force UTF-8 encoding for standard output/error on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import pandas as pd
import yfinance as yf

try:
    from tools.core.growth_period import (annual_is_fresh, fy_end_month, growth_vs_year_ago, quarter_is_fresh,
                                          quarter_label, short_fy, short_quarter, to_date)
    from tools.core.settrade_helper import get_authenticated_session, fetch_settrade_fundamentals
    from tools.core.set_index_source import update_set_index_csv, update_set_index_volume
    from tools.core.price_freshness import build_payload, write_payload
    from tools.core import price_gaps
    from tools.core.stock_tv_source import fetch_stock_daily
    from tools.core import ticker_renames
    from tools.core.trading_calendar import (MISSING_DATA_SHARE, SET_INDEX_FILE, drop_copy_rows, drop_dates,
                                             holiday_dates, index_dates, last_csv_date, missing_data_days)
except ImportError:
    from growth_period import (annual_is_fresh, fy_end_month, growth_vs_year_ago, quarter_is_fresh,
                               quarter_label, short_fy, short_quarter, to_date)
    from settrade_helper import get_authenticated_session, fetch_settrade_fundamentals
    from set_index_source import update_set_index_csv, update_set_index_volume
    from price_freshness import build_payload, write_payload
    import price_gaps
    from stock_tv_source import fetch_stock_daily
    import ticker_renames
    from trading_calendar import (MISSING_DATA_SHARE, SET_INDEX_FILE, drop_copy_rows, drop_dates,
                                  holiday_dates, index_dates, last_csv_date, missing_data_days)

warnings.filterwarnings("ignore")


# 🔌 เชื่อมต่อ config.py
sys.path.append(str(Path(__file__).resolve().parents[2]))
from config import (CHUNK_SIZE, DAILY_FILE, FULL_HISTORY_MIN_ROWS, FUND_WORKERS, HISTORY_DIR, RESULTS_DIR,
                    PRICE_FALLBACK_MAX_STALE_BUSINESS_DAYS, PRICE_FRESHNESS_FILE,
                    PRICE_FALLBACK_WARN_PCT, PRICE_OUTAGE_BULK_FAILURES, PRICE_GAP_FRESH_LAG_DAYS,
                    PRICE_GAP_MARKET_WIDE_SHARE, PRICE_GAP_MIN_MISSING_DAYS, PRICE_GAP_TV_ADJUSTMENT,
                    PRICE_GAP_TV_BARS, PRICE_GAP_TV_FETCH_CAP, PRICE_GAP_TV_FORCED, PRICE_GAP_WINDOW_DAYS,
                    PRICE_SOURCES_FILE,
                    SET_INDEX_FETCH_PERIOD,
                    SET_INDEX_YF_SYMBOL, SHORT_HISTORY_FILE, SHORT_HISTORY_MIN_ROWS,
                    SYMBOLS_FILE)
from tools.scanner.utils import STALE_TRADING_DAYS_LISTED, load_symbol_sources  # noqa: E402

# Source ใน active_symbols ที่ถือว่ายังจดทะเบียนอยู่ (เหมือน _LISTED_SOURCES ของ iter_stock_files)
LISTED_SOURCES = frozenset({"tv", "grace", "listed"})

RETRY_MAX_TRIES = 2
RETRY_SLEEP_SEC = 2.0

# 📦 Growth Cache — เก็บค่า Revenue_Growth_YoY / NetProfit_Growth_QoQY ที่เคยดึงสำเร็จ
# ข้ามรอบรัน เพื่อเติมให้ตัวที่ดึงพลาดในรอบนี้ (Yahoo .financials/.quarterly_financials
# คืนค่าว่างแบบสุ่ม ~40% ต่อ request โดยไม่มี error ให้ retry จับได้ในรอบเดียว)
GROWTH_CACHE_FILE = HISTORY_DIR.parent / "cache" / "growth_cache.csv"
GROWTH_CACHE_MAX_AGE_DAYS = 100  # ~1 ไตรมาส เกินนี้ถือว่าหมดอายุ ไม่เอามาเติม
# วิธีคำนวณของค่าใน cache (คอลัมน์ {col}_calc) — ใช้เติมได้เฉพาะค่าที่คำนวณด้วยวิธีปัจจุบัน
# 2 = เทียบงวดเดียวกันปีก่อนตามวันที่ (growth_vs_year_ago) · ไม่มี/ต่ำกว่า = shift(4)/iloc ตามตำแหน่ง (ผิดเมื่อมีงวดขาด)
GROWTH_CALC_VERSION = 2


def fetch_fundamentals(ticker: str) -> Tuple[str, Dict[str, Any]]:
    """ฟังก์ชันย่อยสำหรับดึงงบการเงินแบบรวดเร็ว"""
    try:
        # --- 💡 ส่วนคำนวณ QoQY ---
        qoqy_growth = None
        qoqy_ref_period = None
        qoqy_note = None  # เหตุผลที่ QoQY คำนวณไม่ได้ → Growth_Note (ถ้าไม่มีแหล่งอื่นเติม)
        yf_t = f"{ticker}.BK"
        stock = yf.Ticker(yf_t)

        # 1. ดึงข้อมูลงบการเงินรายไตรมาส
        qf = stock.quarterly_financials

        # 2. QoQY = ไตรมาสล่าสุด เทียบไตรมาสที่ period end ห่าง 12 เดือนพอดี (growth_vs_year_ago — ตามวันที่
        # ไม่ใช่ shift(4) ตามตำแหน่ง ซึ่งผิดเมื่อ Yahoo มีไตรมาสขาด) · ไม่มีไตรมาสนั้น (IPO / Yahoo ส่งงบมาไม่ครบ)
        # → QoQY = None + เหตุผล แต่ field อื่นยังคำนวณต่อ (ไม่เดา ไม่เทียบไตรมาสอื่นแทน)
        if qf.empty or "Net Income" not in qf.index:
            qoqy_note = "ไม่มีงบรายไตรมาส"
        else:
            n_q = len(qf.columns)
            g, qoqy_ref_period, qoqy_note = growth_vs_year_ago(
                qf.loc["Net Income"], f"ไตรมาสไม่พอ ({n_q}/5)" if n_q < 5 else "ไม่มีไตรมาสเดียวกันปีก่อน")
            qoqy_growth = None if g is None else g * 100

        # --- 💡 ส่วนคำนวณ Annual Revenue Growth & Annual Net Income Growth ---
        ann_rev_growth = None
        ann_rev_ref_period = None
        ann_profit_growth = None
        ann_profit_ref_period = None
        f = stock.financials
        if not f.empty:
            # ปีล่าสุด เทียบปีที่ period end ห่าง 12 เดือนพอดี (ตามวันที่ · ไม่มีปีนั้น → None ไม่เทียบปีอื่นแทน)
            if "Total Revenue" in f.index:
                ann_rev_growth, ann_rev_ref_period, _ = growth_vs_year_ago(f.loc["Total Revenue"])
            if "Net Income" in f.index:
                ann_profit_growth, ann_profit_ref_period, _ = growth_vs_year_ago(f.loc["Net Income"])

        # --- ส่วนดึงข้อมูล Snapshot เดิม ---
        info = stock.info
        return ticker, {
            "PE_Ratio": info.get("trailingPE", None),
            "EPS": info.get("trailingEps"),
            "Revenue": info.get("totalRevenue"),
            "ROE": info.get("returnOnEquity"),
            "Revenue_Growth_YoY": ann_rev_growth,  # 👈 ใช้ค่า Annual ที่คำนวณเอง
            "Revenue_Growth_YoY_ref": ann_rev_ref_period,  # 📦 period end (growth cache + ตัวกันงบค้าง)
            "Profit_Growth_YoY": ann_profit_growth,  # 👈 ใช้ค่า Annual Net Income ที่คำนวณเอง (CANSLIM)
            "Profit_Growth_YoY_ref": ann_profit_ref_period,  # 📦 period end (ตัวกันงบค้าง)
            "NetProfit_Growth_QoQY": qoqy_growth,  # 👈 ใช้ค่า QoQ ที่คำนวณเอง
            "NetProfit_Growth_QoQY_ref": qoqy_ref_period,  # 📦 period end (growth cache + ตัวกันงบค้าง)
            "NetProfit_Growth_QoQY_note": qoqy_note,  # 📦 เหตุผลที่ไม่มีค่า (apply_growth_freshness → Growth_Note)
            "Market_Cap": info.get("marketCap"),
        }
    except Exception:
        return ticker, {
            "PE_Ratio": None,
            "EPS": None,
            "Revenue": None,
            "ROE": None,
            "Revenue_Growth_YoY": None,
            "Revenue_Growth_YoY_ref": None,
            "Profit_Growth_YoY": None,
            "Profit_Growth_YoY_ref": None,
            "NetProfit_Growth_QoQY": None,
            "NetProfit_Growth_QoQY_ref": None,
            "NetProfit_Growth_QoQY_note": None,
            "Market_Cap": None,
        }


def _load_growth_cache() -> Dict[str, Dict[str, Any]]:
    """โหลด growth cache เดิม (ถ้ามี) เป็น dict คีย์ด้วย Ticker"""
    if not GROWTH_CACHE_FILE.exists():
        return {}
    df = pd.read_csv(GROWTH_CACHE_FILE)
    df["Ticker"] = df["Ticker"].astype(str).str.strip()
    return {row["Ticker"]: row.to_dict() for _, row in df.iterrows()}


def _save_growth_cache(cache: Dict[str, Dict[str, Any]]) -> None:
    GROWTH_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "Ticker",
        "Revenue_Growth_YoY",
        "Revenue_Growth_YoY_ref_period",
        "Revenue_Growth_YoY_fetched_date",
        "NetProfit_Growth_QoQY",
        "NetProfit_Growth_QoQY_ref_period",
        "NetProfit_Growth_QoQY_fetched_date",
        "Revenue_Growth_YoY_calc",
        "NetProfit_Growth_QoQY_calc",
    ]
    df = pd.DataFrame(list(cache.values()))
    if df.empty:
        df = pd.DataFrame(columns=cols)
    else:
        df = df.reindex(columns=cols)
    df.to_csv(GROWTH_CACHE_FILE, index=False, encoding="utf-8-sig")


def _is_fresh(fetched_date_str: Any) -> bool:
    if fetched_date_str is None or (isinstance(fetched_date_str, float) and pd.isna(fetched_date_str)):
        return False
    try:
        fetched = datetime.strptime(str(fetched_date_str)[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    return (date.today() - fetched).days <= GROWTH_CACHE_MAX_AGE_DAYS


def _has_value(v: Any) -> bool:
    """ตัวเลขจริง (ไม่ใช่ None / NaN / ±inf)"""
    try:
        return v is not None and math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def apply_growth_cache_fallback(fundamental_data: Dict[str, Dict[str, Any]], today: Optional[date] = None) -> None:
    """เติม Revenue_Growth_YoY / NetProfit_Growth_QoQY ที่ Yahoo รอบนี้ไม่มีค่า (หรือได้ไตรมาสค้าง) ด้วยค่าจาก
    cache ที่เคยดึงสำเร็จ (ถ้ายังไม่หมดอายุ) และอัปเดต cache ด้วยค่าที่ดึงสำเร็จรอบนี้
    ค่าจาก cache ใช้ได้เฉพาะเมื่องวดของมันยังเป็นงวดล่าสุดที่ควรมี (growth_period) — cache เก็บข้ามรอบ
    (CI: daily-scan.yml "Restore/Save growth cache" · ไม่ commit ใน repo) จึงอาจเป็นงวดเก่าได้เสมอ
    ไม่มีไฟล์ (รอบแรก / restore ไม่ได้) → cache ว่าง ทำงานต่อตามปกติ
    ค่าค้างที่เหลือ → apply_growth_freshness ตัดสิน (แหล่งถัดไป / null + เหตุผล)
    ไม่แตะ field อื่น ไม่แตะ threshold/logic การกรองใดๆ — แก้แค่ที่มาของค่า growth
    """
    cache = _load_growth_cache()
    today = today or date.today()
    today_str = today.isoformat()
    recovered_from_cache = 0
    refused_stale = 0

    for ticker, data in fundamental_data.items():
        entry = cache.get(ticker, {"Ticker": ticker})
        fy = fy_end_month(data.get("Revenue_Growth_YoY_ref"), entry.get("Revenue_Growth_YoY_ref_period"))
        period_ok = {
            "Revenue_Growth_YoY": lambda p: annual_is_fresh(p, today),
            "NetProfit_Growth_QoQY": lambda p: quarter_is_fresh(p, today, fy),
        }
        for col, is_period_fresh in period_ok.items():
            ref = data.get(f"{col}_ref")
            data[f"{col}_src"] = "yahoo"
            # อ่าน cache ก่อนเขียนทับด้วยค่ารอบนี้
            cached_val, cached_ref = entry.get(col), entry.get(f"{col}_ref_period")
            cache_usable = (_is_fresh(entry.get(f"{col}_fetched_date")) and _has_value(cached_val)
                            and _has_value(entry.get(f"{col}_calc"))
                            and int(float(entry[f"{col}_calc"])) == GROWTH_CALC_VERSION)
            cache_ok = cache_usable and is_period_fresh(cached_ref)
            live_ok = data.get(col) is not None and is_period_fresh(ref)
            # งวดใหม่ที่สุดชนะ · งวดเท่ากัน → ค่ารอบนี้ (Yahoo) ก่อน cache
            cache_newer = cache_ok and (not live_ok or to_date(cached_ref) > to_date(ref))
            if data.get(col) is not None and not cache_newer:
                entry[col] = data[col]
                entry[f"{col}_ref_period"] = str(ref)[:10] if ref is not None else None
                entry[f"{col}_fetched_date"] = today_str
                entry[f"{col}_calc"] = GROWTH_CALC_VERSION
            if live_ok and not cache_newer:
                continue
            if not cache_usable:
                continue
            if not cache_ok:
                refused_stale += 1
                if data.get(col) is not None:  # ค่ารอบนี้ (แม้ค้าง) ใหม่กว่า cache ที่ค้างเสมอ
                    continue
            data[col] = cached_val
            data[f"{col}_ref"] = cached_ref
            data[f"{col}_src"] = "cache"
            recovered_from_cache += 1

        cache[ticker] = entry

    _save_growth_cache(cache)
    print(
        f"   📦 [Growth Cache] เติมค่าจาก cache ที่เคยดึงสำเร็จ {recovered_from_cache} field "
        f"(ในนั้นงวดค้าง {refused_stale} field → ตัวกันงบค้างตัดสินต่อ), "
        f"cache สะสมทั้งหมด {len(cache)} ticker"
    )


# ⏳ ตัวกันงบค้าง: (คอลัมน์, index ใน tv_dict ของค่า, ของ period end, งบปี?, ตัวคูณ TradingView → หน่วยของคอลัมน์ ณ จุดนี้)
# Revenue/Profit ยังเป็นอัตราส่วน (×100 ตอนสร้าง df_daily) · QoQY เป็น % แล้ว · TradingView ส่ง % มา
GROWTH_FIELDS = (
    ("NetProfit_Growth_QoQY", 5, 6, False, 1.0, "Growth_Quarter_End"),
    ("Revenue_Growth_YoY", 7, 9, True, 0.01, "Rev_Growth_Period_End"),
    ("Profit_Growth_YoY", 8, 9, True, 0.01, "Profit_Growth_Period_End"),
)
TV_GROWTH_COLUMNS = ["net_income_yoy_growth_fq", "fiscal_period_end_fq", "total_revenue_yoy_growth_fy",
                     "net_income_yoy_growth_fy", "fiscal_period_end_fy"]
# ปันผล · ต่อท้ายคำขอ TradingView เดิม (ไม่เพิ่มคำขอ) → index 10-11 ของแถว scanner
# dividends_yield_current = % (fallback ของ divYield Settrade) · dividend_payout_ratio_fy = % ปีงบล่าสุด
# (ตรงกับ DPS_fy / EPS_fy ทุกตัวที่จ่าย · ช่อง _ttm คืน 0 ทั้งที่จ่ายจริง เช่น CPALL จึงไม่ใช้)
TV_DIV_COLUMNS = ["dividends_yield_current", "dividend_payout_ratio_fy"]
TV_DIV_YIELD_IDX = 10
TV_PAYOUT_IDX = 11


def apply_dividend_fields(row: Dict[str, Any], sf: Optional[Dict[str, Any]], tv: Optional[list]) -> bool:
    """Div_Yield (%) = Settrade divYield → TradingView dividends_yield_current → None
    Payout_Ratio (%) = TradingView dividend_payout_ratio_fy → None
    Div_Yield_Source = "settrade" | "tradingview" | None (ตาม Div_Yield ที่ได้)
    ค่า 0 จากแหล่ง = 0 (ไม่จ่าย) · ว่าง/NaN/inf = ไม่มีค่า (ไม่เดา) · ปัด 2 ตำแหน่งตอนเขียน CSV
    ข้อมูลผิดรูป (sf / tv ชนิดแปลก · key หาย) → ทั้ง 3 ฟิลด์ = None แล้วคืน False · ไม่โยน exception
    (ผู้เรียกนับแล้ว print เตือน 1 บรรทัด · ฟิลด์อื่นของแถวไม่ถูกแตะ)"""
    def num(v: Any) -> Optional[float]:
        try:
            f = float(v)
        except Exception:
            return None
        return f if math.isfinite(f) else None

    def tv_at(i: int) -> Optional[float]:
        return num(tv[i]) if tv and len(tv) > i else None

    try:
        st_yield = num(sf.get("divYield")) if sf else None
        tv_yield = tv_at(TV_DIV_YIELD_IDX)
        payout = tv_at(TV_PAYOUT_IDX)
    except Exception:
        row["Div_Yield"], row["Div_Yield_Source"], row["Payout_Ratio"] = None, None, None
        return False
    if st_yield is not None:
        row["Div_Yield"], row["Div_Yield_Source"] = st_yield, "settrade"
    elif tv_yield is not None:
        row["Div_Yield"], row["Div_Yield_Source"] = tv_yield, "tradingview"
    else:
        row["Div_Yield"], row["Div_Yield_Source"] = None, None
    row["Payout_Ratio"] = payout
    return True


def apply_growth_freshness(rows: List[Dict[str, Any]], tv_dict: Dict[str, list], today: date) -> None:
    """ทุกค่า growth ต้องมาจากงวดล่าสุดที่ควรมีแล้ว (growth_period: เส้นตาย SET 45/60 วัน + ผ่อน 7 วัน)
    แหล่งที่งวดยังสด (Yahoo/cache, TradingView scanner ซึ่งมี period end ของตัวเอง) → งวดใหม่ที่สุดชนะ
    (งวดเท่ากัน → Yahoo/cache ก่อน)
    ไม่มีแหล่งสด → null (ไม่เติมค่าเอง) + Growth_Stale = งวดที่ค้าง (scan_lekkung_growth ใส่กลุ่มงบไม่ครบ)
    QoQY ที่คำนวณไม่ได้เลย (ไตรมาสไม่พอ / ไม่มีงบรายไตรมาส) และไม่มีแหล่งอื่นเติม → Growth_Note = เหตุผล
    เขียนงวดที่ใช้ลงคอลัมน์ period end + Growth_Quarter ("2026Q2") + Growth_Source ของ QoQY"""
    counts: Dict[str, int] = {}

    def bump(k: str) -> None:
        counts[k] = counts.get(k, 0) + 1

    for row in rows:
        tv = tv_dict.get(row["Ticker"]) or []

        def tv_at(i: int) -> Any:
            return tv[i] if len(tv) > i and tv[i] is not None else None

        fy = fy_end_month(row.get("Revenue_Growth_YoY_ref"), tv_at(9))
        stale_notes = []
        qoqy_note = row.pop("NetProfit_Growth_QoQY_note", None)
        for col, vi, pi, annual, scale, period_col in GROWTH_FIELDS:
            def is_period_fresh(p: Any) -> bool:
                return annual_is_fresh(p, today) if annual else quarter_is_fresh(p, today, fy)

            value, ref = row.get(col), row.pop(f"{col}_ref", None)
            src = row.pop(f"{col}_src", "yahoo")
            # ทุกแหล่งที่ผ่านตัวกันความใหม่ → งวดใหม่ที่สุดชนะ (ฤดูงบ: TradingView มีงวดใหม่ก่อน Yahoo/cache)
            # งวดเท่ากัน → ลำดับเดิม Yahoo/cache ก่อน TradingView (max คืนตัวแรกเมื่อเท่ากัน)
            primary_ok = _has_value(value) and is_period_fresh(ref)
            candidates = [(value, ref, src)] if primary_ok else []
            if _has_value(tv_at(vi)) and is_period_fresh(tv_at(pi)):
                candidates.append((float(tv_at(vi)) * scale, tv_at(pi), "tv"))
            if candidates:
                best = max(candidates, key=lambda c: to_date(c[1]))
                if best[2] == "tv":
                    bump(f"{col}: {'older' if primary_ok else 'stale' if _has_value(value) else 'missing'} → tv")
                value, ref, src = best
            else:
                if _has_value(value):
                    bump(f"{col}: stale → null")
                    stale_notes.append(f"{col} {(short_fy if annual else short_quarter)(ref)}")
                value, ref, src = None, None, None
            row[col] = value
            d = to_date(ref)
            row[period_col] = d.isoformat() if d else None
            if col == "NetProfit_Growth_QoQY":
                row["Growth_Source"] = src
        row["Growth_Quarter"] = quarter_label(row["Growth_Quarter_End"])
        row["Growth_Stale"] = "; ".join(stale_notes) or None
        row["Growth_Note"] = qoqy_note if row["NetProfit_Growth_QoQY"] is None and qoqy_note else None
        if row["Growth_Note"]:
            bump(f"NetProfit_Growth_QoQY: {qoqy_note.split(' (')[0]} → null")

    print(f"   ⏳ [Growth งวดล่าสุด] ณ {today}: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "ทุกค่าเป็นงวดล่าสุดแล้ว"))


def business_days_between(d1: date, d2: date) -> int:
    """Count business days (Mon-Fri) strictly between d1 and d2 (d2 > d1),
    exclusive of d1, inclusive of d2. Same Mon-Fri approximation used
    elsewhere in this codebase (SET holidays not excluded)."""
    count = 0
    d = d1
    while d < d2:
        d += timedelta(days=1)
        if d.weekday() < 5:
            count += 1
    return count


def add_indicator_columns(df: pd.DataFrame) -> pd.DataFrame:
    """SMA 50/150/200 + 52W High/Low on a copy of an OHLCV frame (written into the history file)."""
    df = df.copy()
    df["SMA_50"] = df["Close"].rolling(window=50).mean().round(2)
    df["SMA_150"] = df["Close"].rolling(window=150).mean().round(2)
    df["SMA_200"] = df["Close"].rolling(window=200).mean().round(2)
    # True 52-week high/low uses the day's actual intraday High/Low, not
    # the closing price - a Close-based rolling max can never be exceeded
    # by that same day's own Close, which made "at the 52W high" trivially
    # true for any stock closing at a multi-month high and inflated the
    # scanner's "NH" (near-high) badge across an implausibly large share
    # of the universe on ordinary days.
    df["52W_High"] = df["High"].rolling(window=252).max().round(2)
    df["52W_Low"] = df["Low"].rolling(window=252).min().round(2)
    return df


def drop_holiday_rows_from_files(holidays, skip: set, missing_days=None) -> Tuple[int, int]:
    """ตัดแถววันหยุด + แถวสำเนาในวันข้อมูลหาย (missing_days) ออกจากไฟล์หุ้นที่รอบนี้ไม่ได้เขียนใหม่
    (stale fallback / ticker ที่หลุด universe) แล้วคำนวณคอลัมน์ SMA/52W ใหม่ · ไม่แตะ SET_INDEX.csv
    · คืน (จำนวนไฟล์, จำนวนแถว) ที่ตัด"""
    if not holidays and not missing_days:
        return 0, 0
    files = rows = 0
    for path in HISTORY_DIR.glob("*.csv"):
        if path.name == SET_INDEX_FILE or path.stem in skip:
            continue
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
        except Exception as e:  # ไฟล์เสีย — ปล่อยไว้ให้ fallback / stale filter จัดการเหมือนเดิม
            print(f"   ⚠️ [Holiday] อ่าน {path.name} ไม่ได้ ({type(e).__name__}) — ข้าม")
            continue
        if not isinstance(df.index, pd.DatetimeIndex):
            continue
        cleaned = drop_copy_rows(drop_dates(df, holidays), missing_days)
        if len(cleaned) == len(df):
            continue
        if {"Close", "High", "Low"} <= set(cleaned.columns):
            cleaned = add_indicator_columns(cleaned)
        cleaned.to_csv(path)
        files += 1
        rows += len(df) - len(cleaned)
    return files, rows


MISSING_DATA_FILE = RESULTS_DIR / "missing_data_days.json"


def write_missing_data_days(days: Dict[Any, Tuple[int, int]], dropped: int) -> None:
    """MISSING_DATA_FILE: วันข้อมูลหายที่เจอในข้อมูลที่โหลดรอบนี้ (trading_calendar.missing_data_days)
    — health_check H11 อ่าน · เขียนทุกรอบ (ว่างก็เขียน) ไม่ให้รายการเก่าค้าง"""
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "threshold_share": MISSING_DATA_SHARE,
        "rows_dropped": dropped,
        "days": [{"date": str(d), "copy_rows": c, "rows": n, "share": round(c / n, 4)}
                 for d, (c, n) in sorted(days.items())],
    }
    MISSING_DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    MISSING_DATA_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def write_short_history(short_history: Dict[str, int]) -> None:
    """SHORT_HISTORY_FILE: หุ้นที่แถวดิบ < FULL_HISTORY_MIN_ROWS (IPO) รอบนี้ — อ่านโดย
    tools/scanner/utils.load_short_history · เขียนทุกรอบ (ว่างก็เขียน) ไม่ให้รายชื่อเก่าค้าง"""
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "min_rows_kept": SHORT_HISTORY_MIN_ROWS,
        "full_history_min_rows": FULL_HISTORY_MIN_ROWS,
        "tickers": dict(sorted(short_history.items())),
    }
    SHORT_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    SHORT_HISTORY_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if short_history:
        print(f"\n🆕 [IPO] หุ้นประวัติสั้น {len(short_history)} ตัว (เก็บไฟล์ ไม่เข้า RS / scanner): "
              + ", ".join(f"{t}({n})" for t, n in sorted(short_history.items())))


def build_snapshot_row(ticker: str, df: pd.DataFrame, data_date: str, fallback: bool) -> Optional[Dict[str, Any]]:
    """Compute technical columns + build the daily_snapshot row dict for one
    ticker's OHLCV dataframe. Used for both freshly-downloaded data and
    stale-file fallback data (the latter already has SMA/52W columns
    precomputed from whenever the file was last refreshed)."""
    if len(df) < 2:
        return None
    if fallback:
        # Stale file already has SMA/52W columns computed - reuse as-is.
        last_row = df.iloc[-1]
        prev_row = df.iloc[-2]
    else:
        df = add_indicator_columns(df)
        save_file = HISTORY_DIR / f"{ticker}.csv"
        df.to_csv(save_file)
        last_row = df.iloc[-1]
        prev_row = df.iloc[-2]

    pct_change = ((last_row["Close"] - prev_row["Close"]) / prev_row["Close"]) * 100

    return {
        "Date": data_date,
        "Ticker": ticker,
        "Close": round(last_row["Close"], 2),
        "Change_Pct": round(pct_change, 2),
        "Volume": int(last_row["Volume"]),
        "SMA_50": last_row["SMA_50"],
        "SMA_150": last_row["SMA_150"],
        "SMA_200": last_row["SMA_200"],
        "52W_High": last_row["52W_High"],
        "52W_Low": last_row["52W_Low"],
        "data_date": data_date,
        "fallback": fallback,
    }


def _flat_columns(df: pd.DataFrame) -> pd.DataFrame:
    """คอลัมน์ 2 ชั้นของ yf.download ตัวเดียว (Price, Ticker) → ชั้นเดียวแบบไฟล์จากล็อต (data[yf_t])
    yfinance 1.x คืน multi_level_index=True เสมอ → df.dropna(subset=["Close"]) ของตัวเดียวเป็น KeyError
    (ก่อน 2026-12 ดึงซ้ำทีละตัวจึงล้มทุกตัวเงียบ ๆ เพราะ except กลืน)"""
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)
    return df


def retry_single_ticker_download(ticker: str) -> Optional[pd.DataFrame]:
    """Short, per-ticker retry for a ticker that failed the bulk batch
    download - yfinance's bulk multi-ticker calls occasionally drop/empty a
    handful of tickers for no persistent reason (same random-empty-response
    behavior documented for .financials/.quarterly_financials elsewhere in
    this file); a couple of individual retries often succeeds where the
    batch call didn't."""
    yf_t = f"{ticker}.BK"
    for attempt in range(RETRY_MAX_TRIES):
        try:
            df = yf.download(yf_t, period="3y", interval="1d", auto_adjust=True, progress=False)
            if df is not None and not df.empty:
                df = _flat_columns(df)
                note_nan_close(ticker, df)
                df = df.dropna(subset=["Close"])
                if len(df) >= SHORT_HISTORY_MIN_ROWS:
                    return df
        except Exception:
            pass
        time.sleep(RETRY_SLEEP_SEC)
    return None


def download_yahoo_any_rows(symbol: str) -> Optional[pd.DataFrame]:
    """ราคา Yahoo ของ symbol แบบไม่มีเกณฑ์แถวขั้นต่ำ (ชื่อเดิม / ชื่อใหม่ที่ Yahoo มีไม่กี่แถว · tools/core/ticker_renames.py)
    ล้ม / ว่าง → None (ไม่จด nan_close)"""
    for _ in range(RETRY_MAX_TRIES):
        try:
            df = yf.download(f"{symbol}.BK", period="3y", interval="1d", auto_adjust=True, progress=False)
            if df is not None and not df.empty:
                df = _flat_columns(df).dropna(subset=["Close"])
                if not df.empty:
                    return df
        except Exception:  # noqa: BLE001
            pass
        time.sleep(RETRY_SLEEP_SEC)
    return None


def read_cached_history(ticker: str) -> Optional[pd.DataFrame]:
    """ไฟล์ HISTORY_DIR/{ticker}.csv เดิม (อ่านแบบ load_stale_fallback) · ไม่มี / อ่านไม่ได้ / ว่าง → None"""
    path = HISTORY_DIR / f"{ticker}.csv"
    try:
        df = pd.read_csv(path, index_col=0, parse_dates=True) if path.exists() else None
    except Exception:  # noqa: BLE001
        return None
    return None if df is None or df.empty else df.dropna(subset=["Close"])


def apply_rename_aliases(fresh: Dict[str, pd.DataFrame], still_failed: List[str], tickers: List[str]) -> List[str]:
    """หุ้นเปลี่ยนชื่อที่ Yahoo ยังไม่มีประวัติใต้ชื่อใหม่ → ต่อราคาชื่อเดิมเข้าไป (แก้ fresh / still_failed ตรงนี้)
    คืนรายชื่อที่ใช้ชื่อเดิมช่วย (log + ตามรอยได้) · ล้มทั้งหมด = คงทางเดิม (fallback / ตัดออก ตามปกติ)"""
    used: List[str] = []
    try:
        renames = ticker_renames.load_renames()
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ [Rename] อ่าน ticker_renames.json ไม่ได้: {type(e).__name__}: {e}")
        return used
    for new in [t for t in tickers if t in renames]:
        new_df = fresh.get(new)
        if not ticker_renames.needs_alias(new_df, FULL_HISTORY_MIN_ROWS):
            continue
        old = renames[new]
        if new_df is None:
            # ล็อต + ดึงซ้ำตัดตัวที่ < SHORT_HISTORY_MIN_ROWS ทิ้ง → ดึงแถวของชื่อใหม่ที่มีอยู่ (หลังเปลี่ยนชื่อไม่กี่วัน) มาต่อด้วย
            new_df = download_yahoo_any_rows(new)
        # ชื่อเดิม: ไฟล์ใน cache (CI เก็บ data/history ข้ามรอบ · ประวัติเต็มก่อนเปลี่ยนชื่อ) + แถวที่ Yahoo ยังมีใต้ชื่อเดิม
        old_df = ticker_renames.stitch(read_cached_history(old), download_yahoo_any_rows(old))
        new_df = _flat_columns(new_df) if new_df is not None else None
        # ต่อกันยาวกว่า → ใช้ผลต่อ · ไม่ยาวกว่า (Yahoo ย้ายประวัติมาชื่อใหม่แล้ว) → ใช้ชื่อใหม่อย่างเดียว
        merged = ticker_renames.pick_with_alias(new_df, old_df)
        if merged is None:
            merged = new_df
        if merged is None or len(merged) < SHORT_HISTORY_MIN_ROWS:
            print(f"  ⚠️ [Rename] {new} (เดิม {old}): Yahoo ชื่อใหม่ {0 if new_df is None else len(new_df)} แถว · "
                  f"ชื่อเดิม {0 if old_df is None else len(old_df)} แถว — ต่อกันแล้วยังไม่พอ คงทางเดิม")
            continue
        fresh[new] = merged
        if new in still_failed:
            still_failed.remove(new)
        used.append(new)
        print(f"  🔀 [Rename] {new} ← {old}: Yahoo ชื่อใหม่ {0 if new_df is None else len(new_df)} แถว + ชื่อเดิม "
              f"→ {len(merged)} แถว ({merged.index[0].date()} → {merged.index[-1].date()})")
    return used


def load_stale_fallback(ticker: str, today: date) -> Optional[Dict[str, Any]]:
    """Reuse the existing data/history/{ticker}.csv file when fresh download
    (bulk + retry) both failed. Refuses files older than
    PRICE_FALLBACK_MAX_STALE_BUSINESS_DAYS business days - past that point a
    ticker is more likely suspended/delisted than Yahoo being flaky, and
    silently reusing ancient data would let a ghost linger in scan results
    indefinitely."""
    stale_path = HISTORY_DIR / f"{ticker}.csv"
    if not stale_path.exists():
        print(f"   ⚠️ [Fallback] {ticker}: no history file at all (never downloaded, or the cache miss lost it), dropped")
        return None
    try:
        df = pd.read_csv(stale_path, index_col=0, parse_dates=True)
    except Exception as e:
        print(f"   ⚠️ [Fallback] {ticker}: history file unreadable ({e}), dropped")
        return None
    if df.empty:
        print(f"   ⚠️ [Fallback] {ticker}: history file empty, dropped")
        return None

    last_date = df.index[-1].date()
    age = business_days_between(last_date, today)
    if age > PRICE_FALLBACK_MAX_STALE_BUSINESS_DAYS:
        print(f"   ⚠️ [Fallback] {ticker}: stale >{PRICE_FALLBACK_MAX_STALE_BUSINESS_DAYS}d (last data {last_date}), dropped")
        return None

    row = build_snapshot_row(ticker, df, last_date.strftime("%Y-%m-%d"), fallback=True)
    if row is None:
        print(f"   ⚠️ [Fallback] {ticker}: stale file too short, dropped")
    return row


PRICE_GAPS_FILE = RESULTS_DIR / "price_gaps.json"
# ticker -> (แถว, วันแรก, วันล่าสุด) ของแถวดิบที่ Volume > 0 แต่ Close ว่าง รอบนี้ (ก่อน dropna · price_gaps.json)
NAN_CLOSE: Dict[str, Tuple[int, date, date]] = {}


def note_nan_close(ticker: str, raw: pd.DataFrame) -> None:
    """จดแถว Close ว่างก่อน dropna — ไม่แก้ข้อมูล · พังก็ไม่กระทบการโหลด"""
    try:
        stats = price_gaps.nan_close_stats(raw)
    except Exception:  # noqa: BLE001
        return
    if stats:
        NAN_CLOSE[ticker] = stats


def price_gap_settings() -> Dict[str, Any]:
    return {
        "window_days": PRICE_GAP_WINDOW_DAYS,
        "min_missing_days": PRICE_GAP_MIN_MISSING_DAYS,
        "fresh_lag_days": PRICE_GAP_FRESH_LAG_DAYS,
        "market_wide_share": PRICE_GAP_MARKET_WIDE_SHARE,
        "forced_tickers": list(PRICE_GAP_TV_FORCED),
        "tv_fetch_cap": PRICE_GAP_TV_FETCH_CAP,
        "tv_adjustment": PRICE_GAP_TV_ADJUSTMENT,
        "stale_max_trading_days": STALE_TRADING_DAYS_LISTED,
    }


def fetch_tv_stock(ticker: str) -> pd.DataFrame:
    """ราคาทั้งชุดของหุ้นจาก TradingView (tools/core/stock_tv_source.py) · ล้ม → raise"""
    return fetch_stock_daily(ticker, PRICE_GAP_TV_BARS, PRICE_GAP_TV_ADJUSTMENT)


def scan_price_gaps(fresh: Dict[str, pd.DataFrame], still_failed: List[str], tickers: List[str],
                    today: date) -> price_gaps.RefillResult:
    """ตรวจรูของหุ้นที่โหลดสดรอบนี้เทียบวันที่ของ SET_INDEX.csv → เติมจาก TradingView ตามกติกาใน
    tools/core/price_gaps.py → แก้ fresh / still_failed ตรงนี้ (ทั้งไฟล์จาก TV / ส่งไปใช้ไฟล์ TV เดิม) แล้วเขียน
    PRICE_GAPS_FILE (ว่างก็เขียน) · พังเมื่อไร ห้ามล้ม pipeline — เขียนไฟล์ที่บอกว่าตรวจไม่ได้แทน (H16 เตือน)"""
    index_csv = HISTORY_DIR / SET_INDEX_FILE
    try:
        days = index_dates(index_csv)
        scan = price_gaps.detect_gaps(
            fresh, days, window=PRICE_GAP_WINDOW_DAYS, min_missing=PRICE_GAP_MIN_MISSING_DAYS,
            fresh_lag=PRICE_GAP_FRESH_LAG_DAYS, wide_share=PRICE_GAP_MARKET_WIDE_SHARE)
        if scan.window:
            # Yahoo หยุดส่ง (แท่งล่าสุดไม่สด): ยังจดทะเบียน + ไม่เก่าเกินเกณฑ์ด่าน stale เดิม → ส่อง TradingView
            # หลังรายชื่อบังคับ + รูกลางข้อมูล (ใช้เพดานเดียวกัน) · ด่าน stale เดิม (iter_stock_files) ไม่เปลี่ยน
            stale_list, not_checked = price_gaps.stale_candidates(
                scan, days, sources=load_symbol_sources()[0], listed=LISTED_SOURCES,
                max_age=STALE_TRADING_DAYS_LISTED, nan_close=NAN_CLOSE)
            res = price_gaps.refill_from_tradingview(
                fresh, scan, tickers, forced=PRICE_GAP_TV_FORCED, cap=PRICE_GAP_TV_FETCH_CAP, fetcher=fetch_tv_stock,
                prev_sources=price_gaps.read_sources(PRICE_SOURCES_FILE), history_dir=HISTORY_DIR, today=today,
                max_stale_bdays=PRICE_FALLBACK_MAX_STALE_BUSINESS_DAYS, stale=stale_list)
            res.stale_not_checked = not_checked
        else:
            res = price_gaps.RefillResult()
        payload = price_gaps.build_payload(scan, res.items, settings=price_gap_settings(),
                                           reference_date=last_csv_date(index_csv), over_cap=res.over_cap,
                                           tv_fetch_count=res.fetch_count, nan_close=NAN_CLOSE,
                                           stale_not_checked=res.stale_not_checked, stale_skipped=res.stale_skipped)
    except Exception as e:  # noqa: BLE001
        print(f"  ❌ ERROR [Price gaps] ตรวจไม่สำเร็จ: {type(e).__name__}: {e}")
        scan, res = price_gaps.GapScan(), price_gaps.RefillResult()
        payload = {"generated_at": datetime.now(price_gaps.BANGKOK_TZ).isoformat(timespec="seconds"),
                   "error": f"{type(e).__name__}: {e}", "items": []}
    res.yahoo_frames = {t: fresh[t] for t in list(res.replaced) + res.to_stale if t in fresh}
    for t, df in res.replaced.items():          # ทั้งไฟล์จาก TradingView (ไม่ต่อกับ Yahoo)
        fresh[t] = df
        while t in still_failed:
            still_failed.remove(t)
    for t in res.to_stale:                      # TradingView ล้ม → ใช้ไฟล์เดิมที่มาจาก TV ผ่าน stale fallback
        fresh.pop(t, None)
        if t not in still_failed:
            still_failed.append(t)
    price_gaps.write_json(PRICE_GAPS_FILE, payload)
    if NAN_CLOSE:
        print(f"   🕳️ [Price gaps] แถว Yahoo ที่มี Volume แต่ Close ว่าง (ถูก dropna) {len(NAN_CLOSE)} ตัว: "
              + ", ".join(f"{t}({n} แถว ล่าสุด {b})" for t, (n, a, b) in sorted(NAN_CLOSE.items())))
    if not scan.window:
        print("   ⚠️ [Price gaps] ไม่มีวันที่ของ SET_INDEX.csv — ไม่ได้ตรวจรู")
    elif scan.gaps or scan.market_wide or res.items:
        print(f"\n🕳️ [Price gaps] หุ้นที่ราคามีรู {len(scan.gaps)} ตัว (ตรวจ {scan.checked} ตัว · "
              f"{len(scan.window)} วันทำการล่าสุด) · ดึง TradingView {res.fetch_count} ตัว: "
              + ", ".join(f"{x['ticker']}({x['missing_days']}d {x['type']} → {x['source_used']})" for x in res.items)
              + (f" · วันข้อมูลหายทั้งตลาด: {', '.join(map(str, sorted(scan.market_wide)))}" if scan.market_wide else ""))
    if res.over_cap:
        print(f"\n{'=' * 80}\n🚨 [Price gaps] ต้องดึง TradingView {len(res.items)} ตัว > cap {PRICE_GAP_TV_FETCH_CAP} — "
              f"น่าจะเป็นปัญหาระบบ (Yahoo) ไม่ใช่รายตัว · ไม่ดึงทีละตัว · ดู {PRICE_GAPS_FILE.name}\n{'=' * 80}")
    for x in res.items:
        if x["refill"] == "failed":
            print(f"   ⚠️ [Price gaps] {x['ticker']}: เติมจาก TradingView ไม่สำเร็จ → {x['source_used']} · {x['note']}")
    if res.stale_skipped and not res.over_cap:
        print(f"   ⚠️ [Price gaps] Yahoo หยุดส่งแต่ไม่ได้ส่อง TradingView (เพดาน {PRICE_GAP_TV_FETCH_CAP} เต็ม): "
              + ", ".join(res.stale_skipped))
    return res


def download_set_index() -> None:
    """อัปเดตราคา SET_INDEX.csv (สำหรับ breadth) — TradingView หลัก, Yahoo ต่อท้ายแท่งล่าสุดเป็นตัวสำรอง
    ไม่เข้า daily_snapshot — เป็น index ไม่ใช่หุ้น downstream scanner ไม่ควรเห็น
    รายละเอียด/กติกาการเขียนดู tools/core/set_index_source.py
    คอลัมน์ Volume ใส่ทีหลังใน update_set_index_volume() หลังดาวน์โหลดหุ้นเสร็จ"""
    try:
        update_set_index_csv(HISTORY_DIR, SET_INDEX_YF_SYMBOL, SET_INDEX_FETCH_PERIOD)
    except Exception as e:  # ห้ามให้ดัชนีทำ pipeline ล้ม — ไฟล์เดิมยังอยู่ (เขียนแบบ atomic)
        print(f"  ❌ ERROR [SET_INDEX] อัปเดตไม่สำเร็จ: {type(e).__name__}: {e} — คงไฟล์เดิม")


def download_history_and_build_snapshot() -> None:
    if not SYMBOLS_FILE.exists():
        print(f"❌ ไม่พบไฟล์ '{SYMBOLS_FILE.name}' กรุณารัน Step 1 ก่อนครับ")
        return

    df_symbols = pd.read_csv(SYMBOLS_FILE)
    tickers = df_symbols["Ticker"].tolist()

    # ไม่มีไฟล์ = ขั้นราคาไม่จบรอบนี้ (ด่านก่อน push ไม่ปล่อย) — ห้ามให้ไฟล์ของรอบก่อนค้างมาหลอก
    PRICE_FRESHNESS_FILE.unlink(missing_ok=True)

    print("📈 กำลังอัปเดต SET Index (TradingView หลัก / Yahoo สำรอง) ก่อนดาวน์โหลดหุ้น...")
    download_set_index()

    print(
        f"📥 [Phase 1/2] กำลังดาวน์โหลดข้อมูลย้อนหลัง 2 ปี สำหรับหุ้น {len(tickers)} ตัว..."
    )

    daily_snapshot = []
    success_count = 0
    valid_tickers = []
    NAN_CLOSE.clear()
    chunk_failed_all: List[str] = []
    fresh: Dict[str, pd.DataFrame] = {}  # ticker -> ราคาที่โหลดสำเร็จรอบนี้ (ยังไม่เขียนไฟล์)
    today = datetime.now().date()

    for i in range(0, len(tickers), CHUNK_SIZE):
        chunk_tickers = tickers[i : i + CHUNK_SIZE]
        yf_tickers = [f"{t}.BK" for t in chunk_tickers]

        print(
            f"   ⏳ กำลังโหลดล็อตที่ {(i//CHUNK_SIZE)+1} ({len(chunk_tickers)} ตัว)..."
        )
        data = yf.download(
            yf_tickers,
            period="3y",
            interval="1d",
            group_by="ticker",
            auto_adjust=True,
            progress=False,
        )

        for ticker in chunk_tickers:
            try:
                yf_t = f"{ticker}.BK"
                if len(yf_tickers) > 1:
                    if yf_t not in data.columns.levels[0]:
                        chunk_failed_all.append(ticker)
                        continue
                    note_nan_close(ticker, data[yf_t])
                    df = data[yf_t].dropna(subset=["Close"])
                else:
                    flat = _flat_columns(data)
                    note_nan_close(ticker, flat)
                    df = flat.dropna(subset=["Close"])

                if len(df) >= SHORT_HISTORY_MIN_ROWS:
                    fresh[ticker] = df
                else:
                    chunk_failed_all.append(ticker)
            except Exception as e:
                print(f"⚠️ Error downloading {ticker}: {e}")
                chunk_failed_all.append(ticker)

        time.sleep(1)

    # 🔁 [Retry] short per-ticker retry for everything the bulk batch calls
    # missed, then fall back to each ticker's existing (possibly stale)
    # history file rather than dropping it from daily_prices.csv outright.
    fallback_tickers: List[str] = []
    dropped_tickers: List[str] = []
    still_failed: List[str] = []
    bulk_failed_count = len(chunk_failed_all)
    # ดึงเป็นล็อตไม่ได้เกินเกณฑ์ = Yahoo น่าจะล่ม/บล็อก ไม่ใช่ตัวใดตัวหนึ่งพลาด → ไม่ดึงซ้ำทีละตัว (ตัวละ 4 วินาที+
    # x หลายร้อยตัว = เป็นชั่วโมง และผลก็ไม่ต่างกัน) · ตัวที่เหลือไปทาง fallback ตามเดิม แล้วด่านก่อน push ตัดสิน
    outage_suspected = bulk_failed_count > PRICE_OUTAGE_BULK_FAILURES
    retry_skipped = False
    if chunk_failed_all and outage_suspected:
        retry_skipped = True
        still_failed.extend(chunk_failed_all)
        print(f"\n🚨 [Yahoo outage?] ดึงเป็นล็อตไม่ได้ {bulk_failed_count} ตัว (> {PRICE_OUTAGE_BULK_FAILURES}) — "
              f"ข้ามการดึงซ้ำทีละตัว · ใช้ไฟล์ราคาเก่าแทนตามเดิม · บันทึก yahoo_outage_suspected")
    elif chunk_failed_all:
        print(f"\n🔁 [Retry] {len(chunk_failed_all)} ticker(s) failed bulk download, retrying individually...")
        for ticker in chunk_failed_all:
            retry_df = retry_single_ticker_download(ticker)
            if retry_df is not None:
                fresh[ticker] = retry_df
            else:
                still_failed.append(ticker)

    # 🔀 [Rename] หุ้นเพิ่งเปลี่ยนชื่อที่ Yahoo ยังไม่ย้ายประวัติมาชื่อใหม่ → ต่อราคาชื่อเดิม (tools/core/ticker_renames.py)
    # ทำก่อนตรวจรู / ตัวกรอง IPO: ไฟล์ที่ต่อแล้วผ่านเกณฑ์เดียวกับไฟล์อื่น
    apply_rename_aliases(fresh, still_failed, tickers)

    # 🕳️ [Price gaps] หุ้นรายตัวที่ Yahoo มีรูกลางไฟล์ทั้งที่แท่งล่าสุดสด (tools/core/price_gaps.py) → price_gaps.json
    # ทำก่อนตัวกรอง IPO: ไฟล์ที่เปลี่ยนแหล่งต้องผ่านเกณฑ์ประวัติสั้นเหมือนไฟล์อื่น
    gap_refill = scan_price_gaps(fresh, still_failed, tickers, today)

    # 🆕 [IPO] ไฟล์ของหุ้นประวัติสั้นถูกเก็บ (stage "IPO" บนเว็บ) แต่ RS / scanner ต้องเห็น universe
    # เท่าเดิม = หุ้นที่ผ่านเกณฑ์เดิม (FULL_HISTORY_MIN_ROWS แถวดิบ) · รายชื่อนี้ iter_stock_files ใช้กรอง
    # ประวัติสั้นแต่ไม่อยู่ในรายชื่อที่ยังจดทะเบียน (Source = sector_map เช่นหุ้นเพิ่งถูกเพิกถอน ซึ่ง
    # Yahoo เหลือแถวไม่กี่สิบวัน) → ทางเดิม: ไม่เขียนไฟล์ ส่งต่อ fallback / ตัดออก
    sources, _ = load_symbol_sources()
    for t in [t for t, df in fresh.items()
              if len(df) < FULL_HISTORY_MIN_ROWS and (sources or {}).get(t) not in LISTED_SOURCES]:
        del fresh[t]
        still_failed.append(t)
    short_history = {t: len(df) for t, df in fresh.items() if len(df) < FULL_HISTORY_MIN_ROWS}
    write_short_history(short_history)

    # 🗓️ [Holiday] Yahoo ใส่แถววันหยุด (Volume 0, ราคาเดิม) มาทุกครั้งที่ดาวน์โหลด — ตัดออกก่อนเขียน
    # (นิยาม + เหตุผลที่ต้องเทียบ SET_INDEX ดู tools/core/trading_calendar.py)
    # กติกาวันหยุด / วันข้อมูลหายนับจากราคา Yahoo ชุดเดิม (ตัวที่เปลี่ยนเป็น TradingView ใช้ Yahoo เดิมของมันในการนับ
    # ถ้าผ่านเกณฑ์ IPO ข้างบนแบบเดียวกัน) → วันที่ตัด และไฟล์ของหุ้นตัวอื่น เหมือนก่อนมีการเติมทุกไบต์
    calendar_frames = {t: df for t, df in fresh.items() if t not in gap_refill.yahoo_frames}
    calendar_frames.update({t: df for t, df in gap_refill.yahoo_frames.items()
                            if len(df) >= FULL_HISTORY_MIN_ROWS or (sources or {}).get(t) in LISTED_SOURCES})
    holidays = holiday_dates(calendar_frames, index_dates(HISTORY_DIR / SET_INDEX_FILE))
    if holidays:
        print(f"\n🗓️ [Holiday] ตัดแถววันที่ตลาดไม่เปิด {len(holidays)} วัน: {', '.join(sorted(map(str, holidays)))}")

    # 🕳️ [Missing data] วันที่ตลาดเปิดแต่ Yahoo ไม่มีข้อมูลหุ้นจำนวนมาก — Yahoo ส่ง "แถวสำเนา" (Volume 0,
    # OHLC = ราคาปิดวันก่อน) มาแทน → ตัดแถวสำเนาของวันนั้นทิ้ง ไม่เติมค่าเอง (นิยามดู trading_calendar.py)
    fresh = {t: drop_dates(df, holidays) for t, df in fresh.items()}
    missing = missing_data_days({t: drop_dates(df, holidays) for t, df in calendar_frames.items()})
    missing_rows = 0
    if missing:
        before_rows = sum(len(df) for df in fresh.values())
        fresh = {t: drop_copy_rows(df, set(missing)) for t, df in fresh.items()}
        missing_rows = before_rows - sum(len(df) for df in fresh.values())
        print(f"\n🕳️ [Missing data] วันข้อมูลหาย {len(missing)} วัน (แถวสำเนา ≥ {MISSING_DATA_SHARE:.0%}) "
              f"— ตัดแถวสำเนา {missing_rows} แถว: "
              + ", ".join(f"{d}({c}/{n})" for d, (c, n) in sorted(missing.items())))
    write_missing_data_days(missing, missing_rows)

    for ticker, df in fresh.items():
        row = build_snapshot_row(ticker, df, today.strftime("%Y-%m-%d"), fallback=False)
        if row is not None:
            daily_snapshot.append(row)
            valid_tickers.append(ticker)
            success_count += 1
        else:
            still_failed.append(ticker)

    # 🕳️ [Price gaps] จดว่าไฟล์ไหนมาจาก TradingView (รอบหน้าถ้า TV ล้ม ใช้ไฟล์นี้แทนได้ ≤ 5 วันทำการ)
    written = set(valid_tickers)
    tv_written = written & set(gap_refill.replaced)
    try:
        price_gaps.write_sources(PRICE_SOURCES_FILE, price_gaps.next_sources(
            price_gaps.read_sources(PRICE_SOURCES_FILE), tv_written, written - tv_written))
    except Exception as e:  # noqa: BLE001
        print(f"  ❌ ERROR [Price gaps] เขียน {PRICE_SOURCES_FILE.name} ไม่สำเร็จ: {type(e).__name__}: {e}")
    price_sources = {t: s for t, s in gap_refill.sources.items() if s != price_gaps.SRC_TV or t in tv_written}

    # ไฟล์ที่รอบนี้ไม่ได้เขียนใหม่ (stale fallback / ticker ที่หลุด universe) ก็ต้องไม่มีแถววันหยุดค้าง
    cleaned_files, cleaned_rows = drop_holiday_rows_from_files(holidays, skip=set(fresh), missing_days=set(missing))
    if cleaned_files:
        print(f"   🗓️ [Holiday/Missing] ไฟล์ที่ไม่ได้โหลดใหม่: ตัด {cleaned_rows} แถวจาก {cleaned_files} ไฟล์")

    if still_failed:
        for ticker in still_failed:
            fb_row = load_stale_fallback(ticker, today)
            if fb_row is not None:
                daily_snapshot.append(fb_row)
                valid_tickers.append(ticker)
                fallback_tickers.append(ticker)
            else:
                dropped_tickers.append(ticker)

        print(f"   📦 [Fallback] {len(fallback_tickers)} ticker(s) used stale history file, {len(dropped_tickers)} dropped (no usable file)")
        if fallback_tickers:
            print(f"      Fallback tickers: {', '.join(fallback_tickers)}")

        fallback_pct = len(fallback_tickers) / len(tickers) if tickers else 0
        if fallback_pct > PRICE_FALLBACK_WARN_PCT:
            print(
                f"\n{'='*80}\n"
                f"🚨 WARNING: {len(fallback_tickers)}/{len(tickers)} tickers ({fallback_pct*100:.1f}%) "
                f"needed stale-file fallback this run - this looks like a systemic Yahoo issue, "
                f"not isolated per-ticker flakiness.\n"
                f"{'='*80}"
            )

    # 🧊 [Freshness] สรุปความสดของราคารอบนี้ให้ด่านก่อน push + health_check H14 (tools/core/price_freshness.py)
    index_last = last_csv_date(HISTORY_DIR / SET_INDEX_FILE)
    data_days = [df.index[-1].date() for df in fresh.values() if len(df) and hasattr(df.index[-1], "date")]
    payload = build_payload(
        reference_date=str(index_last) if index_last else None,
        stock_data_date=str(max(data_days)) if data_days else None,
        universe_size=len(tickers),
        fresh_count=success_count,
        fallback_tickers=fallback_tickers,
        dropped_tickers=dropped_tickers,
        bulk_failed_count=bulk_failed_count,
        outage_suspected=outage_suspected,
        retry_skipped=retry_skipped,
        price_sources=price_sources,
        gap_refill_failed=[x["ticker"] for x in gap_refill.items if x["refill"] == "failed"],
        gap_over_cap=gap_refill.over_cap,
    )
    write_payload(PRICE_FRESHNESS_FILE, payload)
    print(f"   🧊 [Freshness] สด {success_count}/{len(tickers)} · ราคาเก่าแทน {len(fallback_tickers)} · "
          f"ตัด {len(dropped_tickers)} · outage_suspected={outage_suspected} → {PRICE_FRESHNESS_FILE.name}")

    # 📊 Volume ของ SET_INDEX.csv = มูลค่าซื้อขายรวมของ universe — ต้องทำหลังไฟล์หุ้นเขียนครบแล้ว
    try:
        update_set_index_volume(HISTORY_DIR)
    except Exception as e:
        print(f"  ❌ ERROR [SET_INDEX] ใส่มูลค่าซื้อขายรวมไม่สำเร็จ: {type(e).__name__}: {e}")

    print(f"\n🔎 [Phase 2/2] กำลังดึงข้อมูลปัจจัยพื้นฐาน (PE, EPS, ROE)...")
    fundamental_data = {}

    # 🛡️ กางร่มครอบ ThreadPool ทั้งหมดด้วย redirect_stdout/stderr (เปิดครั้งเดียว ป้องกัน Thread ชนกัน)
    with open(os.devnull, "w") as fnull:
        with redirect_stdout(fnull), redirect_stderr(fnull):
            with ThreadPoolExecutor(max_workers=FUND_WORKERS) as executor:
                futures = {
                    executor.submit(fetch_fundamentals, t): t for t in valid_tickers
                }
                for future in as_completed(futures):
                    t, fund_data = future.result()
                    fundamental_data[t] = fund_data

    apply_growth_cache_fallback(fundamental_data)

    for row in daily_snapshot:
        t = row["Ticker"]
        row.update(fundamental_data.get(t, {}))

    print(f"\n🔎 [Phase 2.5/2] กำลังดึงข้อมูล SETTrade & TradingView Fundamentals เสริมความแม่นยำ...")

    # 1. TradingView Fallback Batch Fetch
    tv_dict = {}
    try:
        import requests
        tv_payload = {
            "filter": [{"left": "name", "operation": "in_range", "right": valid_tickers}],
            "options": {"lang": "en"},
            "markets": ["thailand"],
            "columns": ["name", "price_earnings_ttm", "earnings_per_share_basic_ttm", "return_on_equity", "market_cap_basic"]
                       + TV_GROWTH_COLUMNS  # index 5-9 → GROWTH_FIELDS
                       + TV_DIV_COLUMNS,  # index 10-11 → Div_Yield fallback / Payout_Ratio
            "range": [0, len(valid_tickers)]
        }
        res = requests.post("https://scanner.tradingview.com/thailand/scan", json=tv_payload, timeout=15)
        if res.status_code != 200:
            # ช่องปันผลที่ต่อท้ายทำให้คำขอถูกปฏิเสธ → ขอซ้ำ 1 ครั้งแบบคอลัมน์เดิม (เกิดเฉพาะตอนล้ม)
            # กัน PE fallback / EPS / ROE / growth หายเพราะช่องปันผล · ปันผลฝั่ง TV = null
            print(f"⚠️ [Dividend] TradingView HTTP {res.status_code} → ขอซ้ำแบบไม่มีช่องปันผล")
            tv_payload["columns"] = tv_payload["columns"][:-len(TV_DIV_COLUMNS)]
            res = requests.post("https://scanner.tradingview.com/thailand/scan", json=tv_payload, timeout=15)
        if res.status_code == 200:
            tv_data = res.json().get("data", [])
            tv_dict = {item["d"][0]: item["d"] for item in tv_data if len(item.get("d", [])) >= 5}
    except Exception as e:
        print(f"⚠️ Error fetching TradingView fallback data: {e}")

    # 2. SETTrade Primary Fetch via ThreadPoolExecutor (5 workers)
    settrade_dict = {}
    try:
        sess = get_authenticated_session()
        def _fetch_st(t):
            return t, fetch_settrade_fundamentals(sess, t)

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(_fetch_st, t) for t in valid_tickers]
            for future in as_completed(futures):
                t, sf = future.result()
                if sf is not None:
                    settrade_dict[t] = sf
    except Exception as e:
        print(f"⚠️ Error in SETTrade parallel fetch: {e}")

    # 3. Chain Priority Loop (SETTrade > TradingView > Yahoo/Keep original)
    div_errors = 0
    for row in daily_snapshot:
        t = row["Ticker"]
        sf = settrade_dict.get(t)
        tv = tv_dict.get(t)

        tv_pe = tv[1] if tv and len(tv) > 1 and tv[1] is not None else None
        row["PE_Ratio_tv"] = tv_pe

        # PE: SETTrade primary > TradingView fallback > Yahoo/original
        if sf and sf.get("pe") is not None:
            row["PE_Ratio"] = sf["pe"]
        elif tv_pe is not None:
            row["PE_Ratio"] = tv_pe
        # else: keep original row["PE_Ratio"] (merge-guard)

        # PBV: SETTrade primary
        if sf and sf.get("pbv") is not None:
            row["PBV"] = sf["pbv"]

        # EPS / ROE / Market_Cap: TradingView original fields
        if tv:
            if len(tv) > 2 and tv[2] is not None: row["EPS"] = tv[2]
            if len(tv) > 3 and tv[3] is not None: row["ROE"] = tv[3] / 100.0
            if len(tv) > 4 and tv[4] is not None: row["Market_Cap"] = tv[4]

        # Div_Yield / Payout_Ratio: Settrade (divYield) > TradingView > None · ผิดรูป → null (ไม่โยน)
        if not apply_dividend_fields(row, sf, tv):
            div_errors += 1
    if div_errors:
        print(f"⚠️ [Dividend] ข้อมูลปันผลผิดรูป {div_errors} ตัว → Div_Yield / Payout_Ratio / Div_Yield_Source = null")

    apply_growth_freshness(daily_snapshot, tv_dict, today)

    if daily_snapshot:
        df_daily = pd.DataFrame(daily_snapshot)
        for col in ["Close", "Change_Pct", "PE_Ratio", "PE_Ratio_tv", "PBV", "EPS", "Div_Yield", "Payout_Ratio"]:
            if col in df_daily.columns:
                df_daily[col] = pd.to_numeric(df_daily[col], errors="coerce").round(2)
        if "ROE" in df_daily.columns:
            df_daily["ROE"] = pd.to_numeric(df_daily["ROE"], errors="coerce").round(4)
        # 💡 แปลงค่า Growth ที่ดึงจาก yfinance (เป็นอัตราส่วน 0.xx) ให้เป็น %
        if "Revenue_Growth_YoY" in df_daily.columns:
            df_daily["Revenue_Growth_YoY"] = (
                pd.to_numeric(df_daily["Revenue_Growth_YoY"], errors="coerce") * 100
            )
        if "Profit_Growth_YoY" in df_daily.columns:
            df_daily["Profit_Growth_YoY"] = (
                pd.to_numeric(df_daily["Profit_Growth_YoY"], errors="coerce") * 100
            )
        # 💡 ส่วน QoQY ที่เราคำนวณเองเป็น % แล้ว แค่แปลงเป็นตัวเลขก็พอ
        if "NetProfit_Growth_QoQY" in df_daily.columns:
            df_daily["NetProfit_Growth_QoQY"] = pd.to_numeric(
                df_daily["NetProfit_Growth_QoQY"], errors="coerce"
            ).round(2)

        # 🛡️ SOFT GUARD: SETTrade ล่มทั้ง batch → เตือน + ข้าม PE update (คงค่าเดิมจาก merge-guard) แต่ยังเขียนราคา
        if len(settrade_dict) == 0 and len(valid_tickers) > 0:
            print(
                f"\n⚠️ [Phase 2.5] WARNING: SETTrade returned 0 responses across all {len(valid_tickers)} tickers. "
                f"Keeping existing PE/PBV (TradingView fallback / previous values). Price data will still be written normally."
            )

        # 🎯 เซฟไฟล์ Master Snapshot ลงโฟลเดอร์ตาม config
        df_daily.to_csv(DAILY_FILE, index=False, encoding="utf-8-sig")

    print("\n" + "=" * 80)
    print(
        f"🎉 อัปเดตเสร็จสมบูรณ์ (สด {success_count}/{len(tickers)} ตัว, "
        f"fallback {len(fallback_tickers)} ตัว, ตัดออก {len(dropped_tickers)} ตัว)"
    )
    print("=" * 80)


if __name__ == "__main__":
    download_history_and_build_snapshot()
