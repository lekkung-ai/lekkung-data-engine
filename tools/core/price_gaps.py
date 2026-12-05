"""
price_gaps.py — หา "รูกลางไฟล์" ของราคาหุ้นรายตัวจาก Yahoo (2_download_history.py เรียกทุกรอบ)

ที่มา: BANPU.BK บน Yahoo มีแท่งรายวันถึง 2026-08-11 แล้วหายไป ทั้งที่ซื้อขายปกติ (TradingView ครบ 85 วัน) —
2_download_history ทำ dropna(Close) แล้วเขียนไฟล์ต่อเงียบ ๆ · ไม่มีตัวกันเดิมตัวไหนจับหุ้นตัวเดียวที่มีรู:
  - missing_data_days (H11) จับเฉพาะวันที่ "แถวสำเนา" ≥ 10% ของทั้งตลาด
  - ตัวกรองไฟล์ค้าง ดูแค่แท่งล่าสุด
  - Bar_Count ใน market_stage = จำนวนวันใน stage ไม่ใช่จำนวนแท่ง

กติกา (ค่าตั้งใน config.PRICE_GAP_*):
  - วันทำการ = วันที่ของ SET_INDEX.csv (TradingView ไม่มีแท่งวันหยุด) · ดูย้อนหลัง PRICE_GAP_WINDOW_DAYS วัน
  - นับเฉพาะหุ้นที่แท่งล่าสุด "สด" (ช้ากว่า SET_INDEX ไม่เกิน PRICE_GAP_FRESH_LAG_DAYS วันทำการ) — ตัวที่ค้างกว่านั้น
    อยู่ใน stale_tickers (ไม่เช็ค · ตัวกรองไฟล์ค้างของ scanner จัดการตามเดิม)
  - IPO / เพิ่งเข้าตลาด: นับเฉพาะวันตั้งแต่แถวแรกที่มีข้อมูล
  - วันที่ไม่มีแถว ≥ PRICE_GAP_MARKET_WIDE_SHARE ของหุ้นที่สด = ข้อมูลหายทั้งตลาด (เช่น 2026-05-26 190 ตัว) → ไม่นับ
    เป็นรูของหุ้นรายตัว (เติมทีละตัวไม่ได้อยู่แล้ว) แต่รายงานใน market_wide_missing_days
  - ขาด ≥ PRICE_GAP_MIN_MISSING_DAYS วัน = มีรู

เติมจาก TradingView (refill_from_tradingview · ค่าตั้ง config.PRICE_GAP_TV_*):
  - ดึง = รายชื่อบังคับ ∪ หุ้นที่มีรู · เกิน PRICE_GAP_TV_FETCH_CAP → ไม่ดึงเลย (ปัญหาระบบ) + เตือน
  - TradingView มีแท่ง Volume > 0 ในวันที่ Yahoo ขาด = yahoo_missing → ใช้ TradingView ทั้งไฟล์ (3 ปี หรือเท่าที่มี)
    · ไม่มี / Volume 0 = no_trading (ไม่ได้ซื้อขาย / พักการซื้อขาย) → คง Yahoo ติดป้ายอย่างเดียว
  - ห้ามต่อ TradingView เข้ากับ Yahoo ในไฟล์เดียว (ราคาปรับคนละแบบ / หุ้นที่ปรับโครงสร้างทุนต่อกันไม่ได้)
  - TradingView ล้ม → ไฟล์เดิมที่มาจาก TradingView (PRICE_SOURCES_FILE) ถ้าไม่เก่ากว่า PRICE_FALLBACK_MAX_STALE_BUSINESS_DAYS
    ไม่งั้น Yahoo ที่มีรู · ทั้งสองแบบเตือนใน price_gaps.json + H16

Yahoo หยุดส่ง (stale_candidates · เพิ่ม 2026-12): หุ้นที่แท่งล่าสุดไม่สดแต่ยังจดทะเบียน และแถวซื้อขายล่าสุดบน Yahoo
(รวมแถว Close ว่าง) ไม่เก่ากว่าเกณฑ์ด่าน stale เดิม (60 วันทำการ) → ส่อง TradingView หลังรายชื่อบังคับ + รูกลางข้อมูล
  - TradingView มีแท่ง Volume > 0 หลังแท่งสุดท้ายของ Yahoo = yahoo_stopped → TradingView ทั้งไฟล์ (เหมือนตัวบังคับ ·
    ผ่านเกณฑ์ 200 แท่ง / IPO เดิม) · ไม่มีแท่งใหม่ / ไม่รู้จักสัญลักษณ์ = suspended_or_delisted → ลงชื่ออย่างเดียว
  - แยก type จาก yahoo_missing เพราะคนละอาการ (ส่วนท้ายหายทั้งก้อน vs รูกลางไฟล์) และคนละหลักฐาน (แท่งหลังวันสุดท้าย
    vs แท่งในวันที่ขาด) — อ่านรายงานแล้วรู้ทันทีว่า Yahoo ทิ้งหุ้นตัวนั้นไปเลย

แถว Close ว่าง (nan_close_stats): แถวดิบที่ Volume > 0 แต่ Close = NaN (ก่อน dropna · dropna ไม่เปลี่ยน) — บันทึกใน
price_gaps.json และใช้เป็นหลักฐานเสริม: นับอายุ "Yahoo หยุดส่ง" จากแถวนี้ และส่องตัวที่มีแถวนี้ก่อน

ไฟล์ผลลัพธ์ RESULTS_DIR/price_gaps.json (เขียนทุกรอบ ว่างก็เขียน · health_check H16 อ่าน) — โครงสร้างดู build_payload
"""
import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd

