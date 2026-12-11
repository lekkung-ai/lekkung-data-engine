"""ไฟสัญญาณตลาด 0–3 ย้อนหลังทุกวันทำการ → data/results/output/market_regime_history.json

ใช้ให้ Report Card (stockdesk scripts/calculate_report_card.py) แยกผลตามไฟของวันติดสแกน · แสดงอย่างเดียว ไม่กรองหุ้น
สูตรชุดเดียวกับของเดิมทั้งหมด (ไม่มีสูตรใหม่ในไฟล์นี้):
  market_stage  = calculate_breadth.breadth_frames + classify_market_stage (ตัวเดียวกับที่เขียน breadth.json)
  ไฟ / a b c     = build_overview.build_light (ตัวเดียวกับไฟใน overview.json) เรียกทีละวันด้วยข้อมูลถึงวันนั้น
  phase         = scan_rs7.index_features (ผ่าน build_light)
คำนวณใหม่ทั้งไฟล์ทุกวัน (ไม่ต่อท้าย) จากไฟล์ราคาใน data/history + SET_INDEX.csv · ไม่ดึงข้อมูลภายนอก
  (หมายเหตุ: % หุ้นเหนือ SMA50 ย้อนหลังคิดจาก universe วันนี้ เหมือน breadth.json ทุกวัน)

flag "breadth_volume_zero" = ช่วงนับ DD (DD_MARKER_LOOKBACK_DAYS = 25 แท่งถึงวันนั้น) มีวันที่วอลุ่ม SET = 0 ตาม snapshot
  breadth.json ของ stockdesk (data/history/<วัน>/breadth.json · ช่วง ก.ค.–ก.ย. 69 ก่อนเปลี่ยนแหล่ง SET เป็น TradingView)
  → market_stage ที่หน้าเว็บโชว์วันนั้นนับ DD ขาด · มี snapshot ของวันนั้น = ดู 25 แท่งล่าสุดใน snapshot นั้น ·
  ไม่มี = ดู 25 วันทำการล่าสุดว่ามีวันที่ snapshot ใดบันทึกวอลุ่ม 0 ไหม · ค่าในไฟล์นี้คำนวณใหม่แล้ว แค่ติดธง ไม่ตัดทิ้ง
ตรวจตัวเอง: วันล่าสุดต้องได้ n_pass เท่ากับ overview.json (รอบเดียวกัน) · ไม่เท่า → warnings[] + print (exit 0)
พังทุกกรณี → ไม่เขียนไฟล์ (stockdesk เก็บไฟล์เดิม) + exit 0 · job ไม่แดง
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[1]
sys.path[:0] = [str(_ROOT), str(_HERE)]
from config import HISTORY_DIR, RESULTS_DIR  # noqa: E402
import calculate_breadth as cb  # noqa: E402
import build_overview as bo  # noqa: E402
import overview_config as C  # noqa: E402
from scan_rs7 import read_set_index  # noqa: E402

OUT_FILE = RESULTS_DIR / "output" / "market_regime_history.json"
OVERVIEW_FILE = RESULTS_DIR / "output" / "overview.json"
STOCKDESK_DIR = _ROOT / "stockdesk_repo"
BKK = timezone(timedelta(hours=7))
FORMAT = 1
FLAG_VOLUME_ZERO = "breadth_volume_zero"
# วันแรกที่ออกไฟล์: SET ต้องมีประวัติก่อนหน้าอย่างน้อยเท่านี้ (52W high/low + SMA50 ของ index_features ครบ)
WARMUP_BARS = 252


def volume_zero_snapshots(stockdesk_dir: Path, warnings: list) -> tuple[set[str], dict[str, bool]]:
    """snapshot breadth.json ใน stockdesk data/history → (วันที่ snapshot ใด ๆ บันทึกวอลุ่ม SET = 0,
    {วันของ snapshot: 25 แท่งล่าสุดถึงวันนั้นใน snapshot นั้นมีวอลุ่ม 0 ไหม})"""
    hist = stockdesk_dir / "data" / "history"
    if not hist.is_dir():
        warnings.append(f"ไม่พบ {hist} — ไม่มี flag {FLAG_VOLUME_ZERO}")
        return set(), {}
    zero: set[str] = set()
    own: dict[str, bool] = {}
    for p in sorted(hist.glob("*/breadth.json")):
        day = p.parent.name
        try:
            rows = json.loads(p.read_text(encoding="utf-8")).get("set_index") or []
        except Exception as e:  # noqa: BLE001
            warnings.append(f"อ่าน {day}/breadth.json ไม่ได้: {type(e).__name__}")
            continue
        rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("date"), str)] if isinstance(rows, list) else []
        zero |= {r["date"] for r in rows if r.get("volume") == 0}
        win = [r for r in rows if r["date"] <= day][-cb.DD_MARKER_LOOKBACK_DAYS:]
        if win and win[-1]["date"] == day:
            own[day] = any(r.get("volume") == 0 for r in win)
    return zero, own


def build(history_dir: Path, set_index_file: Path, stockdesk_dir: Path, log=print) -> dict:
    warnings: list[str] = []
    closes = cb.load_universe_closes(history_dir)
    if not closes:
        raise RuntimeError(f"ไม่มีไฟล์ราคาที่ประวัติพอใน {history_dir}")
    set_cb = cb.read_set_index_csv(set_index_file)       # ตัวอ่านเดียวกับ calculate_breadth (ไม่มี fallback ดึงเน็ต)
    if set_cb is None:
        raise RuntimeError(f"{set_index_file} ไม่ครบ (cols ขาด หรือ < 200 แท่ง)")
    set_tr, breadth_df, thin = cb.breadth_frames(closes, set_cb)
    if thin:
        warnings.append(f"วันข้อมูลบาง (ไม่มีไฟ): {', '.join(thin)}")
    markers = set_tr["marker"].tolist()
    set_ov = read_set_index(set_index_file)               # ตัวอ่านเดียวกับ build_overview
    zero, own = volume_zero_snapshots(stockdesk_dir, warnings)
    sdates = [x.strftime("%Y-%m-%d") for x in set_tr.index]

    days = []
    first_i = min(WARMUP_BARS, len(set_tr) - 1)
    for i in range(first_i, len(set_tr)):
        d = set_tr.index[i]
        if d not in set_ov.index:
            continue
        brow = breadth_df.iloc[i]
        ma50 = brow["pct_above_ma50"]
        if pd.isna(ma50):
            continue
        ms = cb.classify_market_stage(breadth_df.iloc[: i + 1], markers[: i + 1])
        ds = d.strftime("%Y-%m-%d")
        bdict = {"market_stage": {"stage": ms["stage"], "dd_count_25d": ms["dd_count_25d"]},
                 "breadth": [{"date": ds, "pct_above_ma50": float(ma50),
                              "pct_above_ma200": None if pd.isna(brow["pct_above_ma200"]) else float(brow["pct_above_ma200"])}]}
        light = bo.build_light(set_ov, d, bdict, [])
        ok = {c["key"]: bool(c["pass"]) for c in light["checks"]}
        row = {"date": ds, "n_pass": light["n_pass"], "color": light["color"],
               "a": ok["market_stage"], "b": ok["index_phase"], "c": ok["ftd_or_breadth"],
               "stage": ms["stage"], "phase": light["checks"][1]["value"]["phase"]}
        flagged = own[ds] if ds in own else any(x in zero for x in sdates[max(0, i - cb.DD_MARKER_LOOKBACK_DAYS + 1): i + 1])
        if flagged:
            row["flag"] = FLAG_VOLUME_ZERO
        days.append(row)
    log(f"  ไฟย้อนหลัง {len(days)} วัน ({days[0]['date'] if days else '-'} → {days[-1]['date'] if days else '-'})"
        f" · flag {sum(1 for x in days if x.get('flag'))} วัน")
    return {"generated_at": datetime.now(BKK).isoformat(timespec="seconds"), "format": FORMAT,
            "as_of": days[-1]["date"] if days else None, "criteria": C.LIGHT,
            "fields": {"a": "market_stage == criteria.stage_ok", "b": "index phase == criteria.phase_ok",
                       "c": "FTD ภายใน ftd_within_days หรือ % หุ้นเหนือ SMA50 ≥ ma50_min_pct",
                       "flag": f"{FLAG_VOLUME_ZERO} = ช่วงนับ DD 25 แท่งถึงวันนั้นมีวอลุ่ม SET = 0 ใน snapshot breadth.json "
                               "(market_stage ที่โชว์วันนั้นนับ DD ขาด · ค่าที่นี่คำนวณใหม่แล้ว)"},
            "universe_count": len(closes), "warnings": warnings, "days": days}


def check_overview(out: dict, overview_file: Path) -> str | None:
    """n_pass วันเดียวกับ overview.json ต้องเท่ากัน · คืนข้อความเตือน (ไม่เท่า / เทียบไม่ได้) หรือ None"""
    try:
        ov = json.loads(overview_file.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return f"เทียบ overview.json ไม่ได้: {type(e).__name__}"
    light, as_of = ov.get("light") or {}, ov.get("as_of")
    mine = next((x for x in out["days"] if x["date"] == as_of), None)
    if mine is None or light.get("n_pass") is None:
        return f"เทียบ overview.json ไม่ได้: as_of {as_of} ไม่มีในไฟล์นี้ หรือ overview ไม่มีไฟ"
    if mine["n_pass"] != light["n_pass"]:
        return f"n_pass {as_of} ไม่ตรง overview.json: ที่นี่ {mine['n_pass']} · overview {light['n_pass']}"
    return None


def dumps(out: dict) -> str:
    """หัวไฟล์บรรทัดเดียว + days วันละบรรทัด (git เก็บแค่บรรทัดที่เปลี่ยน)"""
    head = {k: v for k, v in out.items() if k != "days"}
    lines = [json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False) for x in out["days"]]
    h = json.dumps(head, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return h[:-1] + ',"days":[\n' + ",\n".join(lines) + "\n]}\n"


def write_atomic(text: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ไฟสัญญาณตลาดย้อนหลังทุกวัน → market_regime_history.json")
    ap.add_argument("--history-dir", type=Path, default=HISTORY_DIR)
    ap.add_argument("--set-index", type=Path, default=None, help="default <history-dir>/SET_INDEX.csv")
    ap.add_argument("--stockdesk-dir", type=Path, default=STOCKDESK_DIR)
    ap.add_argument("--overview", type=Path, default=OVERVIEW_FILE)
    ap.add_argument("--out", type=Path, default=OUT_FILE)
    a = ap.parse_args(argv)
    print("🚦 [Regime] กำลังสร้าง market_regime_history.json...")
    try:
        out = build(a.history_dir, a.set_index or a.history_dir / "SET_INDEX.csv", a.stockdesk_dir)
    except Exception as e:  # noqa: BLE001 — ไม่เขียนไฟล์ · stockdesk เก็บไฟล์เดิม · job ไม่แดง
        print(f"  ❌ [Regime] ล้ม: {type(e).__name__}: {e} — ไม่เขียนไฟล์")
        return 0
    w = check_overview(out, a.overview)
    if w:
        out["warnings"].append(w)
    for x in out["warnings"]:
        print(f"  ⚠️ {x}")
    try:
        write_atomic(dumps(out), a.out)
    except Exception as e:  # noqa: BLE001
        print(f"  ❌ [Regime] เขียน {a.out} ไม่ได้: {e}")
        return 0
    print(f"✅ [Regime] {a.out} ({a.out.stat().st_size / 1024:.1f} KB) as_of={out['as_of']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
