"""สแกน TradingView ตามสูตรใน scan_tv_sets.json → tv_scans.json + tv_scans_history.json (หน้า /scanner ของ stockdesk)

สูตรคัดลอกจาก stock-collector scanners.json (payload ตรงกันทุกข้อ รวม base filter และ sort · fixtures/tv_sets_expected_payloads.json)
เพิ่ม / แก้สูตร = แก้ scan_tv_sets.json อย่างเดียว · สูตร Mid-term ไม่สแกนที่นี่ (ใช้ lekkung_daytrade.json ของรอบเดียวกัน)

tv_scans.json         ผลวันนี้ + ราคาปิด / EMA50 126 วันทำการ ของหุ้นที่ติดอย่างน้อย 1 สูตร
                      + หุ้นใน lekkung_daytrade.json + หุ้นที่หน้า /scanner รับ (SCANNER_FILES)
                      + conditions: เงื่อนไขของสูตร + ค่าจริงของหุ้นที่ติด (ค่าที่ TradingView คืนมาอยู่แล้ว ไม่ยิงเพิ่ม)
                      + scan_values: ค่าที่ lekkung / ppbp / breakout.json ไม่มี คิดจากไฟล์ราคาด้วยสูตรเดียวกับสแกนเจ้าของ
                      สองส่วนนี้ใช้แสดงผลอย่างเดียว · ล้มแล้วผลสูตรเดิมอยู่ครบ
tv_scans_history.json รายชื่อย้อนหลังต่อสูตร: อ่านของเดิมจาก <stockdesk-dir>/data/scans แล้วแทนเฉพาะวันนี้
                      ไฟล์เดิมหาย / เสีย → ไม่เขียน (กู้จาก git) · สร้างครั้งแรกด้วย --init-history

TradingView ไม่ error เมื่อชื่อฟิลด์ผิด (คืน 0 ตัว / null เงียบ ๆ) จึงขอค่าฟิลด์ที่ใช้กรองกลับมาตรวจซ้ำทุกแถว
และเมื่อได้ 0 ตัวจะยิงตรวจอีก 1 ครั้งว่าฟิลด์ทุกตัวมีค่าจริง · ไม่ผ่าน = สูตรนั้น ok=false (ไม่ใช่ "0 ตัว")
สูตรหนึ่งล้มไม่ลากสูตรอื่น · exit 0 เสมอ · ไม่ใช้ yfinance (Yahoo โดนบล็อกใน CI)
ระหว่าง 09:30–17:00 ของวันทำการ ราคาใน TradingView ยังไม่ปิด → ไม่เขียนไฟล์ (stockdesk เก็บไฟล์เดิม)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
from config import BASE_WINDOW, FLAT_SLOPE_RANGE, HISTORY_DIR, RESULTS_DIR  # noqa: E402
from scan_rs7 import read_set_index, read_stock  # noqa: E402
from utils import load_full_df, load_price_volume  # noqa: E402
from tools.core.set_holidays import is_trading_day, previous_trading_day  # noqa: E402

CONFIG_FILE = _HERE / "scan_tv_sets.json"
OUT_DIR = RESULTS_DIR / "output"
SCANS_NAME = "tv_scans.json"
HIST_NAME = "tv_scans_history.json"
LEKKUNG_NAME = "lekkung_daytrade.json"
# ไฟล์สแกนของรอบเดียวกันที่ทำให้หุ้นขึ้นหน้า /scanner (+ CAN SLIM) → ให้มีกราฟ 6 เดือนด้วย
SCANNER_FILES = ("sepa.json", "oliver_kell.json", "breakout.json", "lekkung.json", "ppbp.json", "oneil.json", "rs7.json")
PPBP_NAME = "ppbp.json"       # PPBP อย่างเดียวไม่ขึ้น /scanner (ต้องผ่านกลยุทธ์อื่นด้วย)
SCANNER_MIN_PRICE = 2         # = QS_MIN_PRICE ใน stockdesk lib/quantScanner.ts (ใช้เลือกว่าจะแนบราคาให้หุ้นไหนเท่านั้น)
BKK = timezone(timedelta(hours=7))

SCAN_URL = "https://scanner.tradingview.com/{market}/scan"
HEADERS = {"Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/"}
TIMEOUT = 15
RETRY_WAITS = (5, 15, 45)     # retry 3 ครั้ง
TIME_BUDGET_SEC = 120         # เกินนี้ไม่รอ retry แล้ว — TradingView ล่มทั้งหมด = จบใน ~200 วินาที
LIMIT = 500
CHART_DAYS = 126
EMA_SPAN = 50
AVGVAL5_MIN = 5_000_000
AVGVAL5_DAYS = 5

INFO_COLUMNS = ["name", "description", "close", "change", "Value.Traded", "market_cap_basic",
                "price_earnings_ttm", "price_52_week_high"]
COMMON_STOCK = {"operator": "and", "operands": [
    {"expression": {"left": "type", "operation": "equal", "right": "stock"}},
    {"expression": {"left": "typespecs", "operation": "has", "right": ["common"]}},
]}


class ScanError(Exception):
    """สูตรนี้ใช้ผลไม่ได้"""


# ─────────────────────────────────────────────────────────── payload
def load_config(path: Path = CONFIG_FILE) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _field(x) -> str | None:
    """ชื่อฟิลด์ฝั่งขวาของเงื่อนไข ("EMA200", "close") · ค่าคงที่ = None"""
    return x if isinstance(x, str) else None


def filter_fields(s: dict) -> list[str]:
    out: list[str] = []
    for f in s["filter"]:
        for name in (f["left"], _field(f["right"])):
            if name and name not in out:
                out.append(name)
    return out


def _columns(s: dict) -> list[str]:
    return INFO_COLUMNS + [c for c in filter_fields(s) if c not in INFO_COLUMNS]


def _base(s: dict) -> dict:
    """ส่วนที่ไม่ใช่เงื่อนไขของสูตร (ตลาด / ชนิดหุ้น)"""
    if s.get("types", "common") != "common":
        raise ScanError(f"types '{s['types']}' ไม่รองรับ (มีแต่ common)")
    base = []
    if s.get("primary_only", True):
        base.append({"left": "is_primary", "operation": "equal", "right": True})
    if s.get("active_only", True):
        base.append({"left": "active_symbol", "operation": "equal", "right": True})
    operands: list[dict] = [{"operation": COMMON_STOCK}]
    if s.get("exclude_preipo"):
        operands.append({"expression": {"left": "typespecs", "operation": "has_none_of", "right": ["pre-ipo"]}})
    return {"filter": base, "filter2": {"operator": "and", "operands": operands}, "markets": [s["market"]],
            "options": {"lang": "en"}, "symbols": {}}


def build_payload(s: dict, limit: int = LIMIT) -> dict:
    p = _base(s)
    return {**p, "columns": _columns(s), "filter": p["filter"] + s["filter"], "range": [0, limit],
            "sort": {"sortBy": s["sort"]["sortBy"], "sortOrder": s["sort"].get("sortOrder", "desc")}}


# ─────────────────────────────────────────────────────────── TradingView
class Client:
    def __init__(self, sleep=time.sleep, clock=time.monotonic):
        self.sleep, self.clock = sleep, clock
        self.start = clock()
        self.requests = 0

    def post(self, market: str, payload: dict) -> dict:
        last = "?"
        for i in range(len(RETRY_WAITS) + 1):
            if i:
                wait = RETRY_WAITS[i - 1]
                if self.clock() - self.start + wait > TIME_BUDGET_SEC:
                    raise ScanError(f"หมดเวลา ({last})")
                self.sleep(wait)
            self.requests += 1
            try:
                r = requests.post(SCAN_URL.format(market=market), json=payload, headers=HEADERS, timeout=TIMEOUT)
                if r.status_code != 200:
                    last = f"HTTP {r.status_code}: {r.text[:150]}"
                    continue
                body = r.json()
                if body.get("error"):
                    last = f"TradingView error: {str(body['error'])[:150]}"
                elif not isinstance(body.get("data"), list) or not isinstance(body.get("totalCount"), int):
                    last = f"รูปคำตอบผิด: {str(body)[:150]}"
                else:
                    return body
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {e}"
        raise ScanError(f"ลอง {len(RETRY_WAITS) + 1} ครั้งไม่สำเร็จ ({last})")


def _rows(body: dict, columns: list[str]) -> list[dict]:
    rows = []
    for item in body["data"]:
        d = item.get("d") if isinstance(item, dict) else None
        if not isinstance(d, list) or len(d) != len(columns):
            raise ScanError(f"แถวคอลัมน์ไม่ครบ: {str(item)[:150]}")
        rows.append(dict(zip(columns, d)))
    return rows


_COMPARE = {"greater": lambda a, b: a > b, "egreater": lambda a, b: a >= b,
            "less": lambda a, b: a < b, "eless": lambda a, b: a <= b}


def passes(row: dict, f: dict) -> bool:
    left, op, right = row.get(f["left"]), f["operation"], f["right"]
    if isinstance(right, str):
        right = row.get(right)
    if left is None or right is None:
        return False
    if op == "in_range":
        if isinstance(right[0], str):
            return left in right
        return right[0] <= left <= right[1]
    if op not in _COMPARE:
        raise ScanError(f"operation '{op}' ยังตรวจซ้ำไม่ได้ — เพิ่มใน _COMPARE")
    return _COMPARE[op](left, right)


def check_rows(s: dict, rows: list[dict]) -> None:
    """ค่าที่ TradingView คืนมาต้องผ่านเกณฑ์จริงทุกแถว"""
    dead = [c for c in filter_fields(s) if all(r.get(c) is None for r in rows)]
    if dead:
        raise ScanError(f"ฟิลด์ {dead} เป็น null ทุกแถว — ชื่อฟิลด์เปลี่ยน?")
    for r in rows:
        for f in s["filter"]:
            if not passes(r, f):
                raise ScanError(f"{r['name']} ไม่ผ่านเกณฑ์ {f['left']} {f['operation']} {f['right']} "
                                f"(ค่า {r.get(f['left'])}) — TradingView เมินตัวกรอง?")


def run_scan(client: Client, s: dict) -> tuple[list[dict], int]:
    columns = _columns(s)
    body = client.post(s["market"], build_payload(s))
    rows = _rows(body, columns)
    if body["totalCount"] > len(rows):
        raise ScanError(f"ได้ {len(rows)} จาก {body['totalCount']} ตัว — ผลไม่ครบ")
    if rows:
        check_rows(s, rows)
    else:
        # 0 ตัว: จริง หรือชื่อฟิลด์ผิด? ดูทั้งตลาดว่าฟิลด์ที่ใช้กรองมีค่าอยู่จริง
        probe = _rows(client.post(s["market"], {**_base(s), "columns": columns, "range": [0, LIMIT],
                                                "sort": {"sortBy": "market_cap_basic", "sortOrder": "desc"}}), columns)
        dead = [c for c in filter_fields(s) if all(r.get(c) is None for r in probe)]
        if dead:
            raise ScanError(f"ได้ 0 ตัว และฟิลด์ {dead} เป็น null ทั้งตลาด — ชื่อฟิลด์เปลี่ยน?")
    return rows, body["totalCount"]


def fetch_info(client: Client, tickers: list[str]) -> list[dict]:
    """ข้อมูลหุ้นที่ไม่ได้มาจาก 5 สูตร (ไฟล์สแกนไม่มีชื่อบริษัท / มูลค่าซื้อขาย / จุดสูงสุด 52 สัปดาห์) · 1 คำขอ"""
    body = client.post("thailand", {
        "columns": INFO_COLUMNS, "markets": ["thailand"], "options": {"lang": "en"}, "symbols": {}, "range": [0, LIMIT],
        "filter": [{"left": "is_primary", "operation": "equal", "right": True},
                   {"left": "name", "operation": "in_range", "right": tickers}],
        "sort": {"sortBy": "name", "sortOrder": "asc"}})
    return _rows(body, INFO_COLUMNS)


# ─────────────────────────────────────────────────────────── ราคา
def closed_trade_date(now: datetime) -> date | None:
    """วันทำการล่าสุดที่ปิดแล้ว ซึ่งตรงกับราคาใน TradingView ตอนนี้ · ระหว่างตลาดเปิด = None"""
    now = now.astimezone(BKK)
    d = now.date()
    if is_trading_day(d):
        if now.hour >= 17:
            return d
        if (now.hour, now.minute) >= (9, 30):
            return None
    return previous_trading_day(d)


_SAFE = re.compile(r"^[A-Z0-9&.\-]+$")


def load_prices(history_dir: Path, ticker: str) -> pd.DataFrame | None:
    fp = history_dir / f"{ticker}.csv"
    if not _SAFE.match(ticker) or not fp.exists():
        return None
    try:
        df, _ = read_stock(fp)
    except Exception:  # noqa: BLE001 — ไฟล์เสีย = ไม่มีข้อมูล
        return None
    if df is None or df.empty:
        return None
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def avgval5(prices: pd.DataFrame | None, sessions: pd.DatetimeIndex, trade_date: date) -> float | None:
    """เฉลี่ย Close × Volume ของ 5 วันทำการที่ปิดก่อน trade_date · ขาดวันไหน = None"""
    days = sessions[sessions < pd.Timestamp(trade_date)][-AVGVAL5_DAYS:]
    if prices is None or len(days) < AVGVAL5_DAYS:
        return None
    d = prices.reindex(days)
    v = (d["Close"] * d["Volume"]).to_numpy(dtype=float)
    return float(v.mean()) if all(math.isfinite(x) for x in v) else None


def _sig(x, digits: int = 4) -> float | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    if x == 0:
        return 0.0
    v = round(x, digits - 1 - math.floor(math.log10(abs(x))))
    return int(v) if v == int(v) else v


def _num(x, nd: int, scale: float = 1.0) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return round(x * scale, nd)


def chart(prices: pd.DataFrame | None, dates: pd.DatetimeIndex) -> tuple[list, list]:
    if prices is None:
        return [None] * len(dates), [None] * len(dates)
    ema = prices["Close"].ewm(span=EMA_SPAN, adjust=False, min_periods=EMA_SPAN).mean()
    return ([_sig(v) for v in prices["Close"].reindex(dates)], [_sig(v) for v in ema.reindex(dates)])


# ─────────────────────────────────────────────────────────── เงื่อนไข + ค่าจริง (หน้า /scan-desk "ติดเพราะอะไร")
def _exact(x):
    """6 หลักสำคัญ · ข้อความ (เรตติ้ง) คงเดิม · ใช้ไม่ได้ = None"""
    return x if isinstance(x, str) else None if isinstance(x, bool) else _sig(x, 6)


def scan_conditions(s: dict, rows: list[dict]) -> tuple[dict, list[str]]:
    """{rules: [[ฟิลด์, เครื่องหมาย, เกณฑ์]], values: {ticker: [ค่า ตามลำดับ rules]}} · เกณฑ์เป็นฟิลด์ = [ซ้าย, ขวา]
    ค่าที่ปัดแล้วต้องยังผ่านเกณฑ์ ไม่ผ่าน = null + เหตุผล"""
    rules = list(s["filter"])
    if s.get("post_filter") == "avgval5":
        rules.append({"left": "avgval5", "operation": "greater", "right": AVGVAL5_MIN})
    values, bad = {}, []
    for r in rows:
        out = []
        for f in rules:
            left, right = _exact(r.get(f["left"])), _field(f["right"])
            short = {f["left"]: left, **({right: _exact(r.get(right))} if right else {})}
            ok = passes(short, f)
            if not ok and not (f["left"] == "avgval5" and left is None):   # avgval5 = null คือไม่มีไฟล์ราคา (หุ้นยังติดสูตร)
                bad.append(f"{r['name']} {f['left']}")
            out.append(None if not ok else [left, short[right]] if right else left)
        values[r["name"]] = out
    return {"rules": [[f["left"], f["operation"], f["right"]] for f in rules], "values": values}, bad


def _last_day(df: pd.DataFrame) -> date:
    return pd.to_datetime(df.iloc[-1, 0]).date()


def lekkung_values(fp: Path, trade_date: date) -> dict:
    """scan_lekkung_growth.scan_lekkung_growth ด่านราคา (สูตรอยู่ในลูป import ไม่ได้)"""
    df = load_full_df(fp)
    if _last_day(df) != trade_date:
        raise ScanError(f"แท่งล่าสุด {_last_day(df)}")
    df.columns = df.columns.str.strip()
    close = df["Close"]
    value = df["Value"] if "Value" in df.columns else close * df["Volume"]
    ema = {n: float(close.ewm(span=n, adjust=False).mean().iloc[-1]) for n in (10, 50, 200)}
    v = {"close": _exact(close.iloc[-1]), "avgval5": _exact(value.rolling(window=5).mean().iloc[-1]),
         **{f"ema{n}": _exact(x) for n, x in ema.items()}}
    if not (v["avgval5"] > 5_000_000 and v["close"] > v["ema10"] and v["ema50"] > v["ema200"]):
        raise ScanError(f"ไม่ผ่านเกณฑ์ {v}")
    return v


def ppbp_values(fp: Path, trade_date: date) -> dict:
    """scan_ppbp ข้อ 1: วันขึ้น (ค่าวอลุ่มมีใน ppbp.json แล้ว)"""
    df = load_full_df(fp)
    if _last_day(df) != trade_date:
        raise ScanError(f"แท่งล่าสุด {_last_day(df)}")
    v = {"open": _exact(df["Open"].iloc[-1]), "close": _exact(df["Close"].iloc[-1])}
    if not v["close"] > v["open"]:
        raise ScanError(f"ไม่ผ่านเกณฑ์ {v}")
    return v


def breakout_values(fp: Path, trade_date: date) -> dict:
    """scan_accumulation_breakout ข้อ 2: ความชัน SMA150 เทียบ 20 แท่ง (iloc[-20]) · เกณฑ์ FLAT_SLOPE_RANGE จาก config"""
    last = _last_day(load_full_df(fp))
    price, _ = load_price_volume(fp, min_length=BASE_WINDOW)
    if last != trade_date or price is None:
        raise ScanError(f"แท่งล่าสุด {last} หรือราคาไม่ครบ {BASE_WINDOW} แท่ง")
    sma = price.rolling(window=150).mean()
    now, past = float(sma.iloc[-1]), float(sma.iloc[-20])
    v = {"close": _exact(price.iloc[-1]), "sma150": _exact(now), "slope_pct": _exact((now - past) / past * 100)}
    if not (-FLAT_SLOPE_RANGE <= v["slope_pct"] <= FLAT_SLOPE_RANGE and v["close"] > v["sma150"]):
        raise ScanError(f"ไม่ผ่านเกณฑ์ {v}")
    return v


OWNER_VALUES = {"lekkung": lekkung_values, "ppbp": ppbp_values, "breakout": breakout_values}


def owner_values(out_dir: Path, history_dir: Path, trade_date: date) -> tuple[dict, list[tuple[str, str]]]:
    """{สแกน: {ticker: {ค่า}}} ของหุ้นในไฟล์สแกนรอบเดียวกัน · หุ้น / สแกนไหนใช้ไม่ได้ = ไม่ใส่ + เหตุผล"""
    out, problems = {}, []
    for scan, calc in OWNER_VALUES.items():
        out[scan], bad = {}, []
        try:
            tickers = sorted(_scan_tickers(out_dir / f"{scan}.json", trade_date))
        except Exception as e:  # noqa: BLE001
            problems.append((scan, f"{type(e).__name__}: {e}"))
            continue
        for t in tickers:
            try:
                if not _SAFE.match(t):
                    raise ScanError("ชื่อหุ้นผิดรูป")
                out[scan][t] = calc(history_dir / f"{t}.csv", trade_date)
            except Exception as e:  # noqa: BLE001
                bad.append(f"{t} ({type(e).__name__}: {e})")
        if bad:
            problems.append((scan, f"ไม่ใส่ค่า {len(bad)} ตัว: {', '.join(bad)}"))
    return out, problems


# ─────────────────────────────────────────────────────────── ประกอบไฟล์
def read_lekkung(path: Path, trade_date: date) -> tuple[list[str], str | None]:
    """ticker ใน lekkung_daytrade.json ของรอบเดียวกัน · ใช้ไม่ได้ → ([], เหตุผล)"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        tickers = [str(r["Ticker"]) for r in d["data"]]
        made = datetime.fromisoformat(d["generated_at"])
    except Exception as e:  # noqa: BLE001
        return [], f"อ่าน {path.name} ไม่ได้ ({type(e).__name__}: {e})"
    if closed_trade_date(made) != trade_date:
        return [], f"{path.name} เป็นของรอบอื่น ({d['generated_at']})"
    return tickers, None