BANGKOK_TZ = timezone(timedelta(hours=7))
MAX_DATES_LISTED = 30  # วันที่ขาดที่เขียนลงไฟล์ต่อหุ้น (เกินนี้เขียนแค่ 30 วันล่าสุด · missing_days ยังเป็นจำนวนจริง)

# ชนิดของรู (items[].type)
YAHOO_MISSING = "yahoo_missing"  # TradingView มีแท่ง Volume > 0 ในวันที่ Yahoo ขาด → ใช้ TradingView ทั้งไฟล์
NO_TRADING = "no_trading"        # TradingView ก็ไม่มีแท่ง / Volume 0 → ไม่ได้ซื้อขาย / พักการซื้อขาย · คง Yahoo
UNCHECKED = "unchecked"          # ยังไม่ได้เช็ค TradingView (ดึงไม่ได้ / เกิน cap)
FORCED = "forced"                # อยู่ในรายชื่อบังคับ (config) แต่ detector ไม่เจอรู
# หุ้นที่แท่งล่าสุดไม่สด (detected_as = "stale_tail")
YAHOO_STOPPED = "yahoo_stopped"  # TradingView มีแท่ง Volume > 0 หลังแท่งสุดท้ายของ Yahoo → ใช้ TradingView ทั้งไฟล์
SUSPENDED = "suspended_or_delisted"  # TradingView ไม่มีแท่งใหม่ / ไม่รู้จักสัญลักษณ์ → ลงชื่ออย่างเดียว (ด่าน stale เดิมตัดตามปกติ)

# items[].detected_as — ตัวนั้นเข้ามาเพราะอะไร
HOLE = "hole"                    # รูกลางข้อมูล (แท่งล่าสุดสด)
STALE_TAIL = "stale_tail"        # Yahoo หยุดส่ง (แท่งล่าสุดไม่สด)
FORCED_ONLY = "forced_only"      # อยู่ในรายชื่อบังคับอย่างเดียว

try:
    from tools.core.stock_tv_source import TVSymbolError
except ImportError:  # รันจาก tools/core โดยตรง
    from stock_tv_source import TVSymbolError


@dataclass
class GapScan:
    window: List[date] = field(default_factory=list)          # วันทำการที่ตรวจ (เก่า → ใหม่)
    gaps: Dict[str, List[date]] = field(default_factory=dict)  # ticker -> วันที่ขาด
    stale: Dict[str, date] = field(default_factory=dict)       # ticker -> แท่งล่าสุด (ไม่สด · ไม่เช็ค)
    market_wide: Dict[date, Tuple[int, int]] = field(default_factory=dict)  # วัน -> (หุ้นที่ไม่มีแถว, หุ้นที่สด)
    checked: int = 0


def _dates(df: pd.DataFrame) -> set:
    return {ts.date() for ts in pd.DatetimeIndex(df.index)}


