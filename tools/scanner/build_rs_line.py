"""RS line รายหุ้นสำหรับกราฟหน้าหุ้นของ stockdesk → data/results/output/rs_line.json

RS line = ราคาปิดหุ้น ÷ SET_INDEX ปิด (วันทำการเดียวกัน · วันที่ดัชนีไม่มีข้อมูล → ข้าม) + เส้นเฉลี่ย 30 วัน
วันที่หุ้นไม่มีการซื้อขาย (Volume ≤ 0 และราคาเท่าวันก่อน เช่นพัก SP · ราคาแช่แข็งแต่ SET ขยับ) → ไม่มีจุดบนเส้น (ตัดก่อนคิด · MA30 นับเฉพาะวันที่มีซื้อขาย)
สูตรอยู่ที่ tools/core/rs_line.py (rs_line_same_day · rs_ma) · อ่านราคาแบบเดียวกับ scan_rs7.read_stock
ช่วงวัน = 1 ปีปฏิทินย้อนจากวันล่าสุดของดัชนี · MA30 คิดก่อนตัดช่วง

รูปแบบไฟล์ (format 2 · เล็กที่สุดที่ทดสอบ 10 ธ.ค. 69: 1 ปี ~2.2 MB · repo โตหลัง git บีบอัด ~22 KB/วัน):
  dates เก็บครั้งเดียว · tickers หุ้นละบรรทัด {"e": e, "rs": [...], "ma": [...]}
  ค่าเป็นจำนวนเต็ม 4 หลัก · ค่าจริง = ตัวเลข × 10^-e (e ต่อหุ้น · ค่าสูงสุดของหุ้นนั้น = 1000–9999) · ไม่มีค่า = null
  (ปัดคลาดสูงสุด ~0.5% ของค่า · ใช้วาดกราฟ ไม่ใช้คำนวณต่อ)

อ่านไฟล์ในเครื่องเท่านั้น (data/history cache + SET_INDEX.csv) · ไม่ดึงข้อมูลภายนอก
ไฟล์หุ้นเสีย → ข้ามตัวนั้น + warnings[] · ดัชนีอ่านไม่ได้ → ไฟล์ว่าง + warnings[] · exit 0 เสมอเมื่อเขียนไฟล์ได้ (job ไม่แดง)
ทบทวนตอน refactor: RS line (ยังไม่มี Blue Dot / ลูกศรใน /scanner)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
from config import HISTORY_DIR, RESULTS_DIR  # noqa: E402
from tools.core import rs_line as rsl  # noqa: E402
from scan_rs7 import read_set_index, read_stock  # noqa: E402
from utils import iter_stock_files  # noqa: E402

OUT_FILE = RESULTS_DIR / "output" / "rs_line.json"
BKK = timezone(timedelta(hours=7))
RANGE_YEARS = 1
INT_DIGITS = 4
FORMAT = 2


def scale_exp(values) -> int:
    """e ที่ทำให้ค่าสูงสุด (สัมบูรณ์) ของหุ้น × 10^e อยู่ใน 1000–9999"""
    m = max((abs(v) for v in values if v is not None and math.isfinite(v)), default=0.0)
    if m <= 0:
        return 0
    e = INT_DIGITS - math.floor(math.log10(m)) - 1
    if round(m * 10 ** e) >= 10 ** INT_DIGITS:   # ปัดแล้วล้นเป็น 5 หลัก (เช่น 9999.6)
        e -= 1
    return e


def _int(x, e: int) -> int | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return int(round(x * 10 ** e)) if math.isfinite(x) else None


def series_for(close: pd.Series, index_close: pd.Series, dates: pd.DatetimeIndex) -> dict | None:
    """RS + MA30 ของหุ้นหนึ่งตัว จัดเรียงตาม dates เป็นจำนวนเต็ม × 10^e (ไม่มีค่า = None) · ไม่มีค่าในช่วงเลย = None"""
    rs = rsl.rs_line_same_day(close, index_close)
    if rs.empty:
        return None
    ma = rsl.rs_ma(rs)
    rs_d, ma_d = rs.reindex(dates), ma.reindex(dates)
    if rs_d.notna().sum() == 0:
        return None
    rs_v = [None if pd.isna(v) else float(v) for v in rs_d]
    ma_v = [None if pd.isna(v) else float(v) for v in ma_d]
    e = scale_exp(rs_v + ma_v)
    return {"e": e, "rs": [_int(v, e) for v in rs_v], "ma": [_int(v, e) for v in ma_v]}


def traded_rows(df: pd.DataFrame) -> pd.DataFrame:
    """ตัดวันไม่มีซื้อขายจริง = Volume ≤ 0 และ Close เท่าวันก่อนหน้า (พัก SP / ไม่มีคนซื้อขาย ราคาแช่แข็ง
    ทำให้เส้น RS ขยับหลอกตาม SET) · Volume 0 แต่ราคาขยับ = วอลุ่ม Yahoo ผิด → เก็บไว้"""
    vol = pd.to_numeric(df["Volume"], errors="coerce")
    close = pd.to_numeric(df["Close"], errors="coerce")
    frozen = (vol.fillna(0) <= 0) & (close == close.shift(1))
    return df[~frozen]


def build(history_dir: Path, set_index_file: Path) -> dict:
    out = {"generated_at": datetime.now(BKK).isoformat(timespec="seconds"), "as_of": None,
           "range": f"{RANGE_YEARS}y", "ma_window": rsl.RS_MA_WINDOW, "format": FORMAT,
           "formula": "rs = Close หุ้น ÷ Close SET_INDEX (วันเดียวกัน) · ma = ค่าเฉลี่ย rs 30 วัน",
           "scale": "ค่าจริง = ตัวเลข × 10^-e (e ต่อหุ้น · จำนวนเต็ม 4 หลัก)",
           "dates": [], "tickers": {}, "warnings": []}
    try:
        idx = read_set_index(set_index_file)["Close"].dropna()
    except Exception as e:  # noqa: BLE001
        out["warnings"].append(f"SET_INDEX.csv อ่านไม่ได้ ({type(e).__name__}: {e}) — ไม่มี RS line")
        return out
    if idx.empty:
        out["warnings"].append("SET_INDEX.csv ว่าง — ไม่มี RS line")
        return out
    as_of = idx.index[-1]
    start = as_of - pd.DateOffset(years=RANGE_YEARS)
    dates = idx.index[idx.index >= start]
    out["as_of"] = as_of.strftime("%Y-%m-%d")
    out["dates"] = [d.strftime("%Y-%m-%d") for d in dates]
    errors = []
    for fp in iter_stock_files(history_dir):
        t = fp.stem
        try:
            df, _ = read_stock(fp)
            if df is None or df.empty:
                continue
            df = traded_rows(df)
            if df.empty:
                continue
            s = series_for(df["Close"], idx, dates)
            if s is not None:
                out["tickers"][t] = s
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}:{type(e).__name__}")
    if errors:
        out["warnings"].append(f"อ่านไฟล์ราคาไม่ได้ {len(errors)} ตัว (ข้าม): {', '.join(errors[:20])}")
    return out


def dumps(out: dict) -> str:
    """JSON หุ้นละบรรทัด (dates ครั้งเดียว) — git เก็บส่วนต่างรายวันได้เล็ก · อ่านด้วย json.loads ปกติ"""
    j = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)  # noqa: E731
    head = {k: v for k, v in out.items() if k != "tickers"}
    rows = ",\n".join(f"{j(t)}:{j(v)}" for t, v in out.get("tickers", {}).items())
    return j(head)[:-1] + ',"tickers":{\n' + rows + ("\n" if rows else "") + "}}\n"


def write_json(out: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dumps(out))
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="RS line (ราคาปิด ÷ SET) + MA30 → rs_line.json")
    ap.add_argument("--history-dir", type=Path, default=HISTORY_DIR)
    ap.add_argument("--set-index", type=Path, default=None, help="default <history-dir>/SET_INDEX.csv")
    ap.add_argument("--out", type=Path, default=OUT_FILE)
    a = ap.parse_args(argv)
    print("📈 [RS line] กำลังสร้าง rs_line.json ...")
    try:
        out = build(a.history_dir, a.set_index or a.history_dir / "SET_INDEX.csv")
    except Exception as e:  # noqa: BLE001 — กันทุกกรณี: ยังเขียนไฟล์ว่าง + warning
        out = {"generated_at": datetime.now(BKK).isoformat(timespec="seconds"), "as_of": None, "range": f"{RANGE_YEARS}y",
               "ma_window": rsl.RS_MA_WINDOW, "format": FORMAT, "dates": [], "tickers": {}, "warnings": [f"build_rs_line ล้ม: {type(e).__name__}: {e}"]}
    for w in out["warnings"]:
        print(f"  ⚠️ {w}")
    try:
        write_json(out, a.out)
    except Exception as e:  # noqa: BLE001
        print(f"❌ [RS line] เขียน {a.out} ไม่ได้: {e}")
        return 1
    print(f"✅ [RS line] {a.out} ({a.out.stat().st_size / 1024:.0f} KB · {len(out['tickers'])} ตัว · {len(out['dates'])} วัน)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