def _scan_tickers(path: Path, trade_date: date) -> set[str]:
    """ticker ในไฟล์สแกน: [{Ticker}] · {data: [{Ticker}]} · rs7 {stocks: [{ticker}]} · ใช้ไม่ได้ → Exception"""
    d = json.loads(path.read_text(encoding="utf-8"))
    rows = d
    if isinstance(d, dict):
        if d.get("generated_at") and closed_trade_date(datetime.fromisoformat(d["generated_at"])) != trade_date:
            raise ValueError(f"เป็นของรอบอื่น ({d['generated_at']})")
        rows = d["stocks"] if "stocks" in d else d["data"]
    return {str(r["Ticker"] if "Ticker" in r else r["ticker"]) for r in rows}


def read_scanner_tickers(out_dir: Path, trade_date: date) -> tuple[list[str], list[tuple[str, str]]]:
    """หุ้นที่หน้า /scanner รับ จากไฟล์สแกนรอบเดียวกัน · ไฟล์ไหนใช้ไม่ได้ → ข้ามไฟล์นั้น + เหตุผล"""
    found: dict[str, set[str]] = {}
    problems = []
    for name in SCANNER_FILES:
        try:
            found[name] = _scan_tickers(out_dir / name, trade_date)
        except Exception as e:  # noqa: BLE001
            problems.append((name, f"ข้ามไฟล์นี้ ({type(e).__name__}: {e})"))
    others = set().union(*(v for k, v in found.items() if k != PPBP_NAME))
    # ppbp.json ใช้เองเฉพาะตอนไฟล์อื่นขาด (แยกไม่ได้ว่าหุ้น PPBP ผ่านกลยุทธ์อื่นไหม)
    tickers = others | (found.get(PPBP_NAME, set()) if problems else set())
    try:
        d = json.loads((out_dir / "combined.json").read_text(encoding="utf-8"))
        rows = d["data"] if isinstance(d, dict) else d
        skip = {r["ticker"] for r in rows
                if r.get("Is_Fund") is True or not isinstance(r.get("price"), (int, float)) or r["price"] < SCANNER_MIN_PRICE}
    except Exception as e:  # noqa: BLE001
        problems.append(("combined.json", f"ไม่ได้ตัดกองทุน / หุ้นต่ำกว่า {SCANNER_MIN_PRICE} บาท ({type(e).__name__}: {e})"))
        skip = set()
    return sorted(tickers - skip), problems