def detect_gaps(frames: Mapping[str, pd.DataFrame], index_days: Iterable[date], *, window: int,
                min_missing: int, fresh_lag: int, wide_share: float) -> GapScan:
    """frames: ticker -> OHLCV (index = วันที่) · index_days: วันที่ของ SET_INDEX.csv
    ไม่มี SET_INDEX → ไม่ตรวจอะไร (คืน GapScan ว่าง — ผู้เรียกบันทึกว่าไม่ได้ตรวจ)"""
    idx = sorted(set(index_days))
    if not idx:
        return GapScan()
    win = idx[-window:]
    fresh_from = idx[-1 - fresh_lag] if len(idx) > fresh_lag else idx[0]
    scan = GapScan(window=win)
    have: Dict[str, Tuple[set, date, date]] = {}
    for t, df in frames.items():
        if df is None or df.empty:
            continue
        ds = _dates(df)
        last = max(ds)
        if last < fresh_from:
            scan.stale[t] = last
            continue
        have[t] = (ds, min(ds), last)
    scan.checked = len(have)
    for d in win:
        listed = [ds for ds, first, _ in have.values() if first <= d]
        absent = sum(1 for ds in listed if d not in ds)
        if listed and absent and absent >= wide_share * len(listed):
            scan.market_wide[d] = (absent, len(listed))
    for t, (ds, first, last) in have.items():
        # รู = วันที่ขาด "ระหว่าง" แถวแรกกับแถวล่าสุดของหุ้นเอง · วันท้ายหลังแท่งล่าสุด (ยังอยู่ใน fresh_lag) = Yahoo
        # ยังไม่ส่งแท่งวันนั้น ไม่ใช่รู (ข้อมูลจริง 2026-12-04: M-PAT / MNIT2 ขาดแค่วันล่าสุด)
        miss = [d for d in win if first <= d <= last and d not in ds and d not in scan.market_wide]
        if len(miss) >= min_missing:
            scan.gaps[t] = miss
    return scan


NanClose = Tuple[int, date, date]  # (จำนวนแถว, วันแรก, วันล่าสุด)


def nan_close_stats(df: Optional[pd.DataFrame]) -> Optional[NanClose]:
    """แถวที่ Volume > 0 แต่ Close ว่าง ในราคาดิบของ Yahoo (ก่อน dropna) — Yahoo รู้ว่ามีการซื้อขายแต่ไม่ส่งราคา
    (ต้นเหตุ BANPU: แถวแบบนี้ถูก dropna ลบเงียบ) · ไม่มี → None · คอลัมน์ 2 ชั้นของ yfinance ก็อ่านได้"""
    if df is None or df.empty or "Close" not in df.columns.get_level_values(0):
        return None

    def col(name: str) -> pd.Series:
        c = df[name]
        return c.iloc[:, 0] if isinstance(c, pd.DataFrame) else c
    vol = pd.to_numeric(col("Volume"), errors="coerce").fillna(0) if "Volume" in df.columns.get_level_values(0) \
        else pd.Series(0, index=df.index)
    mask = (col("Close").isna() & (vol > 0)).to_numpy()
    if not mask.any():
        return None
    days = pd.DatetimeIndex(df.index)[mask]
    return int(mask.sum()), days[0].date(), days[-1].date()


