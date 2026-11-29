"""build_rs7_bear_leaders.py — หุ้นที่เคยติด RS-7 แบบ 1/4/7 ระหว่างช่วง A รอบล่าสุด → output/rs7_bear_leaders.json

ใช้ในหน้า /sepa (ป้าย "เคยเป็นผู้นำตอนตลาดลง") · เกณฑ์ใน rs7_bear_leaders_config.py
ใช้ของเดิม (import ไม่เขียนซ้ำ):
  ช่วง A    → rs7.json series[].phase ของวันนี้ (scan_rs7 เขียน) · อ่านไม่ได้ → scan_rs7.index_features บน SET_INDEX.csv
  ผลรายวัน  → report_card_events.load_live (stockdesk data/history/<วัน>/rs7_hits.json + rs7_hits.json วันนี้ใน output/)
              + data/backfill/rs7_hits_backfill.json · รวมด้วย report_card_events.merge_days (วันซ้ำ = history)
  วันทำการ  → set_holidays.is_trading_day (days_missing ไม่นับวันหยุด)

รันเป็น step แยกใน daily-scan.yml หลัง RS-7 (continue-on-error) ไม่อยู่ใน run_all.py → ไม่เข้า failed_steps
ไม่มีข้อมูล → ไฟล์ว่าง + warnings · เขียน atomic (tmp → rename) · exit 0 เสมอ ยกเว้นเขียนไฟล์ไม่ได้ · ไม่ดึงข้อมูลภายนอก
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
from config import HISTORY_DIR, RESULTS_DIR  # noqa: E402
from tools.core.set_holidays import is_trading_day  # noqa: E402
import rs7_bear_leaders_config as C  # noqa: E402
from report_card_events import _load, find_stockdesk, load_live, merge_days  # noqa: E402

OUT_FILE = RESULTS_DIR / "output" / "rs7_bear_leaders.json"
TODAY_DIR = RESULTS_DIR / "output"
BKK = timezone(timedelta(hours=7))
BACKFILL = "rs7_hits_backfill.json"


def load_series(rs7_file: Path, set_index_file: Path, warnings: list) -> tuple[list[tuple[str, str]], str | None]:
    """([(date, phase), ...] เรียงตามวัน, as_of) · rs7.json series ก่อน · ไม่มี → index_features บน SET_INDEX.csv"""
    d = _load(rs7_file)
    if isinstance(d, dict) and d.get("series"):
        s = [(r["date"], r.get("phase") or "-") for r in d["series"] if r.get("date")]
        return sorted(s), d.get("as_of") or (s[-1][0] if s else None)
    warnings.append(f"{rs7_file.name} อ่านไม่ได้หรือไม่มี series — คำนวณช่วงจาก SET_INDEX.csv (index_features)")
    from scan_rs7 import index_features, read_set_index  # noqa: E402 — ใช้เฉพาะตอนไม่มี rs7.json
    from rs7_config import RS7_CONFIG  # noqa: E402
    f = index_features(read_set_index(set_index_file)).iloc[-RS7_CONFIG["series_days"]:]
    s = [(i.strftime("%Y-%m-%d"), p) for i, p in zip(f.index, f["phase"])]
    return s, s[-1][0] if s else None


def latest_run(series: list[tuple[str, str]], phase: str) -> dict | None:
    """ช่วง phase ติดกันช่วงล่าสุดใน series → {from, to, is_current, trading_days, dates} · ไม่เคยมี → None"""
    k = len(series) - 1
    while k >= 0 and series[k][1] != phase:
        k -= 1
    if k < 0:
        return None
    j = k
    while j > 0 and series[j - 1][1] == phase:
        j -= 1
    dates = [d for d, _ in series[j:k + 1]]
    return {"phase": phase, "from": dates[0], "to": dates[-1], "is_current": k == len(series) - 1,
            "trading_days": len(dates), "starts_at_series_start": j == 0, "dates": dates}


def min_days(trading_days: int, share: float = C.MIN_SHARE) -> int:
    """วันขั้นต่ำของป้าย = ceil(trading_days × share) อย่างน้อย 1"""
    return max(1, math.ceil(trading_days * share - 1e-9))


def collect(days: dict, dates: list[str], fields_hint: list | None) -> list[dict]:
    """แถวต่อหุ้นที่ติดแบบใน C.PATTERNS อย่างน้อย 1 วันใน dates"""
    acc: dict[str, dict] = {}
    for d in dates:
        h = days.get(d)
        if not h:
            continue
        fields = h.get("fields") or fields_hint or []
        ti, pi = fields.index("ticker"), fields.index("patterns")
        for row in h.get("rows") or []:
            pats = [(int(p[0]), p[1]) for p in (row[pi] or []) if int(p[0]) in C.PATTERNS]
            if not pats:
                continue
            a = acc.setdefault(row[ti], {"t": row[ti], "patterns": set(), "first_date": d, "last_date": d,
                                         "days": 0, "last_status": []})
            a["patterns"].update(p for p, _ in pats)
            a["days"] += 1
            a["last_date"] = d
            a["last_status"] = [[p, s] for p, s in sorted(pats)]
    rows = [{**a, "patterns": sorted(a["patterns"])} for a in acc.values()]
    rows.sort(key=lambda r: (-r["days"], r["last_date"] and -int(r["last_date"].replace("-", "")), r["t"]))
    return rows


def build(rs7_file: Path, set_index_file: Path, stockdesk: Path | None, today_dir: Path | None) -> dict:
    warnings: list[str] = []
    out = {"generated_at": datetime.now(BKK).isoformat(timespec="seconds"), "as_of": None,
           "rule_version": C.RULE_VERSION, "patterns": C.PATTERNS, "window": None,
           "sources": {"backfill": {"exists": False, "from": None, "to": None, "days": 0},
                       "history": {"from": None, "to": None, "days": 0}},
           "coverage": {"days_with_data": 0, "days_missing": []},
           "badge_rule": {"min_share": C.MIN_SHARE, "min_days": None}, "rows": [], "warnings": warnings}

    series, as_of = load_series(rs7_file, set_index_file, warnings)
    out["as_of"] = as_of
    run = latest_run(series, C.PHASE)
    if run is None:
        warnings.append(f"ไม่เคยมีช่วง {C.PHASE} ใน series ({len(series)} วัน) — ไม่มีรายชื่อ")
        return out
    if run["starts_at_series_start"]:
        warnings.append(f"ช่วง {C.PHASE} เริ่มตั้งแต่วันแรกของ series ({run['from']}) — อาจเริ่มก่อนหน้านั้น")
    dates = run.pop("dates")
    run.pop("starts_at_series_start")
    out["window"] = run

    if stockdesk is None:
        warnings.append("ไม่พบ stockdesk (data/history, data/backfill) — ใช้ได้แค่ rs7_hits.json ของวันนี้")
    live = load_live(stockdesk, today_dir, "rs7_hits")
    bf = _load(stockdesk / "data" / "backfill" / BACKFILL) if stockdesk else None
    bf_days = (bf or {}).get("days") or {}
    if bf is None:
        warnings.append(f"ไม่มีไฟล์ backfill ({BACKFILL}) — ใช้เฉพาะ history")
    days, source = merge_days(bf_days, live)
    if bf is not None:
        ds = sorted(bf_days)
        out["sources"]["backfill"] = {"exists": True, "from": ds[0] if ds else None, "to": ds[-1] if ds else None,
                                      "days": sum(1 for s in source.values() if s == "backfill")}
    ls = sorted(d for d, s in source.items() if s == "live")
    out["sources"]["history"] = {"from": ls[0] if ls else None, "to": ls[-1] if ls else None, "days": len(ls)}
    if not days:
        warnings.append("ไม่มีผล rs7_hits จากทั้ง backfill และ history — ไม่มีรายชื่อ")

    fields_hint = (bf or {}).get("fields") or next((h.get("fields") for h in live.values() if h.get("fields")), None)
    have = [d for d in dates if d in days]
    out["coverage"] = {"days_with_data": len(have),
                       "days_missing": [d for d in dates if d not in days and is_trading_day(date.fromisoformat(d))]}
    out["rows"] = collect(days, dates, fields_hint)
    need = min_days(run["trading_days"])
    out["badge_rule"]["min_days"] = need
    for r in out["rows"]:
        r["badge"] = r["days"] >= need
    return out


def write_json(out: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="RS-7 bear-market leaders (patterns 1/4/7 in latest phase A)")
    ap.add_argument("--rs7", type=Path, default=TODAY_DIR / "rs7.json")
    ap.add_argument("--set-index", type=Path, default=HISTORY_DIR / "SET_INDEX.csv")
    ap.add_argument("--stockdesk-dir", type=Path, default=None)
    ap.add_argument("--today-dir", type=Path, default=TODAY_DIR, help="โฟลเดอร์ที่มี rs7_hits.json ของวันนี้")
    ap.add_argument("--out", type=Path, default=OUT_FILE)
    a = ap.parse_args(argv)
    print("🐻 [RS-7 bear leaders] กำลังสร้าง rs7_bear_leaders.json...")
    try:
        out = build(a.rs7, a.set_index, find_stockdesk(a.stockdesk_dir), a.today_dir)
    except Exception as e:  # noqa: BLE001 — กันทุกกรณี: ยังเขียนไฟล์ว่าง + warning
        out = {"generated_at": datetime.now(BKK).isoformat(timespec="seconds"), "as_of": None,
               "rule_version": C.RULE_VERSION, "patterns": C.PATTERNS, "window": None, "sources": {},
               "coverage": {"days_with_data": 0, "days_missing": []},
               "badge_rule": {"min_share": C.MIN_SHARE, "min_days": None}, "rows": [],
               "warnings": [f"build_rs7_bear_leaders ล้ม: {type(e).__name__}: {e}"]}
    for w in out["warnings"]:
        print(f"  ⚠️ {w}")
    try:
        write_json(out, a.out)
    except Exception as e:  # noqa: BLE001
        print(f"❌ เขียน {a.out} ไม่ได้: {e}")
        return 1
    w = out.get("window") or {}
    print(f"✅ {a.out} ({a.out.stat().st_size / 1024:.1f} KB) · ช่วง {w.get('from')}→{w.get('to')} · {len(out['rows'])} ตัว")
    return 0


if __name__ == "__main__":
    sys.exit(main())
