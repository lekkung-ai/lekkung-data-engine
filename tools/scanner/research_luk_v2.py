"""research_luk_v2.py — งานวิจัย: จุดเข้า × stop × วิธีออก แนว Martin Luk กับหุ้นไทยรายวัน (ไม่เกี่ยวกับหน้าเว็บ/สแกนรายวัน)

รันผ่าน .github/workflows/research-luk-v2.yml (กดเอง) → <out-dir>/luk_v2_report.md · luk_v2_trades.csv · luk_v2_locked_rule.json

point-in-time เหมือน backfill_hits.py: ทุกวันใช้แท่ง ≤ วันนั้น และ RS Rating ของวันนั้น (rs_rating_history)
ลำดับงาน: เลือกกฎจาก 70% แรก (simulate ถูกตัดข้อมูลที่เส้นแบ่ง จึงมองไม่เห็น 30% หลัง) → เขียนไฟล์ล็อกกฎ →
เปิดดู 30% หลังครั้งเดียว (open_holdout) เฉพาะเมื่อสั่ง --open-holdout และกฎที่ล็อกมีค่าเฉลี่ยหลังต้นทุนใน 70% แรกเป็นบวก
(holdout_status) · ค่าเริ่มต้น = ไม่เปิด · ตารางวินิจฉัยคิดหลังเลือกกฎเสร็จแล้ว จาก 70% แรกเท่านั้น ไม่มีผลต่อการเลือก

ข้อตกลงที่โค้ดนี้ใช้ (ผู้ใช้ตัดสิน 2026-12-29 หรือมาจากคำสั่งงาน) อยู่ใน ASSUMPTIONS ซึ่งพิมพ์ลงรายงานด้วย
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1]), str(_HERE)]
from config import HISTORY_DIR, RESULTS_DIR  # noqa: E402
import backfill_hits as B  # noqa: E402
import scan_luk as L  # noqa: E402
import scan_rs7 as R  # noqa: E402
from luk_config import LUK_CONFIG  # noqa: E402
from utils import load_fund_tickers  # noqa: E402
from vcp import thai_tick  # noqa: E402

OUT_DIR = RESULTS_DIR / "research_luk_v2"
REPORT_FILE, TRADES_FILE, LOCK_FILE = "luk_v2_report.md", "luk_v2_trades.csv", "luk_v2_locked_rule.json"

SELECT_FRAC = 0.70
MIN_TRADES = 100
MIN_PF = 1.2
DEFAULT_COST_PCT = 0.34
SLIP_TICKS = 1
B1_PCT, MIN_STOP_TICKS = 1.5, 3
PARTIAL_FRAC, PARTIAL_R = 0.15, 3.0
MARKET_MIN_PCT = 60.0
GROUP_MIN = 3
BASE_ADR = 3.0
RS_WARMUP = 126                 # rs_score.MIN_DAYS (เหมือน luk_start ใน backfill_hits)
EPS = 1e-9

ENTRIES = {"A1": "ย่อ แล้วซื้อเมื่อทะลุ high วันสัญญาณ", "A2": "ดึงกลับ ซื้อราคาปิดวันนั้น",
           "A3": "ดึงกลับ ซื้อราคาเปิดวันถัดไป"}
STOPS = {"B1": "max(1.5%, 3 tick)", "B2": "ใต้ low วันสัญญาณ 1 tick", "B3": "เหมือน B2 ข้ามถ้าห่างเกินครึ่ง ADR"}
EXITS = {"C1": "ปิดใต้ EMA9", "C2": "ปิดใต้ EMA21", "C3": "ขาย 15% ที่ 3R ที่เหลือปิดใต้ EMA9"}
MARKETS = {"D1": "ไม่กรองตลาด", "D2": "ผู้นำ ≥ 60% เหนือ EMA21"}
GROUPS = {"E1": "ไม่กรองกลุ่ม", "E2": "กลุ่มเดียวกัน ≥ 3 ตัวเหนือ EMA21"}
ADRS = {"F1": 3.0, "F2": 4.0, "F3": 5.0}
LABELS = {**ENTRIES, **STOPS, **EXITS, **MARKETS, **GROUPS, **{k: f"ADR ≥ {v:g}%" for k, v in ADRS.items()}}

ASSUMPTIONS = [
    "ผู้นำ = กรองราคา มูลค่าซื้อขาย และ ADR ก่อน แล้วเรียง RS Rating ของวันนั้นเอา 30 ตัวแรก (ลำดับเดียวกับ scan_luk.py) · "
    "ตอนทดสอบ ADR 4% และ 5% จึงจัด Top 30 ใหม่จากหุ้นที่ผ่าน ADR ระดับนั้น",
    "ตัวกรองตลาด D2 และตัวกรองกลุ่ม E2 คิดจากหุ้นชุด ADR 3% เสมอ แม้ตอนทดสอบ ADR 4% และ 5% เพื่อให้แต่ละรอบเปลี่ยนเรื่องเดียว",
    "E2 นับหุ้นทุกตัวที่ผ่านตัวกรอง (ไม่ใช่แค่ Top 30) · หุ้น mai ไม่มี subsector จึงใช้ sector แทน และนับเฉพาะหุ้น mai ด้วยกัน · "
    "หุ้นที่ไม่มีข้อมูลกลุ่มเลย (ตลาด “ไม่ทราบ”) ถือว่าไม่ผ่าน E2",
    "A1 ใช้ได้เฉพาะวันทำการถัดไปวันเดียว · จุดเข้า A1 = high วันสัญญาณ + 1 tick · stop และการข้ามไม้แบบ B3 วัดจากจุดเข้านี้ "
    "แม้วันจริงเปิดกระโดดสูงกว่า ส่วนกำไร ขาดทุน และ R คิดจากราคาที่ซื้อได้จริง",
    "จุดเข้า A1 อาจต่ำกว่าของ scan_luk.py 1 tick ในบางวัน เพราะโค้ดเดิมปัดขึ้นเกินเมื่อราคามีเศษทศนิยมจาก Yahoo",
    "1R = ราคาที่ซื้อได้จริงรวม slippage ลบราคา stop",
    "การออกตาม EMA เริ่มเช็กวันเดียวกับที่เริ่มเช็ก stop (A2 = วันถัดจากวันซื้อ, A1 และ A3 = วันที่ซื้อ)",
    "C3: ถ้าวันเดียวกันแตะทั้ง stop และ 3R ถือว่าโดน stop ก่อน ยกเว้นวันที่เปิดเหนือ 3R แล้ว",
    "“โดน stop วันแรก” = โดน stop ในวันแรกที่เริ่มเช็ก stop (A2 คือวันถัดจากวันซื้อ)",
    "วันที่หุ้นไม่มีการซื้อขาย (volume 0) ซื้อหรือขายไม่ได้ ต้องรอวันที่มีการซื้อขาย",
    "ค่าเฉลี่ย ค่ากลาง และ profit factor คิดจาก % ต่อไม้ น้ำหนักเท่ากันทุกไม้ ไม่ใช่ผลตอบแทนของพอร์ต",
    "ไม้ที่ยังไม่ปิดเมื่อข้อมูลหมด ตีราคาปิดวันสุดท้ายหัก slippage และค่าคอมเหมือนขายจริง",
    "ตัวเทียบก็ไม่เปิดไม้ซ้อนในหุ้นเดียวกัน และใช้ stop % ตรงตัวโดยไม่ปัด tick",
]


# ─────────────────────────────────────────────────────────── tick (thai_tick เดิมใช้กรอบของราคาตั้งต้น จึงข้ามเส้นแบ่งผิด)
def step_down(price: float, n: int = 1) -> float:
    """ลง n ช่องราคา โดยใช้ tick ของฝั่งที่ราคาลงไป: 10.00 ลง 3 = 9.85"""
    for _ in range(n):
        price = round(price - thai_tick(price - 1e-6), 6)
    return price


def step_up(price: float, n: int = 1) -> float:
    for _ in range(n):
        price = round(price + thai_tick(price + 1e-6), 6)
    return price


def grid_up(price: float) -> float:
    t = thai_tick(price)
    return round(math.ceil(price / t - 1e-4) * t, 4)


def a1_trigger(high: float) -> float:
    """high วันสัญญาณ + 1 tick (เหมือน scan_luk.long_risk แต่ tick ถูกฝั่งที่เส้นแบ่งราคา)"""
    return step_up(grid_up(high), 1)


def stop_for(kind: str, entry: float, signal_low: float, adr: float) -> float | None:
    """ราคา stop จาก "จุดเข้า" · None = ข้ามไม้ (B3)"""
    if kind == "B1":
        n = MIN_STOP_TICKS
        limit = entry * (1 - B1_PCT / 100)
        s = step_down(entry, n)
        while s > limit + EPS:
            s = step_down(s, 1)
        return s
    s = min(step_down(signal_low, 1), step_down(entry, MIN_STOP_TICKS))
    if kind == "B3" and (entry - s) / entry * 100 > adr / 2 + EPS:
        return None
    return s


# ─────────────────────────────────────────────────────────── rule / panel
@dataclass(frozen=True)
class Rule:
    entry: str = "A1"
    stop: str = "B1"
    exit: str = "C1"
    market: str = "D1"
    group: str = "E1"
    adr: str = "F1"

    @property
    def name(self) -> str:
        return "+".join(asdict(self).values())


def reclaim(x: dict, i: int) -> bool:
    """สัญญาณดึงกลับ: EMA9 > EMA21 > EMA50 และ low ต่ำกว่าเส้น EMA9 หรือ EMA21 แล้วปิดเหนือเส้นเดียวกัน"""
    if not x["e9"][i] > x["e21"][i] > x["e50"][i]:
        return False
    return any(x["l"][i] < x[k][i] < x["c"][i] for k in ("e9", "e21"))


def group_key(info: dict | None) -> tuple | None:
    info = info or {}
    if info.get("subsector"):
        return ("sub", info["subsector"])
    return (info.get("market"), info["sector"]) if info.get("sector") else None


class Panel:
    """arrays ต่อหุ้น + ผู้นำ/ตลาด/กลุ่มรายวัน (ทุกค่าของวัน d ใช้แท่ง ≤ d)"""

    def __init__(self, set_df: pd.DataFrame, frames: dict, rsr: pd.DataFrame, t2s: dict, start: int,
                 cfg: dict = LUK_CONFIG):
        self.cal = list(set_df.index)
        self.start, self.cfg, self.t2s = start, cfg, t2s
        self.x: dict[str, dict] = {}
        n = len(self.cal)
        passed: list[list] = [[] for _ in range(n)]
        base = {**cfg, "min_adr_pct": BASE_ADR}
        cal_ix = pd.Index(self.cal)
        for t, df in frames.items():
            df = df[df.index.isin(cal_ix)]
            df = df[~df.index.duplicated(keep="last")].sort_index()
            if len(df) < cfg["min_bars"]:
                continue
            x = L.stock_arrays(df, cfg)
            x["ci"] = cal_ix.get_indexer(df.index)
            x["ok"] = (x["v"] > 0) & np.isfinite(x["o"]) & (x["o"] > 0)
            self.x[t] = x
            for i in range(cfg["min_bars"] - 1, len(df)):
                if x["ci"][i] >= start and L.passes_filters(x, i, base)["adr"]:
                    passed[x["ci"][i]].append((t, i))
        self.leaders: dict[str, list[list]] = {k: [[] for _ in range(n)] for k in ADRS}
        self.market_pct: list[float] = [0.0] * n
        self.groups: list[Counter] = [Counter() for _ in range(n)]
        for d in range(start, n):
            day = self.cal[d]
            row = rsr.loc[day].dropna() if day in rsr.index else pd.Series(dtype=float)
            rs = {t: int(v) for t, v in row.items()}
            ranked = sorted((p for p in passed[d] if p[0] in rs), key=lambda p: (-rs[p[0]], p[0]))
            for k, a in ADRS.items():
                self.leaders[k][d] = [(t, i) for t, i in ranked if self.x[t]["adr"][i] >= a][:cfg["leader_top_n"]]
            above = lambda p: self.x[p[0]]["c"][p[1]] > self.x[p[0]]["e21"][p[1]]  # noqa: E731
            top = self.leaders["F1"][d]
            self.market_pct[d] = sum(map(above, top)) / len(top) * 100 if top else 0.0
            for p in passed[d]:
                key = group_key(t2s.get(p[0]))
                if key and above(p):
                    self.groups[d][key] += 1
        self._pb: dict = {}

    def is_signal(self, entry: str, t: str, i: int) -> bool:
        if entry != "A1":
            return reclaim(self.x[t], i)
        if (t, i) not in self._pb:
            self._pb[t, i] = L.long_pullback(self.x[t], i, self.cfg) is not None
        return self._pb[t, i]

    def signals(self, rule: Rule, last: int) -> list[tuple[str, int, int]]:
        """[(หุ้น, แท่งสัญญาณ, วันในปฏิทิน)] ถึงวัน last"""
        out = []
        for d in range(self.start, last + 1):
            if rule.market == "D2" and self.market_pct[d] < MARKET_MIN_PCT:
                continue
            for t, i in self.leaders[rule.adr][d]:
                if rule.group == "E2" and self.groups[d][group_key(self.t2s.get(t))] < GROUP_MIN:
                    continue
                if self.is_signal(rule.entry, t, i):
                    out.append((t, i, d))
        return out

    def market_of(self, t: str) -> str:
        return {"SET": "SET", "MAI": "mai"}.get(str((self.t2s.get(t) or {}).get("market")).upper(), "ไม่ทราบ")


# ─────────────────────────────────────────────────────────── การซื้อขายหนึ่งไม้
def find_entry(x: dict, i: int, kind: str, last: int) -> tuple[int, float, float] | None:
    """(แท่งที่ซื้อ, จุดเข้า, ราคาที่ซื้อได้ก่อน slippage) · None = ไม่ได้ซื้อ"""
    if kind == "A2":
        return (i, x["c"][i], x["c"][i]) if x["ok"][i] else None
    j = i + 1
    if j >= len(x["c"]) or x["ci"][j] > last or x["ci"][j] != x["ci"][i] + 1 or not x["ok"][j]:
        return None
    if kind == "A3":
        return j, x["o"][j], x["o"][j]
    trig = a1_trigger(x["h"][i])
    return (j, trig, max(x["o"][j], trig)) if x["h"][j] >= trig - EPS else None


def run_trade(x: dict, j: int, fill: float, stop: float, entry: str, exit_: str, last: int, cost: float) -> dict:
    """เดินทีละแท่งถึงวัน last · legs = [(สัดส่วน, ราคาก่อน slippage)]"""
    buy = step_up(fill, SLIP_TICKS)
    risk = buy - stop
    target = buy + PARTIAL_R * risk if exit_ == "C3" else math.inf
    line = x["e21"] if exit_ == "C2" else x["e9"]
    first = j + 1 if entry == "A2" else j
    legs, left, ema_exit = [], 1.0, False
    reason, k = "open", j
    n = int(np.searchsorted(x["ci"], last, side="right"))
    for k in range(first, n):
        o, h, l = x["o"][k], x["h"][k], x["l"][k]
        if x["ok"][k]:
            held_at_open = k > j                       # วันซื้อแบบ A1/A3 ยังไม่ได้ถือตอนก่อนเปิด
            if held_at_open and (ema_exit or o <= stop):
                legs.append((left, o))
                reason = "ema" if ema_exit else "stop_gap"
                break
            if held_at_open and left == 1.0 and o >= target:
                legs.append((PARTIAL_FRAC, o))
                left -= PARTIAL_FRAC
            if l <= stop + EPS:
                legs.append((left, stop))
                reason = "stop"
                break
            if left == 1.0 and h >= target:
                legs.append((PARTIAL_FRAC, target))
                left -= PARTIAL_FRAC
        ema_exit = ema_exit or bool(x["c"][k] < line[k])
    else:
        k = n - 1
        legs.append((left, x["c"][k]))
    sells = [(w, step_down(p, SLIP_TICKS)) for w, p in legs]
    net = sum(w * (p / buy - 1) for w, p in sells) * 100 - cost
    gross = sum(w * (p / fill - 1) for w, p in legs) * 100       # ราคาก่อน slippage ทั้งสองฝั่ง ไม่หักค่าคอม
    return {"exit_i": k, "buy": buy, "sell": sum(w * p for w, p in sells), "stop": stop, "net": net,
            "gross": gross, "fill": fill,
            "r": net / (risk / buy * 100), "days": k - j, "reason": reason, "partial": len(legs) > 1,
            "open": reason == "open", "first_day_stop": reason in ("stop", "stop_gap") and k == first}


def walk(panel: Panel, cands: list, entry: str, exit_: str, last: int, cost: float, stop_fn) -> list[dict]:
    """ซื้อตาม cands โดยไม่เปิดไม้ซ้อนในหุ้นเดียวกัน · stop_fn(x, i, d, จุดเข้า) → stop หรือ None (ข้าม)"""
    by_stock = defaultdict(list)
    for t, i, d in cands:
        by_stock[t].append((i, d))
    out = []
    for t, sig in by_stock.items():
        x, busy = panel.x[t], -1
        for i, d in sorted(sig):
            e = find_entry(x, i, entry, last)
            if e is None:
                continue
            j, ref, fill = e
            # A2 ซื้อตอนปิด จึงซื้อใหม่ได้ในวันที่ไม้เก่าถูกขายระหว่างวัน · A1/A3 ต้องรอวันหลังจากนั้น
            if j < busy or (j == busy and entry != "A2"):
                continue
            stop = stop_fn(x, i, d, ref)
            if stop is None or stop <= 0:
                continue
            tr = run_trade(x, j, fill, stop, entry, exit_, last, cost)
            busy = math.inf if tr["open"] else tr["exit_i"]
            out.append({"symbol": t, "market": panel.market_of(t), "signal_d": d, "entry_d": int(x["ci"][j]),
                        "sig_below_ema9": bool(x["c"][i] < x["e9"][i]),
                        "exit_d": int(x["ci"][tr["exit_i"]]), "stop_pct": (ref - stop) / ref * 100, **tr})
    return sorted(out, key=lambda r: (r["entry_d"], r["symbol"]))


def simulate(panel: Panel, rule: Rule, last: int, cost: float) -> list[dict]:
    fn = lambda x, i, d, ref: stop_for(rule.stop, ref, x["l"][i], x["adr"][i])  # noqa: E731
    return walk(panel, panel.signals(rule, last), rule.entry, rule.exit, last, cost, fn)


def simulate_control(panel: Panel, rule: Rule, trades: list[dict], last: int, cost: float) -> list[dict]:
    """ซื้อ Top 30 ทุกตัวในวันเดียวกับที่กฎเข้า · stop % = ค่ากลางของไม้กฎในวันนั้น"""
    pct = defaultdict(list)
    for t in trades:
        pct[t["signal_d"]].append(t["stop_pct"])
    med = {d: float(np.median(v)) for d, v in pct.items()}
    cands = [(t, i, d) for d in med for t, i in panel.leaders[rule.adr][d]]
    return walk(panel, cands, rule.entry, rule.exit, last, cost, lambda x, i, d, ref: ref * (1 - med[d] / 100))


# ─────────────────────────────────────────────────────────── สถิติ / การเลือกกฎ
def stats(trades: list[dict]) -> dict:
    n = len(trades)
    if not n:
        return {"n": 0, "win": None, "avg": None, "median": None, "avg_r": None, "pf": None, "streak": 0,
                "days": None, "first_day_stop": None, "ex_top2": None, "n_open": 0}
    net = np.array([t["net"] for t in trades])
    gain, loss = net[net > 0].sum(), -net[net <= 0].sum()
    run = streak = 0
    for t in sorted(trades, key=lambda r: (r["exit_d"], r["entry_d"], r["symbol"])):
        run = run + 1 if t["net"] <= 0 else 0
        streak = max(streak, run)
    by_day = defaultdict(float)
    for t in trades:
        by_day[t["entry_d"]] += t["net"]
    top2 = set(sorted(by_day, key=lambda d: (-by_day[d], d))[:2])
    rest = [t["net"] for t in trades if t["entry_d"] not in top2]
    return {"n": n, "win": float((net > 0).mean() * 100), "avg": float(net.mean()), "median": float(np.median(net)),
            "avg_r": float(np.mean([t["r"] for t in trades])),
            "pf": float(gain / loss) if loss > 0 else math.inf, "streak": streak,
            "days": float(np.mean([t["days"] for t in trades])),
            "first_day_stop": float(np.mean([t["first_day_stop"] for t in trades]) * 100),
            "ex_top2": float(np.mean(rest)) if rest else None, "n_open": sum(t["open"] for t in trades)}


def run_selection_variant(panel: Panel, rule: Rule, split: int, cost: float) -> dict:
    """ผลใน 70% แรก — เห็นข้อมูลถึงวันก่อนเส้นแบ่งเท่านั้น · ไม้ที่ยังไม่ปิดก่อนเส้นแบ่ง = ถือคร่อม ไม่นับ"""
    trades = simulate(panel, rule, split - 1, cost)
    used = [t for t in trades if not t["open"]]
    return {"rule": rule, "trades": trades, "used": used, "straddle": len(trades) - len(used), "stats": stats(used)}


def pick(rows: list[dict]) -> dict | None:
    """ค่าเฉลี่ยสูงสุดในแบบที่มี ≥ MIN_TRADES ไม้ · เท่ากัน = ตัวที่มาก่อน (กฎที่ง่ายกว่า)"""
    ok = [r for r in rows if r["stats"]["n"] >= MIN_TRADES]
    return max(ok, key=lambda r: r["stats"]["avg"]) if ok else None


def select_rule(panel: Panel, split: int, cost: float, log=print) -> dict:
    stage1 = [run_selection_variant(panel, Rule(entry=a, stop=b), split, cost) for a in ENTRIES for b in STOPS]
    best = pick(stage1)
    stage2 = []
    if best:
        for field, opts in (("exit", EXITS), ("market", MARKETS), ("group", GROUPS), ("adr", ADRS)):
            rows = [run_selection_variant(panel, replace(best["rule"], **{field: o}), split, cost) for o in opts]
            best = pick(rows)               # ตัวตั้งต้นอยู่ในรายการเสมอและมี ≥ MIN_TRADES จึงไม่เป็น None
            stage2.append({"field": field, "rows": rows, "winner": best["rule"]})
            log(f"  {field}: {getattr(best['rule'], field)}")
    return {"stage1": stage1, "stage1_winner": pick(stage1), "stage2": stage2, "winner": best}


def holdout_status(winner: dict | None, want_open: bool) -> str:
    """ด่านก่อนเปิด 30% หลัง: no_rule / failed_selection / not_requested / open"""
    if winner is None:
        return "no_rule"
    if not winner["stats"]["avg"] > 0:
        return "failed_selection"
    return "open" if want_open else "not_requested"


def diagnose(panel: Panel, sel: dict, split: int, cost: float) -> dict:
    """ตัวเทียบ Top 30 ของ 9 แบบใน 70% แรก (วินิจฉัยเท่านั้น) · ไม้ที่ถือคร่อมเส้นแบ่งไม่นับ เหมือนฝั่งกฎ"""
    out = {}
    for r in sel["stage1"]:
        ts = simulate_control(panel, r["rule"], r["trades"], split - 1, cost)
        out[r["rule"]] = [t for t in ts if not t["open"]]
    return {"control": out}


def judge(rule: Rule, s: dict, ctrl: dict, a3: dict | None) -> dict:
    pos = lambda v: v is not None and v > 0  # noqa: E731
    checks = [
        ("1. อย่างน้อย 100 ไม้", s["n"] >= MIN_TRADES, f"{s['n']} ไม้"),
        ("2. กำไรเฉลี่ยต่อไม้หลังต้นทุนเป็นบวก", pos(s["avg"]), _p(s["avg"])),
        ("3. ตัด 2 วันเข้าที่กำไรมากสุดแล้วยังบวก", pos(s["ex_top2"]), _p(s["ex_top2"])),
        ("4. ค่าเฉลี่ยดีกว่าตัวเทียบ", s["avg"] is not None and ctrl["avg"] is not None and s["avg"] > ctrl["avg"],
         f"{_p(s['avg'])} เทียบ {_p(ctrl['avg'])}"),
        ("5. profit factor อย่างน้อย 1.2", s["pf"] is not None and s["pf"] >= MIN_PF, _f(s["pf"])),
        ("6. กฎเดียวกันแต่ซื้อแบบ A3 ยังบวก", pos(a3["avg"]) if a3 else None,
         _p(a3["avg"]) if a3 else "ไม่ต้องใช้ (A2 ไม่ได้ชนะ)"),
    ]
    if s["n"] < MIN_TRADES:
        verdict = "ข้อมูลไม่พอ"
    else:
        verdict = "ผ่าน" if all(ok is not False for _, ok, _ in checks) else "ไม่ผ่าน"
    return {"verdict": verdict, "checks": checks}


def open_holdout(panel: Panel, rule: Rule, split: int, cost: float) -> dict:
    """เปิดดู 30% หลัง — เรียกครั้งเดียวหลังล็อกกฎ · เดินต่อเนื่องจากต้น เพื่อไม่เปิดซ้อนไม้ที่ถือคร่อมเส้นแบ่ง"""
    last = len(panel.cal) - 1
    after = lambda ts: [t for t in ts if t["entry_d"] >= split]  # noqa: E731
    full = simulate(panel, rule, last, cost)
    sets = {"rule": after(full), "control": after(simulate_control(panel, rule, full, last, cost))}
    if rule.entry == "A2":
        sets["a3"] = after(simulate(panel, replace(rule, entry="A3"), last, cost))
    out = {"trades": sets}
    for key, keep in (("incl", lambda t: True), ("excl", lambda t: not t["open"])):
        st = {k: stats([t for t in v if keep(t)]) for k, v in sets.items()}
        out[key] = {"stats": st, **judge(rule, st["rule"], st["control"], st.get("a3"))}
    return out


# ─────────────────────────────────────────────────────────── รายงาน
def _p(v) -> str:
    return "–" if v is None else f"{v:+.2f}%"


def _f(v, nd=2) -> str:
    return "–" if v is None else ("ไม่มีไม้แพ้" if math.isinf(v) else f"{v:.{nd}f}")


HEAD = ("| แบบ | ไม้ | win rate | เฉลี่ย | ค่ากลาง | R เฉลี่ย | profit factor | แพ้ติดกัน | วันถือ | stop วันแรก |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")


def _row(name: str, s: dict) -> str:
    pct = lambda v: "–" if v is None else f"{v:.1f}%"  # noqa: E731
    return (f"| {name} | {s['n']} | {pct(s['win'])} | {_p(s['avg'])} | {_p(s['median'])} | {_f(s['avg_r'])} | "
            f"{_f(s['pf'])} | {s['streak']} | {_f(s['days'], 1)} | {pct(s['first_day_stop'])} |")


def _by_market(trades: list[dict]) -> dict:
    return {m: stats([t for t in trades if t["market"] == m]) for m in ("SET", "mai", "ไม่ทราบ")
            if m != "ไม่ทราบ" or any(t["market"] == m for t in trades)}


PRICE_BUCKETS = (("ต่ำกว่า 5", 0, 5), ("5-10", 5, 10), ("10-25", 10, 25), ("25-100", 25, 100), ("100 ขึ้นไป", 100, math.inf))
REASONS = {"stop": "stop", "ema": "EMA", "stop_gap": "เปิดข้าม stop"}


def variants(sel: dict) -> list[dict]:
    """ทุกแบบที่ทดสอบ ไม่ซ้ำ ตามลำดับที่ทดสอบ"""
    out = {}
    for r in sel["stage1"] + [q for st in sel["stage2"] for q in st["rows"]]:
        out.setdefault(r["rule"], r)
    return list(out.values())


def price_bucket(t: dict) -> str:
    return next(name for name, lo, hi in PRICE_BUCKETS if lo <= t["fill"] < hi)


def half_year(meta: dict, t: dict) -> str:
    d = meta["cal"][t["entry_d"]]
    return f"{d[:4]} ครึ่ง{'แรก' if int(d[5:7]) <= 6 else 'หลัง'}"


def _mean(ts: list[dict], key: str) -> float | None:
    return float(np.mean([t[key] for t in ts])) if ts else None


def _matrix(rows: list[dict], cols: list[str], key_fn, field: str = "net") -> list[str]:
    """แถว = แบบ · ช่อง = ค่าเฉลี่ย (จำนวนไม้)"""
    out = ["| แบบ | " + " | ".join(cols) + " |", "|---|" + "---:|" * len(cols)]
    for r in rows:
        g = defaultdict(list)
        for t in r["used"]:
            g[key_fn(t)].append(t)
        out.append(f"| {r['rule'].name} | " + " | ".join(
            f"{_p(_mean(g[c], field))} ({len(g[c])})" if g[c] else "–" for c in cols) + " |")
    return out


def diagnostics_section(meta: dict, sel: dict, diag: dict) -> list[str]:
    rows = variants(sel)
    out = ["## ตารางวินิจฉัย (ช่วงเลือกกฎ 70% แรกเท่านั้น ไม่ได้ใช้เลือกกฎ)", "",
           "ชื่อแบบเรียงเป็น จุดเข้า+stop+วิธีออก+ตลาด+กลุ่ม+ADR · ตัวเลขในวงเล็บ = จำนวนไม้ "
           "· ช่องที่มีไม่กี่ไม้เชื่อถือได้น้อย", "",
           "### ก่อนและหลังหักต้นทุน", "",
           "ก่อนหัก = ไม่คิดค่าคอมและ slippage โดยใช้ไม้ชุดเดียวกันและขายวันเดียวกัน", "",
           "| แบบ | ไม้ | เฉลี่ยก่อนหัก | เฉลี่ยหลังหัก | ต้นทุนเฉลี่ยต่อไม้ |", "|---|---:|---:|---:|---:|"]
    for r in rows:
        g, n = _mean(r["used"], "gross"), _mean(r["used"], "net")
        out.append(f"| {r['rule'].name} | {len(r['used'])} | {_p(g)} | {_p(n)} | "
                   f"{'–' if g is None else f'{g - n:.2f}%'} |")
    cols = [b[0] for b in PRICE_BUCKETS]
    out += ["", "### แยกตามราคาหุ้นที่ซื้อ (บาท ราคาปรับปันผล)", "", "เฉลี่ยหลังหักต้นทุน", "",
            *_matrix(rows, cols, price_bucket), "", "เฉลี่ยก่อนหักต้นทุน", "",
            *_matrix(rows, cols, price_bucket, "gross"), "",
            "### แยกตามเหตุผลที่ออก (เฉลี่ยหลังหักต้นทุน)", "",
            "EMA = ขายราคาเปิดหลังปิดใต้เส้น แม้วันนั้นจะเปิดต่ำกว่า stop ด้วยก็นับเป็น EMA", "",
            *_matrix(rows, list(REASONS.values()), lambda t: REASONS[t["reason"]]), "",
            "### A2 และ A3: วันสัญญาณปิดต่ำกว่าหรือเหนือ EMA9 (เฉลี่ยหลังหักต้นทุน)", "",
            *_matrix([r for r in rows if r["rule"].entry != "A1"], ["ปิดต่ำกว่า EMA9", "ปิดเหนือ EMA9"],
                     lambda t: "ปิดต่ำกว่า EMA9" if t["sig_below_ema9"] else "ปิดเหนือ EMA9"), "",
            "### แยกรายครึ่งปีตามวันที่ซื้อ (เฉลี่ยหลังหักต้นทุน)", "",
            f"ช่วงเลือกกฎเริ่ม {meta['cal'][meta['start']]} และจบ {meta['cal'][meta['split'] - 1]} "
            "ครึ่งปีแรกสุดและท้ายสุดจึงไม่เต็ม", "",
            *_matrix(rows, list(dict.fromkeys(half_year(meta, t) for t in sorted(
                (t for r in rows for t in r["used"]), key=lambda t: t["entry_d"]))),
                     lambda t: half_year(meta, t)), "",
            "### เทียบกับการซื้อ Top 30 ในวันเดียวกันโดยไม่ดู setup (9 แบบ)", "",
            "| แบบ | ไม้ของกฎ | กฎ เฉลี่ยหลังหัก | ไม้ของ Top 30 | Top 30 เฉลี่ยหลังหัก | กฎดีกว่า Top 30 | "
            "Top 30 เฉลี่ยก่อนหัก | Top 30 win rate |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in sel["stage1"]:
        c, a = diag["control"][r["rule"]], r["stats"]["avg"]
        s = stats(c)
        gap = "–" if a is None or s["avg"] is None else f"{a - s['avg']:+.2f}"
        win = "–" if s["win"] is None else f"{s['win']:.1f}%"
        out.append(f"| {r['rule'].entry}+{r['rule'].stop} | {r['stats']['n']} | {_p(a)} | {s['n']} | {_p(s['avg'])} | "
                   f"{gap} | {_p(_mean(c, 'gross'))} | {win} |")
    return out + [""]


def build_report(meta: dict, sel: dict, hold: dict | None, diag: dict | None = None) -> str:
    day = lambda i: meta["cal"][i]  # noqa: E731
    split, start, last = meta["split"], meta["start"], len(meta["cal"]) - 1
    w = sel["winner"]
    out = []
    if w is None:
        out += ["# ผลสรุป: ข้อมูลไม่พอ", "", "ไม่มีแบบไหนใน 9 แบบที่มีถึง 100 ไม้ในช่วงเลือกกฎ จึงไม่ได้เปิดดูช่วงตรวจ"]
    elif not w["stats"]["avg"] > 0:
        out += ["# ผลสรุป: ไม่ผ่านตั้งแต่ช่วงเลือกกฎ", "",
                f"กฎสุดท้ายหลังขั้นที่ 2 มีค่าเฉลี่ยหลังต้นทุน {_p(w['stats']['avg'])} ต่อไม้ใน 70% แรก ซึ่งไม่เป็นบวก "
                "จึงไม่เปิดดู 30% หลัง"]
    elif hold is None:
        out += ["# ยังไม่ได้เปิดดูช่วงตรวจ (โหมดเลือกกฎอย่างเดียว)"]
    else:
        v, v2 = hold["incl"]["verdict"], hold["excl"]["verdict"]
        out += [f"# ผลสรุป: {v}"]
        if v != v2:
            out += ["", f"> ⚠️ **คำเตือน: ผลเปลี่ยนตามวิธีนับไม้ที่ยังไม่ปิด** รวมไม้ที่ยังไม่ปิด = {v} · ไม่รวม = {v2} "
                        "คำตัดสินใช้แบบรวม แต่ควรถือว่าผลยังไม่แน่นอน"]
    out += ["", "งานวิจัยเท่านั้น ไม่ใช่คำแนะนำให้ซื้อขาย", ""]
    if w:
        out += ["**กฎที่ถูกเลือก** (ล็อกก่อนเปิดดูช่วงตรวจ): " + " · ".join(
            f"{c} {LABELS[c]}" for c in asdict(w["rule"]).values()), ""]

    out += ["## ข้อมูลที่ใช้", "", "| เรื่อง | ค่า |", "|---|---|",
            f"| ช่วงวันที่ทดสอบ | {day(start)} ถึง {day(last)} |",
            f"| จำนวนวันทำการ | {last - start + 1} วัน (เลือกกฎ {split - start} · ตรวจ {last - split + 1}) |",
            f"| เส้นแบ่ง | {day(split)} เป็นวันแรกของช่วงตรวจ 30% หลัง |",
            f"| จำนวนหุ้น | {meta['n_stocks']} ตัว (ไม่รวมกองทุนและ REIT) |",
            f"| หุ้นที่เคยติด Top 30 | {meta['n_leaders']} ตัว |",
            f"| ต้นทุน | ค่าคอมไปกลับ {meta['cost']:g}% และ slippage {SLIP_TICKS} tick ทั้งตอนซื้อและขาย |",
            f"| สร้างเมื่อ | {meta['now']} |", ""]

    if hold:
        inc, exc = hold["incl"], hold["excl"]
        mark = {True: "✅ ผ่าน", False: "❌ ไม่ผ่าน", None: "– ไม่เกี่ยว"}
        out += [f"## ผลตรวจ 30% หลัง ({day(split)} ถึง {day(last)})", "",
                f"ไม้ที่ยังไม่ปิดเมื่อข้อมูลหมด: กฎ {inc['stats']['rule']['n_open']} ไม้ · ตัวเทียบ "
                f"{inc['stats']['control']['n_open']} ไม้", "",
                "| เกณฑ์ | รวมไม้ที่ยังไม่ปิด (ใช้ตัดสิน) | ค่า | ไม่รวม | ค่า |", "|---|---|---|---|---|"]
        for (name, ok, val), (_, ok2, val2) in zip(inc["checks"], exc["checks"]):
            out.append(f"| {name} | {mark[ok]} | {val} | {mark[ok2]} | {val2} |")
        out += [f"| **สรุป** | **{inc['verdict']}** | | **{exc['verdict']}** | |", ""]
        names = {"rule": "กฎที่เลือก", "control": "ตัวเทียบ Top 30", "a3": "กฎเดียวกันแต่ซื้อแบบ A3"}
        out += list(HEAD)
        for key, tag in (("incl", "รวมไม้ที่ยังไม่ปิด"), ("excl", "ไม่รวม")):
            out += [_row(f"{names[k]} ({tag})", s) for k, s in hold[key]["stats"].items()]
        out.append("")

    out += [f"## ขั้นที่ 1: จุดเข้า × stop (ช่วงเลือกกฎ {day(start)} ถึง {day(split - 1)})", "",
            "ใช้วิธีออก C1 ไม่กรองตลาด ไม่กรองกลุ่ม ADR ≥ 3% · แบบที่มีไม่ถึง 100 ไม้เลือกไม่ได้", "", *HEAD]
    s1w = sel["stage1_winner"]
    for r in sel["stage1"]:
        ru = r["rule"]
        star = " ⭐" if s1w and ru == s1w["rule"] else (" (ไม่ถึง 100 ไม้)" if r["stats"]["n"] < MIN_TRADES else "")
        out.append(_row(f"{ru.entry}+{ru.stop}{star}", r["stats"]))
    out += ["", *[f"- {k}: {v}" for k, v in {**ENTRIES, **STOPS}.items()], ""]
    if sel["stage2"]:
        out += ["## ขั้นที่ 2: ทดสอบต่อทีละข้อ (ช่วงเลือกกฎ)", "", "⭐ = ชนะและใช้ต่อในข้อถัดไป", ""]
        titles = {"exit": "วิธีออก", "market": "ตัวกรองตลาด", "group": "ตัวกรองกลุ่ม", "adr": "ADR ขั้นต่ำ"}
        for st in sel["stage2"]:
            out += [f"### {titles[st['field']]}", "", *HEAD]
            for r in st["rows"]:
                code = getattr(r["rule"], st["field"])
                star = " ⭐" if r["rule"] == st["winner"] else (
                    " (ไม่ถึง 100 ไม้)" if r["stats"]["n"] < MIN_TRADES else "")
                out.append(_row(f"{code} {LABELS[code]}{star}", r["stats"]))
            out.append("")

    if diag:
        out += diagnostics_section(meta, sel, diag)
    out += ["## แยก SET กับ mai (ดูประกอบเท่านั้น ไม่ได้ใช้เลือกกฎ)", "", "ช่วงเลือกกฎ", "", *HEAD]
    for r in variants(sel):
        out += [_row(f"{r['rule'].name} · {m}", s) for m, s in _by_market(r["used"]).items()]
    if hold:
        out += ["", "ช่วงตรวจ กฎที่เลือก (รวมไม้ที่ยังไม่ปิด)", "", *HEAD]
        out += [_row(m, s) for m, s in _by_market(hold["trades"]["rule"]).items()]

    out += ["", "## ไม้ที่ถือคร่อมเส้นแบ่ง", "",
            "ไม้ที่ซื้อก่อนเส้นแบ่งแต่ยังไม่ขายก่อนเส้นแบ่ง ไม่ถูกใช้ทั้งในการเลือกกฎและการตรวจ: " + " · ".join(
                f"{r['rule'].entry}+{r['rule'].stop} {r['straddle']}" for r in sel["stage1"]), "",
            "## วิธีอ่านตัวเลข", "",
            "- เฉลี่ย = กำไรหรือขาดทุนเฉลี่ยต่อไม้ หลังหักต้นทุนแล้ว",
            "- R เฉลี่ย = กำไรเทียบกับเงินที่ยอมเสี่ยงต่อไม้ เช่น 0.5 คือได้ครึ่งหนึ่งของที่ยอมเสี่ยง",
            "- profit factor = กำไรรวมหารด้วยขาดทุนรวม มากกว่า 1 คือกำไร",
            "- วันถือ = จำนวนวันทำการจากวันซื้อถึงวันขาย (ขายวันเดียวกับที่ซื้อ = 0)", "",
            "## วิธีคิดที่ใช้", "", *[f"- {a}" for a in ASSUMPTIONS], "",
            "## ข้อจำกัด", "",
            "- หุ้นที่ถูกเพิกถอนหรือหยุดซื้อขายนานอาจไม่อยู่ในข้อมูล ผลจึงอาจดูดีกว่าความจริง",
            "- ราคาเป็นราคาปรับปันผล จึงไม่ตรงช่องราคาจริงพอดี และระยะ tick กับตัวกรองราคา 2 บาทของวันเก่าเป็นค่าประมาณ",
            "- กราฟรายวันไม่รู้ว่าราคาแตะอะไรก่อนในวันเดียวกัน จึงคิดแบบระวังไว้ก่อน",
            "- A2 สมมติว่าซื้อได้ที่ราคาปิด ทั้งที่ต้องรู้ราคาปิดก่อนจึงรู้ว่ามีสัญญาณ จึงมีเกณฑ์ข้อ 6 ไว้ตรวจ",
            "- subsector และรายชื่อกองทุนเป็นข้อมูลปัจจุบัน ไม่ใช่ของวันนั้น",
            "- ถ้ารันใหม่ด้วยข้อมูลวันหลังๆ เส้นแบ่งจะเลื่อน ช่วงตรวจที่เคยเห็นแล้วไม่ถือเป็นการตรวจใหม่ "
            f"ถ้าต้องการผลชุดเดิมให้ใส่วันสุดท้ายเป็น {day(last)}", ""]
    return "\n".join(out)


CSV_FIELDS = ["period", "role", "rule", "used_in_stats", "symbol", "market", "signal_date", "entry_date", "exit_date",
              "buy_price", "stop_price", "sell_price", "stop_pct", "gross_pct", "net_pct", "r_multiple", "days_held", "exit_reason",
              "partial_3r", "stopped_first_day",
              "still_open", "signal_close_below_ema9"]


def csv_rows(meta: dict, sel: dict, hold: dict | None):
    def row(period, role, rule, used, t):
        d = meta["cal"]
        return [period, role, rule.name, int(used), t["symbol"], t["market"], d[t["signal_d"]], d[t["entry_d"]],
                d[t["exit_d"]], round(t["buy"], 4), round(t["stop"], 4), round(t["sell"], 4), round(t["stop_pct"], 3),
                round(t["gross"], 4), round(t["net"], 4), round(t["r"], 4), t["days"], t["reason"], int(t["partial"]),
                int(t["first_day_stop"]), int(t["open"]), int(t["sig_below_ema9"])]
    for r in variants(sel):
        for t in r["trades"]:
            yield row("select70", "rule", r["rule"], not t["open"], t)
    if hold:
        rule = sel["winner"]["rule"]
        for role, ts in hold["trades"].items():
            for t in ts:
                yield row("check30", role, replace(rule, entry="A3") if role == "a3" else rule, True, t)


# ─────────────────────────────────────────────────────────── run
def split_index(start: int, n: int) -> int:
    """วันแรกของ 30% หลัง"""
    return start + int((n - start) * SELECT_FRAC)


def load_panel(history_dir: Path, set_index_file: Path, date_to: str | None = None, log=print) -> Panel:
    funds = load_fund_tickers()
    t2s = L.load_sector_map()
    if not funds or not t2s:
        raise SystemExit("ไม่พบ sector_map.json จึงตัดกองทุนและนับกลุ่มไม่ได้ — หยุดรัน")
    inp = B.load_inputs(history_dir, set_index_file, funds)
    set_df, frames, closes = inp["set_df"], inp["frames"], inp["closes"]
    if date_to:
        set_df = set_df[set_df.index <= date_to]
        frames = {t: f[f.index <= date_to] for t, f in frames.items()}
        closes = {t: s[s.index <= date_to] for t, s in closes.items()}
    # วันท้ายที่มีแต่ดัชนี ไม่มีราคาหุ้น ไม่นับเป็นวันทำการของการทดสอบ
    lasts = pd.Series([f.index[-1] for f in frames.values() if len(f)])
    set_df = set_df[set_df.index <= lasts.mode().iloc[-1]]
    if len(set_df) <= RS_WARMUP + 10:
        raise SystemExit(f"ข้อมูลมีแค่ {len(set_df)} วัน ไม่พอคำนวณ RS Rating")
    cal = list(set_df.index)
    log(f"  หุ้น {len(frames)} ตัว · คำนวณ RS Rating ย้อนหลัง {len(cal) - RS_WARMUP} วัน...")
    rsr = R.rs_rating_history(closes, funds, cal[RS_WARMUP:])
    return Panel(set_df, frames, rsr, t2s, RS_WARMUP)


def run(panel: Panel, out_dir: Path, cost: float = DEFAULT_COST_PCT, want_open: bool = False, log=print) -> dict:
    split = split_index(panel.start, len(panel.cal))
    meta = {"cal": [d.strftime("%Y-%m-%d") for d in panel.cal], "start": panel.start, "split": split, "cost": cost,
            "n_stocks": len(panel.x), "now": datetime.now(R.BKK).isoformat(timespec="seconds"),
            "n_leaders": len({t for days in panel.leaders["F1"] for t, _ in days})}
    out_dir.mkdir(parents=True, exist_ok=True)
    sel = select_rule(panel, split, cost, log)
    w, hold = sel["winner"], None
    status = holdout_status(w, want_open)
    if w:
        lock = {"locked_at": datetime.now(R.BKK).isoformat(timespec="seconds"), "rule": asdict(w["rule"]),
                "selected_from": [meta["cal"][panel.start], meta["cal"][split - 1]],
                "check_from": meta["cal"][split], "data_to": meta["cal"][-1], "cost_pct": cost, "holdout_status": status,
                "selection_stats": {k: v for k, v in w["stats"].items() if k != "pf"}}
        (out_dir / LOCK_FILE).write_text(json.dumps(lock, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"  🔒 ล็อกกฎ {w['rule'].name}")
        if status == "open":
            hold = open_holdout(panel, w["rule"], split, cost)
    (out_dir / REPORT_FILE).write_text(build_report(meta, sel, hold, diagnose(panel, sel, split, cost)), encoding="utf-8")
    with open(out_dir / TRADES_FILE, "w", encoding="utf-8-sig", newline="") as fh:
        wr = csv.writer(fh)
        wr.writerow(CSV_FIELDS)
        wr.writerows(csv_rows(meta, sel, hold))
    return {"meta": meta, "sel": sel, "hold": hold, "status": status}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="วิจัยกฎ Martin Luk v2 กับหุ้นไทย")
    ap.add_argument("--history-dir", type=Path, default=HISTORY_DIR)
    ap.add_argument("--set-index", type=Path, default=None, help="default <history-dir>/SET_INDEX.csv")
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    ap.add_argument("--cost-pct", type=float, default=DEFAULT_COST_PCT, help="ค่าคอมรวมภาษีไปกลับ (%%)")
    ap.add_argument("--to", dest="date_to", default=None, help="วันสุดท้าย YYYY-MM-DD")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--select-only", action="store_true", help="เลือกกฎอย่างเดียว ไม่เปิดดู 30%% หลัง (ค่าเริ่มต้น)")
    g.add_argument("--open-holdout", action="store_true",
                   help="เปิดดู 30%% หลัง · ทำได้เฉพาะเมื่อกฎที่ล็อกมีค่าเฉลี่ยหลังต้นทุนใน 70%% แรกเป็นบวก")
    a = ap.parse_args(argv)
    t0 = time.time()
    print("🔬 [Luk v2] เริ่มทดสอบ...")
    panel = load_panel(a.history_dir, a.set_index or a.history_dir / "SET_INDEX.csv", a.date_to)
    res = run(panel, a.out_dir, a.cost_pct, a.open_holdout)
    if res["hold"]:
        print(f"  ผลสรุป: {res['hold']['incl']['verdict']}")
    else:
        print("  ไม่ได้เปิดดู 30% หลัง: " + {"no_rule": "ไม่มีแบบที่ถึง 100 ไม้", "not_requested": "ไม่ได้สั่ง --open-holdout",
              "failed_selection": "ไม่ผ่านตั้งแต่ช่วงเลือกกฎ"}[res["status"]])
    print(f"✅ [Luk v2] {a.out_dir} · {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