def build_payload(scan: GapScan, items: List[Dict[str, Any]], *, settings: Dict[str, Any],
                  reference_date: Optional[date], over_cap: bool = False, tv_fetch_count: int = 0,
                  nan_close: Optional[Mapping[str, NanClose]] = None,
                  stale_not_checked: Optional[Mapping[str, str]] = None,
                  stale_skipped: Optional[List[str]] = None,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """items: [{ticker, type, forced, missing_days, missing_dates, tv_traded_days, source_used, refill, note}]"""
    now = now or datetime.now(BANGKOK_TZ)
    items = sorted(items, key=lambda x: x["ticker"])
    nan_close = nan_close or {}
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "reference_date": str(reference_date) if reference_date else None,
        "window_start": str(scan.window[0]) if scan.window else None,
        **settings,
        "checked_count": scan.checked,
        "stale_count": len(scan.stale),
        "stale_tickers": {t: str(d) for t, d in sorted(scan.stale.items())},
        "market_wide_missing_days": [{"date": str(d), "absent": a, "rows": n}
                                     for d, (a, n) in sorted(scan.market_wide.items())],
        "gap_count": len(scan.gaps),
        "yahoo_missing_count": sum(1 for x in items if x["type"] == YAHOO_MISSING),
        "refill_failed_count": sum(1 for x in items if x.get("refill") == "failed"),
        "over_cap": bool(over_cap),
        "tv_fetch_count": int(tv_fetch_count),
        "items": items,
        # เพิ่ม: แถวดิบของ Yahoo ที่ Volume > 0 แต่ Close ว่าง (ก่อน dropna · dropna ยังทำเหมือนเดิม)
        "nan_close_count": len(nan_close),
        "nan_close_rows": {t: {"rows": n, "first": str(a), "last": str(b)}
                           for t, (n, a, b) in sorted(nan_close.items())},
        # เพิ่ม: หุ้นที่ Yahoo หยุดส่ง (แท่งล่าสุดไม่สด) — ส่อง TradingView / ไม่ส่องเพราะอะไร
        "stale_checked_count": sum(1 for x in items if x.get("detected_as") == STALE_TAIL),
        "yahoo_stopped_count": sum(1 for x in items if x["type"] == YAHOO_STOPPED),
        "suspended_count": sum(1 for x in items if x["type"] == SUSPENDED),
        "stale_not_checked": dict(sorted((stale_not_checked or {}).items())),
        "stale_skipped_over_cap": sorted(stale_skipped or []),
    }


def gap_item(ticker: str, missing: List[date], *, type_: str, forced: bool = False, tv_traded_days: Optional[int] = None,
             source_used: str = "yahoo", refill: str = "not_needed", note: str = "",
             detected_as: str = HOLE) -> Dict[str, Any]:
    return {
        "ticker": ticker,
        "type": type_,
        "detected_as": detected_as,
        "forced": forced,
        "missing_days": len(missing),
        "missing_dates": [str(d) for d in missing[-MAX_DATES_LISTED:]],
        "tv_traded_days": tv_traded_days,
        "source_used": source_used,
        "refill": refill,
        "note": note,
    }


# ---- เติมจาก TradingView ---------------------------------------------------------------------------------
# แหล่งของไฟล์ราคา (items[].source_used · price_freshness.price_sources · PRICE_SOURCES_FILE)
SRC_YAHOO = "yahoo"
SRC_TV = "tradingview"                      # ทั้งไฟล์จาก TradingView รอบนี้
SRC_TV_STALE = "tradingview_stale_file"     # TradingView ล้มรอบนี้ → ใช้ไฟล์เดิม (ที่มาจาก TV) แทน
SRC_YAHOO_GAPPY = "yahoo_gappy"             # TradingView ล้ม/ไม่ได้ดึง และไม่มีไฟล์ TV ที่ใช้แทนได้ → Yahoo ที่มีรู + เตือน
SRC_NONE = "none"                           # Yahoo ก็ไม่มี (ไปทางเดิม: stale fallback / ตัดออก)


@dataclass
class RefillResult:
    replaced: Dict[str, pd.DataFrame] = field(default_factory=dict)  # ticker -> ราคาจาก TV (ใช้แทนทั้งไฟล์)
    to_stale: List[str] = field(default_factory=list)   # ใช้ไฟล์เดิมที่มาจาก TV แทน (ส่งเข้า stale fallback)
    sources: Dict[str, str] = field(default_factory=dict)  # ticker -> แหล่ง (เฉพาะที่ไม่ใช่ Yahoo ปกติ)
    items: List[Dict[str, Any]] = field(default_factory=list)
    # ราคา Yahoo เดิมของตัวที่เปลี่ยนแหล่ง — ให้กติกาวันหยุด / วันข้อมูลหาย (trading_calendar) นับจาก Yahoo ชุดเดิม
    # ไฟล์ของหุ้นตัวอื่นจึงออกมาเหมือนก่อนมีการเติมทุกไบต์
    yahoo_frames: Dict[str, pd.DataFrame] = field(default_factory=dict)
    over_cap: bool = False
    fetch_count: int = 0
    stale_skipped: List[str] = field(default_factory=list)  # Yahoo หยุดส่งแต่ไม่ได้ส่อง (เพดานเต็ม)
    stale_not_checked: Dict[str, str] = field(default_factory=dict)  # ไม่ส่องเพราะ (ไม่จดทะเบียน / เก่าเกิน)


