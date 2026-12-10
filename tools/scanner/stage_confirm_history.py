"""stage_confirm_history.py — เติม Stage ยืนยัน (แบบ D) ย้อนหลังลง stockdesk data/scans/market_stage_transitions.json

รันหลัง stockdesk scripts/compute_scan_history.py (daily-scan.yml · Post-process) — ไฟล์นั้นสร้าง runs ของ Stage ดิบ
สคริปต์นี้ "เพิ่มอย่างเดียว": ต่อหุ้นเพิ่ม "confirmedRuns" (รูปแบบเดียวกับ runs: [stage, วันแรก, วันสุดท้าย])
+ ระดับไฟล์เพิ่ม "confirmed" {rule, upDays, generated_at} · runs / dates เดิมไม่แตะ
+ closeByDate เติมราคาปิดของวันแรกของแต่ละ confirmedRun ที่ยังไม่มี (จาก snapshot · ค่าเดิมไม่แตะ)

ค่ายืนยันรายวัน:
  - วันที่ snapshot data/history/<วัน>/market_stage.json มี Stage_Confirmed (สแกนคิดไว้แล้ว) → ใช้ค่านั้น
    (ให้วันล่าสุดตรงกับ market_stage.json ที่หน้าเว็บอ่านทุกตัว)
  - วันเก่าที่ยังไม่มีฟิลด์ → ไล่กติกา stage_core.confirm_sequence บน Stage ดิบรายวันของไฟล์ transitions เอง
ไฟล์ไม่มี / อ่านไม่ได้ → เตือนแล้วจบแบบ exit 0 (job ไม่แดง · หน้าเว็บใช้ Stage ดิบแทน)
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent))
from stage_core import CONFIRM_UP_DAYS, confirm_sequence  # noqa: E402

TRANSITIONS = Path("data") / "scans" / "market_stage_transitions.json"
RULE = "D: ขึ้นระดับ (→ Accumulation/Bull/S.Bull · Recovery จากขาลง) รอ 3 วัน · ลงระดับ (รวม Bull/S.Bull → Accumulation) เปลี่ยนทันที"


def daily_raw(runs: list, dates: list[str]) -> list[str | None]:
    """runs → Stage ดิบต่อวันของ dates · วันที่ไม่อยู่ในช่วงใด = None (วันที่ขาดภายใน run นับเป็น Stage ของ run)"""
    out: list[str | None] = [None] * len(dates)
    pos = {d: i for i, d in enumerate(dates)}
    for r in runs:
        if not (isinstance(r, list) and len(r) == 3 and all(isinstance(x, str) for x in r)):
            continue
        st, a, b = r
        for d in dates:
            if a <= d <= b:
                out[pos[d]] = st
    return out


def to_runs(seq: list[str | None], dates: list[str]) -> list[list[str]]:
    runs: list[list[str]] = []
    for d, st in zip(dates, seq):
        if st is None:
            continue
        if runs and runs[-1][0] == st:
            runs[-1][2] = d
        else:
            runs.append([st, d, d])
    return runs


def snapshot_confirmed(hist_dir: Path, dates: list[str],
                       prices: dict[str, dict[str, float]] | None = None) -> dict[str, dict[str, str]]:
    """{วัน: {ticker: Stage_Confirmed}} เฉพาะ snapshot ที่มีฟิลด์นี้แล้ว · prices (ถ้าส่งมา) เติม {วัน: {ticker: Price}}"""
    out: dict[str, dict[str, str]] = {}
    for d in dates:
        p = hist_dir / d / "market_stage.json"
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = rows.get("data", []) if isinstance(rows, dict) else rows
        if prices is not None:
            prices[d] = {r["Ticker"]: r["Price"] for r in rows if isinstance(r, dict) and r.get("Ticker")
                         and isinstance(r.get("Price"), (int, float))}
        m = {r["Ticker"]: r["Stage_Confirmed"] for r in rows
             if isinstance(r, dict) and r.get("Ticker") and isinstance(r.get("Stage_Confirmed"), str)}
        if m:
            out[d] = m
    return out


def add_confirmed(data: dict, snap: dict[str, dict[str, str]],
                  prices: dict[str, dict[str, float]] | None = None) -> tuple[int, int]:
    """เติม confirmedRuns ในข้อมูล transitions (แก้ในที่) · คืน (จำนวนหุ้น, วันที่ใช้ค่าจาก snapshot)
    closeByDate: เติมราคาปิดของวันแรกของแต่ละ confirmedRun ที่ยังไม่มี (จาก snapshot · เพิ่ม key อย่างเดียว)"""
    dates = [d for d in data.get("dates", []) if isinstance(d, str)]
    n = 0
    for t in data.get("tickers", []):
        if not isinstance(t, dict):
            continue
        raw = daily_raw(t.get("runs") or [], dates)
        seq = [x["Stage_Confirmed"] if x else None for x in confirm_sequence(raw)]
        for i, d in enumerate(dates):
            v = snap.get(d, {}).get(t.get("ticker"))
            if v is not None and raw[i] is not None:
                seq[i] = v
        t["confirmedRuns"] = to_runs(seq, dates)
        cbd = t.get("closeByDate")
        if prices and isinstance(cbd, dict):
            for _, start, _ in t["confirmedRuns"]:
                p = prices.get(start, {}).get(t.get("ticker"))
                if start not in cbd and p is not None:
                    cbd[start] = p
            t["closeByDate"] = dict(sorted(cbd.items()))
        n += 1
    data["confirmed"] = {
        "rule": RULE, "upDays": CONFIRM_UP_DAYS,
        "generated_at": datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%dT%H:%M:%S+07:00"),
    }
    return n, len(snap)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stockdesk-dir", required=True)
    args = ap.parse_args(argv)
    root = Path(args.stockdesk_dir)
    path = root / TRANSITIONS
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"  ⚠️ WARNING: stage_confirm_history: อ่าน {path} ไม่ได้ ({type(e).__name__}) — ไม่เติม Stage ยืนยัน")
        return 0
    if not isinstance(data, dict) or not isinstance(data.get("tickers"), list):
        print("  ⚠️ WARNING: stage_confirm_history: รูปแบบไฟล์ transitions ไม่ตรง — ไม่เติม Stage ยืนยัน")
        return 0
    prices: dict[str, dict[str, float]] = {}
    snap = snapshot_confirmed(root / "data" / "history", data.get("dates", []), prices)
    n, snap_days = add_confirmed(data, snap, prices)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"  ✓ stage_confirm_history: confirmedRuns {n} หุ้น · {len(data.get('dates', []))} วัน "
          f"(ใช้ค่าจาก snapshot {snap_days} วัน)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