def build(config: list[dict], client: Client, history_dir: Path, lekkung_file: Path, out_dir: Path, trade_date: date,
          now: datetime) -> dict:
    errors: list[dict] = []
    fail = lambda scan, e: errors.append({"scan": scan, "error": str(e)[:300]})  # noqa: E731
    try:
        idx = read_set_index(history_dir / "SET_INDEX.csv")["Close"].dropna()
        idx = idx[idx.index <= pd.Timestamp(trade_date)]
        if idx.empty or idx.index[-1].date() != trade_date:
            fail("SET_INDEX", f"แท่งล่าสุด {idx.index[-1].date() if len(idx) else '-'} ไม่ใช่ {trade_date}")
    except Exception as e:  # noqa: BLE001
        idx = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
        fail("SET_INDEX", f"อ่านไม่ได้ ({type(e).__name__}: {e})")

    prices: dict[str, pd.DataFrame | None] = {}

    def price_of(t: str) -> pd.DataFrame | None:
        if t not in prices:
            prices[t] = load_prices(history_dir, t)
        return prices[t]

    info: dict[str, dict] = {}
    value_errors: list[dict] = []   # แยกจาก errors: ผลสูตรถูกต้อง แค่ไม่มีค่าจริงให้แสดง

    def no_value(scan: str, why) -> None:
        value_errors.append({"scan": scan, "error": str(why)})
        print(f"::warning::[TV scans] ค่าจริงของ {scan}: {why}")

    scans: dict[str, dict] = {}
    conditions: dict[str, dict] = {}
    for s in config:
        entry = {"label": s["label"], "desc": s["desc"], "ok": False, "total": None, "tickers": []}
        scans[s["id"]] = entry
        try:
            rows, total = run_scan(client, s)
            if s.get("post_filter") == "avgval5":
                kept = []
                for r in rows:
                    r["avgval5"] = avgval5(price_of(r["name"]), idx.index, trade_date)
                    if r["avgval5"] is None or r["avgval5"] > AVGVAL5_MIN:
                        kept.append(r)
                rows = kept
                entry["avgval5"] = {r["name"]: _num(r["avgval5"], 0) for r in rows}
            elif s.get("post_filter"):
                raise ScanError(f"post_filter '{s['post_filter']}' ไม่รู้จัก")
            entry.update(ok=True, total=total, tickers=[r["name"] for r in rows])
            info.update({r["name"]: r for r in rows})
        except Exception as e:  # noqa: BLE001 — สูตรนี้ล้มสูตรเดียว
            fail(s["id"], e if isinstance(e, ScanError) else f"{type(e).__name__}: {e}")
            continue
        try:
            conditions[s["id"]], bad = scan_conditions(s, rows)
            if bad:
                no_value(s["id"], f"ไม่ใส่ค่าที่ไม่ผ่านเกณฑ์: {', '.join(bad)}")
        except Exception as e:  # noqa: BLE001 — ผลสูตรอยู่ครบ
            no_value(s["id"], f"{type(e).__name__}: {e}")

    lekkung, why = read_lekkung(lekkung_file, trade_date)
    if why:
        fail("lekkung_daytrade", why)
    listed, problems = read_scanner_tickers(out_dir, trade_date)
    for name, why in problems:
        fail(name, why)
    try:
        scan_values, problems = owner_values(out_dir, history_dir, trade_date)
        for name, why in problems:
            no_value(name, why)
    except Exception as e:  # noqa: BLE001 — ผลสูตรอยู่ครบ
        scan_values = {}
        no_value("ทุกสแกน", f"{type(e).__name__}: {e}")
    extra = [t for t in dict.fromkeys(lekkung + listed) if t not in info]
    if extra:
        info.update({t: {} for t in extra})
        try:
            info.update({r["name"]: r for r in fetch_info(client, extra) if r["name"] in info})
        except Exception as e:  # noqa: BLE001
            fail("stock_info", f"ดึงข้อมูลหุ้นเพิ่มไม่ได้ (ยังมีกราฟราคา): {e}")

    dates = idx.index[-CHART_DAYS:]
    stocks = {}
    for t in sorted(info):
        r = info[t]
        closes, ema = chart(price_of(t), dates)
        stocks[t] = {"name": r.get("description"), "close": _num(r.get("close"), 4), "chg": _num(r.get("change"), 2),
                     "value_mb": _num(r.get("Value.Traded"), 2, 1e-6), "mcap_mb": _num(r.get("market_cap_basic"), 0, 1e-6),
                     "pe": _num(r.get("price_earnings_ttm"), 2), "high52": _num(r.get("price_52_week_high"), 4),
                     "closes": closes, "ema50": ema}
    return {"generated_at": now.astimezone(BKK).isoformat(timespec="seconds"), "trade_date": trade_date.isoformat(),
            "scans": scans, "conditions": conditions, "scan_values": scan_values, "value_errors": value_errors, "errors": errors, "dates": [d.strftime("%Y-%m-%d") for d in dates],
            "set_close": [_num(float(v), 2) for v in idx.iloc[-CHART_DAYS:]], "stocks": stocks}