def stale_candidates(scan: GapScan, index_days: Iterable[date], *, sources: Optional[Mapping[str, str]],
                     listed: Iterable[str], max_age: int, nan_close: Optional[Mapping[str, NanClose]] = None,
                     ) -> Tuple[List[str], Dict[str, str]]:
    """หุ้นที่แท่งล่าสุดไม่สด (scan.stale) ตัวไหนควรส่อง TradingView ว่า "Yahoo หยุดส่ง" ไหม

      - ต้องยังจดทะเบียน (Source ใน listed) — Source อื่น / ไม่อยู่ในรายชื่อ → ไม่ส่อง
      - ไม่เก่าเกินเกณฑ์ที่ด่าน stale เดิมตัด (max_age วันทำการ · นับแบบ find_stale_files: np.busday_count)
        "วันล่าสุด" = แถวล่าสุดที่ Yahoo บอกว่ามีการซื้อขาย = max(แท่งสุดท้ายที่มีราคา, แถว Volume > 0 ที่ Close ว่าง)
        (BANPU: แท่งที่มีราคา 08-11 = 83 วันทำการ แต่ Yahoo ยังส่ง Volume วันที่ 12-04 มา → 0 วัน → ส่อง)
      - เรียง: มีแถว Close ว่างก่อน (หลักฐานว่า Yahoo ทิ้งวันที่ซื้อขายจริง) → แถวว่างมากก่อน → ใหม่กว่าก่อน
    คืน (รายชื่อเรียงตามลำดับส่อง, {ticker: เหตุผลที่ไม่ส่อง})"""
    idx = sorted(set(index_days))
    if not idx or not scan.stale:
        return [], {}
    ref, listed, nan_close = idx[-1], set(listed), nan_close or {}
    cands: List[Tuple[int, int, str]] = []
    skipped: Dict[str, str] = {}
    for t, last in scan.stale.items():
        src = (sources or {}).get(t)
        if src not in listed:
            skipped[t] = f"source={src or 'not in active_symbols'} (ไม่อยู่ในรายชื่อที่ยังจดทะเบียน)"
            continue
        nc = nan_close.get(t)
        last_sign = max(last, nc[2]) if nc else last
        age = int(np.busday_count(last_sign, ref))
        if age > max_age:
            skipped[t] = f"แถวซื้อขายล่าสุดบน Yahoo {last_sign} เก่า {age} วันทำการ > {max_age} (ด่าน stale เดิมตัดอยู่แล้ว)"
            continue
        cands.append((-(nc[0] if nc else 0), age, t))
    return [t for _, _, t in sorted(cands)], skipped


def _bdays_after(d: date, today: date) -> int:
    return int(np.busday_count(d + timedelta(days=1), today + timedelta(days=1))) if d < today else 0


def _last_file_date(path: Path) -> Optional[date]:
    try:
        idx = pd.read_csv(path, index_col=0, usecols=[0]).index
        return pd.to_datetime(idx[-1]).date() if len(idx) else None
    except Exception:  # noqa: BLE001
        return None


def _missing_for(ticker: str, frames: Mapping[str, pd.DataFrame], scan: GapScan) -> List[date]:
    """วันในหน้าต่างที่ Yahoo ไม่มีแถว — ตัวที่ detector เจอใช้ค่าจาก scan · ตัวบังคับที่ detector ไม่นับ
    (แท่งล่าสุดไม่สด / Yahoo ไม่มีเลย) นับตั้งแต่แถวแรกของ Yahoo (ไม่มี Yahoo = ทั้งหน้าต่าง)"""
    if ticker in scan.gaps:
        return scan.gaps[ticker]
    df = frames.get(ticker)
    if df is None or df.empty:
        return list(scan.window)
    ds = _dates(df)
    first = min(ds)
    return [d for d in scan.window if d >= first and d not in ds and d not in scan.market_wide]


