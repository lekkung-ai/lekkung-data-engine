"""
stock_tv_source.py — แท่งรายวันของหุ้นรายตัวจาก TradingView (SET:<TICKER>) สำหรับ price_gaps.py

ใช้ WebSocket protocol เดียวกับ set_index_source.py (SET_INDEX.csv) — ต่างกันที่
  - ได้ Volume ด้วย (หน่วย = หุ้น เหมือน Yahoo)
  - เลือก adjustment ได้ ("splits" / "dividends") — ค่าที่ใช้จริงอยู่ใน config.PRICE_GAP_TV_ADJUSTMENT
  - ไม่บังคับจำนวนแถวขั้นต่ำ 200 (หุ้นที่เพิ่งกลับมาซื้อขาย / IPO มีน้อยกว่า) — ผู้เรียกตัดสินเอง
  - ตัดแท่งของ "วันนี้" ที่ยังไม่ปิด (ก่อน 17:00 เวลาไทย) เหมือน SET_INDEX
ล้มเหลว / timeout → raise (ผู้เรียกจัดการ fallback + เตือน · ห้ามเงียบ)

คอลัมน์ผลลัพธ์ = Open, High, Low, Close, Volume (index = Date แบบ normalize) — รูปแบบเดียวกับที่
2_download_history ได้จาก yf.download ต่อหุ้นหนึ่งตัว จึงส่งต่อ build_snapshot_row ได้เลย
"""
import asyncio
import json
import random
import re
import string
import time
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

try:
    from tools.core.set_index_source import (BKK_TZ, TV_OPEN_TIMEOUT_SEC, TV_TIMEOUT_SEC, TV_WS_URL, _tv_msg,
                                             drop_unclosed_today)
except ImportError:  # รันจาก tools/core โดยตรง
    from set_index_source import (BKK_TZ, TV_OPEN_TIMEOUT_SEC, TV_TIMEOUT_SEC, TV_WS_URL, _tv_msg,
                                  drop_unclosed_today)

TV_STOCK_ATTEMPTS = 2
OHLCV = ["Open", "High", "Low", "Close", "Volume"]


class TVSymbolError(RuntimeError):
    """TradingView ไม่รู้จักสัญลักษณ์ (symbol_error "invalid symbol") — เพิกถอน / เปลี่ยนชื่อ · ไม่ลองซ้ำ
    (ต่างจากเน็ตล่ม / timeout ซึ่งเป็น RuntimeError / TimeoutError ทั่วไป)"""


def tv_symbol(ticker: str) -> str:
    """BANPU -> SET:BANPU · F&D -> SET:F&D (TradingView ใช้ชื่อเดียวกับ SET รวม &)"""
    return f"SET:{ticker}"


async def _fetch_bars_async(symbol: str, n_bars: int, adjustment: str) -> list:
    import websockets  # transitive dependency ของ yfinance (ไม่เพิ่มใน requirements)

    session = "cs_" + "".join(random.choice(string.ascii_lowercase) for _ in range(12))
    spec = json.dumps({"symbol": symbol, "adjustment": adjustment}, separators=(",", ":"))
    async with websockets.connect(TV_WS_URL, origin="https://www.tradingview.com",
                                  open_timeout=TV_OPEN_TIMEOUT_SEC) as ws:
        await ws.send(_tv_msg("set_auth_token", ["unauthorized_user_token"]))
        await ws.send(_tv_msg("chart_create_session", [session, ""]))
        await ws.send(_tv_msg("resolve_symbol", [session, "sds_sym_1", "=" + spec]))
        await ws.send(_tv_msg("create_series", [session, "sds_1", "s1", "sds_sym_1", "1D", n_bars, ""]))
        while True:
            raw = await ws.recv()
            for part in re.split(r"~m~\d+~m~", raw):
                if part.startswith("~h~"):
                    await ws.send(f"~m~{len(part)}~m~{part}")
                    continue
                if not part.startswith("{"):
                    continue
                msg = json.loads(part)
                m = msg.get("m")
                if m == "symbol_error":
                    raise TVSymbolError(f"TradingView {m}: {part[:200]}")
                if m in ("series_error", "critical_error"):
                    raise RuntimeError(f"TradingView {m}: {part[:200]}")
                if m == "timescale_update":
                    return msg["p"][1]["sds_1"]["s"]


def bars_to_frame(rows: list) -> pd.DataFrame:
    """[{"v": [ts, o, h, l, c, vol]}, ...] -> OHLCV DataFrame (วันที่ = วันที่ UTC ของเวลาแท่ง เหมือน SET_INDEX)"""
    recs = []
    for r in rows or []:
        v = r.get("v") or []
        if len(v) < 5:
            continue
        recs.append({
            "Date": pd.Timestamp(datetime.fromtimestamp(v[0], timezone.utc).date()),
            "Open": v[1], "High": v[2], "Low": v[3], "Close": v[4],
            "Volume": v[5] if len(v) > 5 and v[5] is not None else 0,
        })
    if not recs:
        return pd.DataFrame(columns=OHLCV, index=pd.DatetimeIndex([], name="Date"))
    df = pd.DataFrame(recs).set_index("Date")
    df = df[OHLCV].apply(pd.to_numeric, errors="coerce").dropna(subset=["Open", "High", "Low", "Close"])
    df = df[(df[["Open", "High", "Low", "Close"]] > 0).all(axis=1)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.index = pd.DatetimeIndex(df.index).normalize()
    df.index.name = "Date"
    df["Volume"] = df["Volume"].fillna(0)
    return df


def fetch_stock_daily(ticker: str, n_bars: int, adjustment: str,
                      now: Optional[datetime] = None) -> pd.DataFrame:
    """OHLCV รายวันของหุ้นจาก TradingView · ล้ม (ทุกครั้งที่ลอง) / ไม่มีแท่ง → raise"""
    rows, err = None, None
    for attempt in range(1, TV_STOCK_ATTEMPTS + 1):
        try:
            rows = asyncio.run(asyncio.wait_for(
                _fetch_bars_async(tv_symbol(ticker), n_bars, adjustment), timeout=TV_TIMEOUT_SEC))
            break
        except TVSymbolError:
            raise
        except Exception as e:  # noqa: BLE001 - ทุกแบบถือว่าล้ม แล้วลองใหม่
            err = e
            if attempt < TV_STOCK_ATTEMPTS:
                time.sleep(2)
    if rows is None:
        raise err  # type: ignore[misc]
    df = bars_to_frame(rows)
    df, _ = drop_unclosed_today(df, now or datetime.now(BKK_TZ))
    if df.empty:
        raise RuntimeError(f"TradingView {tv_symbol(ticker)}: no bars")
    return df