def _valid_history(d) -> bool:
    return isinstance(d, dict) and isinstance(d.get("scans"), dict) and all(
        isinstance(days, dict) and all(isinstance(e, dict) and isinstance(e.get("tickers"), list) for e in days.values())
        for days in d["scans"].values())


def merge_history(previous: Path, out: dict, init: bool = False) -> dict:
    """ประวัติเดิม + ผลวันนี้ (แทนของวันเดียวกัน) · สูตรที่ล้มไม่แตะ · ไฟล์เดิมหาย (ไม่ได้สั่ง init) / เสีย → ValueError"""
    scans: dict = {}
    if not previous.exists() and not init:
        raise ValueError(f"{previous.name} เดิมหาย — ไม่เขียนประวัติ · กู้จาก git ของ stockdesk (data/scans/{previous.name}) "
                         "· สร้างใหม่ครั้งแรกใช้ --init-history")
    if previous.exists():
        try:
            d = json.loads(previous.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"{previous.name} เดิมอ่านไม่ได้ ({type(e).__name__}) — ไม่เขียนทับ") from e
        if not _valid_history(d):
            raise ValueError(f"{previous.name} เดิมรูปแบบผิด — ไม่เขียนทับ")
        scans = d["scans"]
    for sid, s in out["scans"].items():
        if s["ok"]:
            days = {**scans.get(sid, {}), out["trade_date"]: {"src": "tv", "tickers": s["tickers"]}}
            scans[sid] = dict(sorted(days.items()))
    return {"generated_at": out["generated_at"], "scans": scans}