def refill_from_tradingview(frames: Mapping[str, pd.DataFrame], scan: GapScan, universe: Iterable[str], *,
                            forced: Iterable[str], cap: int, fetcher: Callable[[str], pd.DataFrame],
                            prev_sources: Mapping[str, str], history_dir: Path, today: date,
                            max_stale_bdays: int, keep_years: int = 3, stale: Iterable[str] = ()) -> RefillResult:
    """ตัดสินว่าหุ้นไหนใช้ราคาจาก TradingView — ไม่แก้ frames เอง (ผู้เรียกเอา replaced / to_stale ไปใช้)

      ต้องดึง (เรียงตามความสำคัญ) = รายชื่อบังคับ (ที่อยู่ใน universe) ∪ หุ้นที่ detector เจอรู → แล้วหุ้นที่ Yahoo
      หยุดส่ง (stale: เรียงแล้วจาก stale_candidates)
      - บังคับ + รู เกิน cap → ไม่ดึงเลย (ปัญหาระบบ · เหมือนเดิม) · ไม่เกิน → ดึงครบ แล้วส่องหุ้นหยุดส่งตามลำดับจนเต็ม
        cap ที่เหลือ ตัวที่ไม่ได้ส่อง → stale_skipped (เตือน)
      - ตัวบังคับใช้ TV เสมอ · รู: ใช้ TV เมื่อ TV มีแท่ง Volume > 0 ในวันที่ Yahoo ขาด (yahoo_missing) ไม่งั้นคง Yahoo
        (no_trading) · หยุดส่ง: ใช้ TV เมื่อ TV มีแท่ง Volume > 0 หลังแท่งสุดท้ายของ Yahoo (yahoo_stopped) ไม่งั้น /
        TV ไม่รู้จักสัญลักษณ์ → suspended_or_delisted (ลงชื่ออย่างเดียว)
      - ดึงไม่ได้ → ไฟล์เดิมที่มาจาก TV ถ้าไม่เก่ากว่า max_stale_bdays วันทำการ ไม่งั้น Yahoo ที่มีรู + เตือน (ห้ามเงียบ)"""
    res = RefillResult()
    uni = set(universe)
    forced_in = [t for t in dict.fromkeys(forced) if t in uni]
    high = sorted(set(scan.gaps) | set(forced_in))
    low = [t for t in dict.fromkeys(stale) if t not in set(high)]
    res.over_cap = len(high) > cap
    cutoff = pd.Timestamp(today) - pd.DateOffset(years=keep_years)

    def detected(t: str) -> str:
        if t in scan.gaps:
            return HOLE
        return STALE_TAIL if t in scan.stale and (t in low or t in forced_in) else FORCED_ONLY

    def fail(t: str, missing: List[date], type_: str, status: str, note: str) -> None:
        path = history_dir / f"{t}.csv"
        last = _last_file_date(path) if str(prev_sources.get(t, "")).startswith(SRC_TV) else None
        if last is not None and _bdays_after(last, today) <= max_stale_bdays:
            res.to_stale.append(t)
            src, note = SRC_TV_STALE, f"{note} · ใช้ไฟล์ TradingView เดิม (ถึง {last})"
        elif t in frames:
            src, note = SRC_YAHOO_GAPPY, f"{note} · ใช้ Yahoo ที่มีรู"
        else:
            src = SRC_NONE
        res.sources[t] = src
        res.items.append(gap_item(t, missing, type_=type_, forced=t in forced_in, source_used=src,
                                  refill=status, note=note, detected_as=detected(t)))

    for t in high + low:
        missing = _missing_for(t, frames, scan)
        is_stale = detected(t) == STALE_TAIL
        if res.over_cap:
            fail(t, missing, UNCHECKED, "skipped_over_cap" if t not in forced_in else "failed",
                 f"บังคับ + รูกลางข้อมูล {len(high)} ตัว > cap {cap} — ไม่ดึง TradingView รอบนี้")
            if t in low:
                res.stale_skipped.append(t)
            continue
        if t in low and res.fetch_count >= cap:
            res.stale_skipped.append(t)
            fail(t, missing, UNCHECKED, "skipped_over_cap",
                 f"เพดาน TradingView {cap} ตัวเต็มแล้ว (ให้รายชื่อบังคับ + รูกลางข้อมูลก่อน) — ไม่ได้ส่องรอบนี้")
            continue
        res.fetch_count += 1
        try:
            tv = fetcher(t)
            if tv is None or tv.empty:
                raise RuntimeError("no bars")
            yahoo = frames.get(t)
            if yahoo is not None and not yahoo.empty and tv.index[-1] < pd.DatetimeIndex(yahoo.index)[-1]:
                raise RuntimeError(f"TradingView last bar {tv.index[-1].date()} older than Yahoo")
        except TVSymbolError as e:
            if t in low:  # หยุดส่ง + TV ไม่รู้จัก = เพิกถอน / เปลี่ยนชื่อ → ลงชื่ออย่างเดียว
                res.items.append(gap_item(t, missing, type_=SUSPENDED, tv_traded_days=0, source_used=SRC_YAHOO,
                                          refill="not_needed", note="TradingView ไม่รู้จักสัญลักษณ์ (เพิกถอน / เปลี่ยนชื่อ?)",
                                          detected_as=STALE_TAIL))
            else:
                fail(t, missing, UNCHECKED, "failed", f"TradingView: {type(e).__name__}: {e}"[:200])
            continue
        except Exception as e:  # noqa: BLE001 - ทุกแบบ = TradingView ใช้ไม่ได้รอบนี้
            fail(t, missing, UNCHECKED, "failed", f"TradingView: {type(e).__name__}: {e}"[:200])
            continue
        vol = {ts.date(): v for ts, v in tv["Volume"].items()}
        traded = sum(1 for d in missing if vol.get(d, 0) > 0)
        if is_stale:
            yahoo = frames.get(t)
            y_last = pd.DatetimeIndex(yahoo.index)[-1] if yahoo is not None and not yahoo.empty else None
            after = int(((tv.index > y_last) & (tv["Volume"] > 0)).sum()) if y_last is not None else len(tv)
            type_ = YAHOO_STOPPED if after else SUSPENDED
            traded = after
        else:
            type_ = YAHOO_MISSING if traded else (NO_TRADING if t in scan.gaps else FORCED)
        if t in forced_in or type_ in (YAHOO_MISSING, YAHOO_STOPPED):
            res.replaced[t] = tv[tv.index >= cutoff]
            res.sources[t] = SRC_TV
            res.items.append(gap_item(t, missing, type_=type_, forced=t in forced_in, tv_traded_days=traded,
                                      source_used=SRC_TV, refill="ok", detected_as=detected(t),
                                      note=f"TradingView ทั้งไฟล์ {len(res.replaced[t])} แท่ง "
                                           f"({res.replaced[t].index[0].date()} → {res.replaced[t].index[-1].date()})"))
        elif type_ == SUSPENDED:
            res.items.append(gap_item(t, missing, type_=type_, tv_traded_days=0, source_used=SRC_YAHOO,
                                      refill="not_needed", detected_as=STALE_TAIL,
                                      note=f"TradingView ก็ไม่มีแท่งใหม่หลัง {pd.DatetimeIndex(frames[t].index)[-1].date()} "
                                           f"(พักการซื้อขาย / ไม่มีการซื้อขาย)"))
        else:
            res.items.append(gap_item(t, missing, type_=type_, tv_traded_days=0, source_used=SRC_YAHOO,
                                      refill="not_needed", note="TradingView ก็ไม่มีการซื้อขายวันนั้น",
                                      detected_as=detected(t)))
    return res


def next_sources(prev: Mapping[str, str], tv_written: Iterable[str], yahoo_written: Iterable[str]) -> Dict[str, str]:
    """แหล่งของไฟล์ราคาหลังรอบนี้ (PRICE_SOURCES_FILE): ไฟล์ที่เขียนใหม่จาก Yahoo ตัดออก · ไฟล์ที่เขียนจาก TV
    = tradingview · ตัวอื่น (ไฟล์ไม่ถูกแตะ เช่นใช้ไฟล์ TV เดิมแทน) คงตามรอบก่อน"""
    yw = set(yahoo_written)
    out = {t: s for t, s in prev.items() if t not in yw}
    out.update({t: SRC_TV for t in tv_written})
    return dict(sorted(out.items()))


def read_sources(path: Path) -> Dict[str, str]:
    d = read_json(path) or {}
    src = d.get("sources")
    return {str(k): str(v) for k, v in src.items()} if isinstance(src, dict) else {}


def write_sources(path: Path, sources: Mapping[str, str], now: Optional[datetime] = None) -> None:
    write_json(path, {"generated_at": (now or datetime.now(BANGKOK_TZ)).isoformat(timespec="seconds"),
                      "sources": dict(sources)})


def write_json(path: Path, payload: Dict[str, Any]) -> None:
    """atomic (tmp + os.replace) · allow_nan=False — H5 ห้าม NaN"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