# ─────────────────────────────────────────────────────────── เขียนไฟล์
def _j(x) -> str:
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _lines(d: dict) -> str:
    return "{" + ("\n" + ",\n".join(f"{_j(k)}:{_j(v)}" for k, v in d.items()) + "\n" if d else "") + "}"


def dump_scans(out: dict) -> str:
    """หุ้นละบรรทัด — git เก็บส่วนต่างรายวันได้เล็ก"""
    return _j({k: v for k, v in out.items() if k != "stocks"})[:-1] + ',"stocks":' + _lines(out["stocks"]) + "}\n"


def dump_history(h: dict) -> str:
    """วันละบรรทัด"""
    scans = ",\n".join(f"{_j(sid)}:{_lines(days)}" for sid, days in h["scans"].items())
    return f'{{"generated_at":{_j(h["generated_at"])},"scans":{{\n{scans}\n}}}}\n'


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def run(a: argparse.Namespace, now: datetime, client: Client) -> None:
    trade_date = closed_trade_date(now)
    if trade_date is None:
        print("::warning::[TV scans] ตลาดยังไม่ปิด (09:30–17:00) — ไม่เขียนไฟล์")
        return
    out = build(load_config(a.config), client, a.history_dir, a.lekkung or a.out_dir / LEKKUNG_NAME,
                a.out_dir, trade_date, now)
    try:
        history = merge_history(a.stockdesk_dir / "data" / "scans" / HIST_NAME, out, a.init_history)
        write_atomic(a.out_dir / HIST_NAME, dump_history(history))
    except Exception as e:  # noqa: BLE001
        out["errors"].append({"scan": "history", "error": str(e)[:300]})
    write_atomic(a.out_dir / SCANS_NAME, dump_scans(out))
    for e in out["errors"]:
        print(f"::warning::[TV scans] {e['scan']}: {e['error']}")
    size = (a.out_dir / SCANS_NAME).stat().st_size / 1024
    counts = " · ".join(f"{s['label']} {len(s['tickers']) if s['ok'] else 'ล้ม'}" for s in out["scans"].values())
    print(f"✅ [TV scans] {out['trade_date']} · {counts} · {len(out['stocks'])} หุ้น · {size:.0f} KB · ยิง {client.requests} ครั้ง")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="สแกน TradingView ตาม scan_tv_sets.json")
    ap.add_argument("--stockdesk-dir", type=Path, required=True, help="อ่านประวัติเดิมจาก <dir>/data/scans")
    ap.add_argument("--history-dir", type=Path, default=HISTORY_DIR)
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    ap.add_argument("--lekkung", type=Path, default=None, help="default <out-dir>/lekkung_daytrade.json")
    ap.add_argument("--config", type=Path, default=CONFIG_FILE)
    ap.add_argument("--init-history", action="store_true", help="สร้าง tv_scans_history.json ครั้งแรก (ไม่มีไฟล์เดิม)")
    a = ap.parse_args(argv)
    print("🔎 [TV scans] กำลังสแกน TradingView ...")
    try:
        run(a, datetime.now(BKK), Client())
    except Exception as e:  # noqa: BLE001 — job ต้องไม่แดง
        print(f"::warning::[TV scans] ล้มทั้งไฟล์ ({type(e).__name__}: {e}) — stockdesk เก็บไฟล์เดิม")
    return 0


if __name__ == "__main__":
    sys.exit(main())
