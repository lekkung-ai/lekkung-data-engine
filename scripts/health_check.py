"""
health_check.py — ตรวจสุขภาพข้อมูลท้าย pipeline (daily-scan.yml step "Data health check")

อ่านไฟล์ที่ push ขึ้น stockdesk แล้ว (git show <rev>:<path> ใน stockdesk repo — ไม่แตะ
working tree) + SET_INDEX.csv / ไฟล์หุ้นใน HISTORY_DIR ของ data_engine แล้ว print ตาราง
ผลทุกข้อ · exit 1 เมื่อมีข้อใดไม่ผ่าน (job แดง) · exit 0 เมื่อผ่านทุกข้อ · สถานะ WARN = เตือนอย่างเดียว
(print + ::warning:: แต่ไม่ทำให้ exit 1)

วันอ้างอิง = วันที่ล่าสุดที่มี Volume > 0 ที่มากที่สุดในไฟล์หุ้น (last_traded_date ตัวเดียวกับ
ตัวกรองไฟล์ค้าง find_stale_files) — ไม่ใช้วันนี้ เพราะ CI รันวันหยุดด้วย

  H1  SET_INDEX.csv: วันสุดท้าย = วันอ้างอิง
  H2  breadth.json: set_index วันสุดท้าย = วันอ้างอิง · volume แถวสุดท้าย > 0
  H3  sector_rs.json / sector_flow.json: generated_at เป็นของ run นี้ (>= --run-start =
      RUN_START จาก step "Record run start")
      · sector_flow.as_of = วันอ้างอิง · sector_flow.benchmark = "SET_INDEX"
      · ถ้า benchmark = "SET_INDEX" วันสุดท้ายของ SET_INDEX.csv ต้อง = sector_flow.as_of
  H4  combined.json: ไม่มี ticker ใน NON_STOCK_FILES · จำนวนแถวต่างจาก commit data ก่อนหน้า
      (commit ก่อนหน้าที่แก้ combined.json) ไม่เกิน ±5%
  H5  ทุก JSON ที่ copy ไป stockdesk รอบนี้: ไม่มี NaN / Infinity
  H6  JSON ที่ copy ไป stockdesk รอบนี้: generated_at ไม่เก่ากว่าวันอ้างอิงเกิน 2 วันทำการ
  H7  (WARN) ticker ใน combined.json ที่ไม่อยู่ใน sector_map.json (ticker_to_sector) — หน้าเว็บ
      ที่อิง sector (heatmap / Sector Map / S50F) จะไม่เห็นหุ้นตัวนั้น · print รายชื่อ
  H8  กองทุน/REIT: combined.json มีแถว Is_Fund = true มากกว่า 0 (ไม่มี = load_fund_tickers หา
      sector_map ไม่เจอ) · และไม่มีกองทุนใน JSON ของ scanner หุ้น (FUND_FREE_SCANS) —
      กองทุน = Is_Fund ใน combined.json ∪ subsector FUND_SUBSECTOR ใน sector_map.json
  H9  public/data/news_flags.json (ป้ายข่าวบนหน้า scan · เขียนโดย stockdesk news-fetch.yml):
      มีไฟล์ · generated_at ไม่เก่ากว่าวันอ้างอิงเกิน NEWS_FLAGS_MAX_BUSINESS_DAYS วันทำการ
  H10 data/scans/macro_commodities.json (หน้า /macro): ราคาล่าสุด (latest.date) ของแต่ละตัวแปร
      ไม่เก่ากว่าวันอ้างอิงเกิน MACRO_MAX_BUSINESS_DAYS วันทำการ · ตัวที่เก่ากว่า → FAIL พร้อมรายชื่อ
      (fetch_macro ใช้ค่าล่าสุดที่ดีแทนเมื่อดึงไม่ได้ → ไฟล์สดแต่ราคาค้างได้ ข้อนี้จับรายตัว)
  H11 (WARN) วันข้อมูลหาย (ตลาดเปิดแต่ Yahoo ส่งแถวสำเนา Volume 0 มาแทนข้อมูลจริงของหุ้นจำนวนมาก ·
      2_download_history ตัดแถวสำเนาทิ้งแล้วเขียน data/results/missing_data_days.json): มีวันข้อมูลหาย
      ภายใน MISSING_DATA_RECENT_BUSINESS_DAYS วันทำการก่อนวันอ้างอิง → WARN พร้อมรายชื่อวัน · วันที่เก่ากว่า
      (Yahoo ส่งช่วงปี 2024 มาทุกรอบ) แสดงเป็นจำนวนเท่านั้น · ไม่มีไฟล์ → WARN
  H12 public/data/history/index.json (หน้า Big Lot เลือกวันของกราฟ 15 วันจากไฟล์นี้ · stockdesk
      scripts/build_history_index.py สร้างจากโฟลเดอร์ท้าย save_biglot.py): รายการวัน = ชุดโฟลเดอร์
      public/data/history/<วัน>/ ที่มี biglot.json พอดี (วันล่าสุดใน index = โฟลเดอร์ล่าสุด; ค้าง/ขาด/เกิน → FAIL
      พร้อมรายชื่อวัน) · (WARN) โฟลเดอร์ Big Lot ล่าสุดเก่ากว่าวันอ้างอิงเกิน BIGLOT_MAX_BUSINESS_DAYS วันทำการ (นับจากแท่ง SET_INDEX.csv จึงไม่นับวันหยุดพิเศษ)
      (ต้นทาง RYT9 ไม่ออก / save_biglot.py ไม่ได้เซฟ — คนละเรื่องกับ index ค้าง)
  H13 (WARN) งบค้างในผลสแกนที่ใช้ growth (GROWTH_SCANS: lekkung.json / oneil.json): ทุกแถวที่มีค่า
      NetProfit_Growth_QoQY / Revenue_Growth_YoY / Profit_Growth_YoY ต้องมีงวด (Growth_Quarter_End /
      Rev_Growth_Period_End / Profit_Growth_Period_End) ที่ยังเป็นงวดล่าสุดที่ควรมี ณ วันอ้างอิง
      (tools/core/growth_period: เส้นตาย SET 45/60 วัน + ผ่อน 7 วัน) · งวดค้าง / ไม่มีงวด → WARN พร้อมรายชื่อ
      (2_download_history ตัดค่างวดค้างเป็น null แล้ว จึงไม่ควรเกิด — เกิด = ตัวกันหลุดหรือไฟล์รุ่นเก่า)

  H14 ราคาหุ้นค้าง (Yahoo แหล่งเดียว · data/meta/price_freshness.json จาก 2_download_history · tools/core/price_freshness.py):
      ตัวที่ดึงสดไม่ได้แล้วใช้ไฟล์ราคาเก่าแทน ≤ 1% ของหุ้น = PASS · 1–2% = WARN · > 2% หรือ yahoo_outage_suspected = FAIL
      (ตัวที่ถูกตัดประจำไม่นับ) · ไม่มีไฟล์ = WARN (รอบแรกหลัง deploy) · วันตลาดไม่เปิด FAIL ลดเป็น WARN (ไม่มีอะไรถูก push)
      · วัน NON_TRADING_DAY ตรงวันจันทร์–ศุกร์ที่ไม่อยู่ในรายการวันหยุด SET (tools/core/set_holidays.py) → WARN เพิ่ม 1 แถว
      "อาจเป็นแหล่งข้อมูลล่ม ไม่ใช่วันหยุด" (run_all.py แยกไม่ออกเมื่อ Yahoo + TradingView ล่มพร้อมกัน)
  H15 (WARN) รายงาน ก.ล.ต. 59-2 / 246-2 (stockdesk data/history/<วัน>/r59.json, r246.json จาก save_sec_from_news.py
      ใน news-fetch.yml · ข้อมูลของวัน D มาเช้าวันทำการถัดไป): วันล่าสุดที่มีรายการจริงเก่ากว่าวันที่ควรมี
      (sec_due_date) เกิน SEC_MAX_TRADING_DAYS วันทำการ (นับด้วย tools/core/set_holidays.py)
      → WARN พร้อมวันล่าสุดที่ดึงสำเร็จ (ไม่มีไฟล์ = ดึงไม่สำเร็จ · rows: [] + fetched_ok = ดึงได้แต่ไม่มีรายการ)
      (2026-11-11..12-03 ก.ล.ต. ตอบ 403 ทุกรอบ แต่ job เขียว 17 วันทำการ — tools/core/sec_freshness.py)
  H16 (WARN) รูกลางไฟล์ราคาหุ้นรายตัว (data/results/price_gaps.json จาก 2_download_history · tools/core/price_gaps.py):
      หุ้นที่ Yahoo ขาดวันที่ TradingView มีการซื้อขายจริง (yahoo_missing) หรืออยู่ในรายชื่อบังคับ แต่เติมจาก
      TradingView ไม่สำเร็จ · หุ้นที่ยังไม่ได้เช็ค TradingView (unchecked) · จำนวนที่ต้องดึงเกิน cap (over_cap = น่าจะเป็น
      ปัญหาระบบ ไม่ดึงทีละตัว) · วันข้อมูลหายทั้งตลาด (ไม่มีแถว) ภายใน MISSING_DATA_RECENT_BUSINESS_DAYS วันทำการ
      → WARN พร้อมรายชื่อ · no_trading (TradingView ก็ไม่มีแท่ง = ไม่ได้ซื้อขาย) ไม่เตือน · ไม่มีไฟล์ = WARN
      · Yahoo หยุดส่ง (แท่งล่าสุดไม่สด แต่ยังจดทะเบียน): เติมไม่สำเร็จ / ไม่ได้ส่องเพราะเพดานเต็ม → WARN
      · suspended_or_delisted (TradingView ก็ไม่มีแท่งใหม่ / ไม่รู้จักสัญลักษณ์) ลงชื่อ ไม่เตือน
  H17 (WARN) รายการวันหยุด SET 2 ชุดต้องตรงกัน: tools/core/set_holidays.py (_HOLIDAYS + SPECIAL) กับ stockdesk
      lib/setHolidays.ts (HOLIDAYS + SPECIAL · อ่านเป็นข้อความ ไม่รัน node) → ต่างกัน = WARN บอกวันที่ขาด/เกินใน .ts
      · อ่าน/แยกไฟล์ .ts ไม่ได้ = WARN บอกเหตุ (ไม่ทำให้ job แดง)
  H18 (WARN) หุ้นใน universe รอบนี้ (data/results/active_symbols.csv) ที่ยังซื้อขายบน TradingView (Source tv / grace)
      และอยู่ใน sector_map.json แต่ไม่อยู่ใน combined.json → WARN พร้อมรายชื่อ + ขั้นที่หลุด (ดาวน์โหลด Yahoo ไม่ได้และไม่มี
      ไฟล์เดิม · ไฟล์ราคาค้าง · ประวัติสั้น · ไม่ทราบ) · แสดงรายชื่อแต่ไม่เตือน: ไม่อยู่ใน sector_map (VAYU1 / HAPPY26 ฯลฯ
      ที่ตัดประจำ) และมาจาก sector_map อย่างเดียว (ไม่อยู่ใน TradingView = พัก / ไม่มีการซื้อขาย) · กองทุน/REIT
      (is_fund_ticker) ไม่นับ · ข้ามวันตลาดไม่เปิด · ไม่มีไฟล์ = WARN
      (2026-12-11..17: CLV (เดิม KOOL) หายจากทุกสแกน 5 รอบโดยไม่มีข้อไหนเตือน — Yahoo ยังไม่ย้ายประวัติมาชื่อใหม่ ·
      แก้ด้วย data/scans/ticker_renames.json + tools/core/ticker_renames.py)
  H19 สูตร RS มาจาก lekkung-core (packages/core): data/meta/core_status.json (step "Install lekkung-core" เขียน
      core_install · 3_calculate_rs.py เติม rs_impl) · ติดตั้งไม่สำเร็จ หรือ rs_impl = legacy (ใช้สูตรสำรอง
      tools/core/_rs_score_legacy.py) → FAIL ข้อความชัด (ตัวเลข RS ยังเท่าเดิม แต่ต้องแก้ก่อนลบสูตรสำรอง)
      · ไม่มีไฟล์ = FAIL · วันตลาดไม่เปิด (3_calculate_rs ไม่ได้รัน) ตรวจแค่ core_install

วันที่ตลาดไม่เปิด (--non-trading-day = run_all.py ข้ามทั้งรอบ "NON_TRADING_DAY"): ไม่มีอะไรถูก
copy / push ในรอบนั้น → ข้อที่เทียบกับ "run นี้" (H3 generated_at ของ run นี้, H4 combined.json เทียบ
commit ก่อนหน้า, H5/H6 JSON ที่ copy รอบนี้) และ H10 ถูกข้าม · H4: stockdesk_repo เป็น shallow checkout
(depth 1) → วันที่ไม่มี commit ของ run นี้ git log เห็น combined.json แค่ 1 commit จึงหา "ตัวก่อนหน้า" ไม่ได้ · ข้ออื่นตรวจตามปกติกับไฟล์บน origin (ซึ่งยังเป็นของวันทำการล่าสุด = วันอ้างอิง)
· ยกเว้น 1 ไฟล์: วันหยุด SET ที่เป็นวันธรรมดา step "Macro on a weekday SET holiday" push macro_commodities.json

"JSON ที่ copy ไป stockdesk รอบนี้" = ชื่อไฟล์ *.json ใน --output-dir (data/results/output
ของ runner ซึ่งสดทุก run เพราะ gitignore) — ตรงกับ step "Copy JSON to stockdesk"

Usage:
    python scripts/health_check.py --run-start "$RUN_START"   # CI: path default ตาม workspace ของ runner
    python scripts/health_check.py --stockdesk-repo ../stockdesk --rev origin/main \\
        --history-dir data/history --output-dir <dir> --run-start 2026-09-29T21:00:00+07:00
"""

import argparse
import json
import math
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
from config import CORE_STATUS_FILE, HISTORY_DIR, PRICE_FRESHNESS_FILE, RESULTS_DIR  # noqa: E402
from tools.core import price_freshness, price_gaps  # noqa: E402
from tools.core.set_holidays import SPECIAL as SET_SPECIAL, _HOLIDAYS as SET_HOLIDAYS, non_trading_warning  # noqa: E402
from tools.core.sec_freshness import SEC_MAX_TRADING_DAYS, has_real_rows, sec_due_date, sec_status  # noqa: E402
from tools.core.growth_period import (annual_is_fresh, fy_end_month, quarter_is_fresh, short_fy,  # noqa: E402
                                      short_quarter)
from tools.core.trading_calendar import index_dates, last_csv_date, reference_date  # noqa: E402
from tools.scanner.utils import NON_STOCK_FILES, is_fund_ticker  # noqa: E402

BANGKOK_TZ = timezone(timedelta(hours=7))
SCANS = "data/scans"

# H4 — จำนวนแถว combined.json เทียบ commit data ก่อนหน้า (ตามสเปก) · ย้อนหลัง 40 commit
# (2026-08-21 → 2026-09-29) เปลี่ยนต่อรอบสูงสุด ~2% (875 → 858)
COMBINED_MAX_ROW_CHANGE = 0.05
# H6 — เกินกี่วันทำการ (จันทร์–ศุกร์) จากวันอ้างอิงถือว่าค้าง
STALE_MAX_BUSINESS_DAYS = 2
# H6 — ไฟล์ที่ตั้งใจให้อัปเดตไม่ทุกวัน → ไม่ตรวจความสด (ยังตรวจ H5)
# ว่างอยู่: universe_changes.json อัปเดตแค่วันจันทร์ (หรือ force) แต่ check_universe.py เขียนลง
# data/results/output เฉพาะรอบที่รันเท่านั้น → รอบที่มันถูก copy มันสดเสมอ ไม่ต้องยกเว้น
H6_ALLOWLIST: Dict[str, str] = {}
# H6 — ไฟล์ที่ไม่มี field generated_at → ใช้ field วันที่ของข้อมูลแทน
#   nvdr.json (convert_to_json.build_nvdr): มีแต่ latest_date = วันล่าสุดใน nvdr_history.csv
#   ปกติช้ากว่าวันอ้างอิง 1 วันทำการ (SET ออกข้อมูล NVDR ย้อนหลัง 1 วัน)
DATE_FIELD_FALLBACK = {"nvdr.json": "latest_date"}
# H6 — ไฟล์ scan ที่เป็น list เปล่า (lekkung.json ฯลฯ) ใช้เวลาใน manifest นี้ (key = ชื่อไฟล์ไม่รวม .json)
MANIFEST = "generated_at.json"

# H9 — ป้ายข่าวบนหน้า scan (stockdesk scripts/build_news_flags.py ใน news-fetch.yml)
NEWS_FLAGS = "public/data/news_flags.json"
NEWS_FLAGS_MAX_BUSINESS_DAYS = 1
# H10 — ราคาของตัวแปรบนหน้า /macro (tools/macro/fetch_macro.py)
MACRO_JSON = f"{SCANS}/macro_commodities.json"
MACRO_MAX_BUSINESS_DAYS = 2
# H10 — ตัวแปรที่ตามธรรมชาติอัปเดตไม่ทุกวัน → ไม่ตรวจ (symbol → เหตุผล)
# ว่างอยู่: ทั้ง 25 ตัวมีราคาทุกวันทำการ (series 180 วันถึง 2026-10-05 ขาดติดกันไม่เกิน 1 วันทำการ —
# วันหยุดของตลาดนั้น ๆ) · SICOM_RSS3 / SICOM_TSR20 / SHFE_RU (TradingView scanner) ใช้วันที่ของแท่งราคา
# (คอลัมน์ "time") ตั้งแต่ 2026-10-19 → ตรวจได้เหมือนตัวอื่น · นับวันทำการ จันทร์–ศุกร์ ไม่รู้วันหยุดของ
# ตลาดต้นทาง → วันหยุดยาวของจีน (ตรุษจีน / Golden Week ~5 วันทำการ) SHFE_RU จะ FAIL ช่วงนั้นแบบมีเสียง
MACRO_ALLOWLIST: Dict[str, str] = {}
# H11 — วันข้อมูลหาย (2_download_history.write_missing_data_days)
MISSING_DATA_JSON = RESULTS_DIR / "missing_data_days.json"
MISSING_DATA_RECENT_BUSINESS_DAYS = 20
# H16 — รูกลางไฟล์ราคาหุ้นรายตัว (2_download_history.scan_price_gaps)
PRICE_GAPS_JSON = RESULTS_DIR / "price_gaps.json"
# H12 — วัน Big Lot ที่หน้า /top-movers/biglot ใช้ (public/data/history/<วัน>/biglot.json + index.json)
HISTORY_INDEX = "public/data/history/index.json"
BIGLOT_FILE_RE = re.compile(r"^public/data/history/(\d{4}-\d{2}-\d{2})/biglot\.json$")
BIGLOT_MAX_BUSINESS_DAYS = 2
# H15 — รายงาน ก.ล.ต. ที่ save_sec_reports.py เก็บรายวันใน stockdesk data/history/<วัน>/
SEC_FILE_RE = re.compile(r"^data/history/(\d{4}-\d{2}-\d{2})/(r59|r246)\.json$")
# H8 — JSON ของ scanner หุ้น (เลือกหุ้นเข้าซื้อ) ที่ต้องไม่มีกองทุน/REIT · scanner ด้าน stage
# (market_stage / stage_all / weinstein) ยังมีกองทุนตามปกติ จึงไม่อยู่ในนี้
# H13 — scan ที่คัดหุ้นด้วยค่า growth · (คอลัมน์ค่า, คอลัมน์งวด, งบปี?)
GROWTH_SCANS = ("lekkung.json", "oneil.json")
GROWTH_PERIOD_COLS = (("NetProfit_Growth_QoQY", "Growth_Quarter_End", False),
                      ("Revenue_Growth_YoY", "Rev_Growth_Period_End", True),
                      ("Profit_Growth_YoY", "Profit_Growth_Period_End", True))
FUND_FREE_SCANS = ("sepa.json", "oliver_kell.json", "breakout.json", "ppbp.json", "lekkung.json", "oneil.json",
                   "lekkung_daytrade.json")


# ------------------------------------------------------------------ helpers
class Git:
    def __init__(self, repo: Path, rev: str):
        self.repo, self.rev = repo, rev

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True)

    def read(self, path: str, rev: Optional[str] = None) -> Optional[bytes]:
        r = self._run("show", f"{rev or self.rev}:{path}")
        return r.stdout if r.returncode == 0 else None

    def list_files(self, prefix: str) -> Optional[List[str]]:
        """paths of every file under prefix at rev (ls-tree: ไม่แตะ working tree · ใช้ได้กับ shallow checkout)"""
        r = self._run("ls-tree", "-r", "--name-only", self.rev, "--", prefix)
        return r.stdout.decode("utf-8").splitlines() if r.returncode == 0 else None

    def commits_touching(self, path: str, n: int) -> List[str]:
        r = self._run("log", "-n", str(n), "--format=%H", self.rev, "--", path)
        return r.stdout.decode().split() if r.returncode == 0 else []


def load_json(raw: bytes) -> Tuple[Any, List[str]]:
    """(ข้อมูล, รายการ NaN/Infinity ที่เจอ) — json ของ Python รับ NaN/Infinity/-Infinity โดย default
    ดักด้วย parse_constant แทนการ grep ข้อความ (กันเจอคำว่า NaN ใน string)"""
    found: List[str] = []

    def _const(tok: str) -> float:
        found.append(tok)
        return float("nan")

    return json.loads(raw.decode("utf-8"), parse_constant=_const), found


def to_bkk_date(ts: str) -> date:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BANGKOK_TZ)
    return dt.astimezone(BANGKOK_TZ).date()


def busdays(d: date, ref: date) -> int:
    return int(np.busday_count(d, ref))


# ------------------------------------------------------------------ checks
# ผลของแต่ละข้อ: True = PASS · False = FAIL (exit 1) · WARN = เตือน (ไม่ทำให้ exit 1)
WARN = "WARN"
Result = Tuple[str, str, Union[bool, str], str]  # (id, หัวข้อ, ผล, ค่าที่เจอ)


def check_h1(history_dir: Path, ref: date) -> List[Result]:
    last = last_csv_date(history_dir / "SET_INDEX.csv")
    return [("H1", "SET_INDEX.csv last date = ref", last == ref, f"last={last} ref={ref}")]


def check_h2(git: Git, ref: date) -> List[Result]:
    raw = git.read(f"{SCANS}/breadth.json")
    if raw is None:
        return [("H2", "breadth.json readable", False, "file not found")]
    rows = (load_json(raw)[0] or {}).get("set_index") or []
    if not rows:
        return [("H2", "breadth.json set_index non-empty", False, "set_index empty/missing")]
    last = rows[-1]
    return [
        ("H2", "breadth.set_index last date = ref", last.get("date") == ref.isoformat(),
         f"last={last.get('date')} ref={ref}"),
        ("H2", "breadth.set_index last volume > 0", (last.get("volume") or 0) > 0,
         f"volume={last.get('volume')}"),
    ]


def check_h3(git: Git, history_dir: Path, ref: date, run_start: datetime) -> List[Result]:
    out: List[Result] = []
    data: Dict[str, dict] = {}
    for name in ("sector_rs.json", "sector_flow.json"):
        raw = git.read(f"{SCANS}/{name}")
        data[name] = load_json(raw)[0] if raw is not None else {}
        ga = data[name].get("generated_at")
        try:
            ok = ga is not None and datetime.fromisoformat(ga) >= run_start
        except ValueError:
            ok = False
        out.append(("H3", f"{name} generated_at from this run", ok,
                    f"generated_at={ga} run_start={run_start.isoformat(timespec='seconds')}"))
    flow = data["sector_flow.json"]
    out.append(("H3", "sector_flow.as_of = ref", flow.get("as_of") == ref.isoformat(),
                f"as_of={flow.get('as_of')} ref={ref}"))
    out.append(("H3", "sector_flow.benchmark = SET_INDEX", flow.get("benchmark") == "SET_INDEX",
                f"benchmark={flow.get('benchmark')}"))
    # เทียบ SET_INDEX ได้เฉพาะเมื่อจบวันเดียวกับข้อมูลหุ้น (calculate_sector_flow.py ต้อง fallback ถ้าไม่ตรง)
    if flow.get("benchmark") == "SET_INDEX":
        idx_last = last_csv_date(history_dir / "SET_INDEX.csv")
        out.append(("H3", "SET_INDEX benchmark: SET_INDEX.csv last date = as_of",
                    idx_last is not None and idx_last.isoformat() == flow.get("as_of"),
                    f"SET_INDEX.csv last={idx_last} as_of={flow.get('as_of')}"))
    return out


def _combined_rows(raw: bytes) -> List[dict]:
    d = load_json(raw)[0]
    return d.get("data") or [] if isinstance(d, dict) else d


def check_h4(git: Git) -> List[Result]:
    path = f"{SCANS}/combined.json"
    raw = git.read(path)
    if raw is None:
        return [("H4", "combined.json readable", False, "file not found")]
    rows = _combined_rows(raw)
    banned = {Path(n).stem.upper() for n in NON_STOCK_FILES}
    hit = sorted({str(r.get("ticker")) for r in rows if str(r.get("ticker", "")).upper() in banned})
    out: List[Result] = [("H4", "combined.json has no NON_STOCK ticker", not hit,
                          f"found={hit or 'none'} (banned={sorted(banned)})")]

    # commit ล่าสุดที่แก้ combined.json = รอบนี้ · ตัวก่อนหน้า = commit data ก่อนหน้า
    # (CI checkout เป็น shallow: commit ขอบ shallow นับเป็น root จึงยังโผล่ใน log ถ้ามีไฟล์)
    commits = git.commits_touching(path, 2)
    if len(commits) < 2:
        out.append(("H4", "combined.json rows vs previous data commit", False,
                    f"previous version not found (commits touching file: {len(commits)})"))
        return out
    prev_raw = git.read(path, commits[1])
    prev_n = len(_combined_rows(prev_raw)) if prev_raw is not None else 0
    n = len(rows)
    change = (n - prev_n) / prev_n if prev_n else math.inf
    out.append(("H4", f"combined.json rows within ±{COMBINED_MAX_ROW_CHANGE:.0%} of previous",
                abs(change) <= COMBINED_MAX_ROW_CHANGE,
                f"now={n} prev={prev_n} ({commits[1][:7]}) change={change:+.2%}"))
    return out


def _file_date(name: str, d: Any, manifest: Optional[dict]) -> Tuple[Optional[date], str]:
    """(วันที่ของไฟล์ตามเวลา Bangkok, field ที่ใช้)"""
    if isinstance(d, dict) and d.get("generated_at"):
        return to_bkk_date(d["generated_at"]), "generated_at"
    if isinstance(d, dict) and name in DATE_FIELD_FALLBACK and d.get(DATE_FIELD_FALLBACK[name]):
        field = DATE_FIELD_FALLBACK[name]
        return date.fromisoformat(str(d[field])[:10]), field
    if name == MANIFEST and isinstance(d, dict) and d:
        return min(to_bkk_date(v) for v in d.values()), "min(values)"
    stem = name[: -len(".json")]
    if manifest and manifest.get(stem):
        return to_bkk_date(manifest[stem]), f"{MANIFEST}[{stem}]"
    return None, "no timestamp field"


def check_h5_h6(git: Git, names: List[str], ref: date) -> List[Result]:
    if not names:
        return [("H5", "JSON copied this run", False, "no *.json in --output-dir"),
                ("H6", "JSON copied this run", False, "no *.json in --output-dir")]
    parsed: Dict[str, Any] = {}
    bad_nan, unreadable = [], []
    for name in names:
        raw = git.read(f"{SCANS}/{name}")
        if raw is None:
            unreadable.append(name)
            continue
        try:
            parsed[name], consts = load_json(raw)
        except (ValueError, UnicodeDecodeError) as e:
            unreadable.append(f"{name}({e.__class__.__name__})")
            continue
        if consts:
            bad_nan.append(f"{name}({len(consts)}x {sorted(set(consts))})")
    out: List[Result] = [
        ("H5", f"no NaN/Infinity in {len(names)} copied JSON", not bad_nan and not unreadable,
         f"nan/inf={bad_nan or 'none'} unreadable={unreadable or 'none'}")
    ]

    manifest = parsed.get(MANIFEST)
    stale, notes = [], []
    for name in names:
        if name not in parsed:
            continue
        if name in H6_ALLOWLIST:
            notes.append(f"{name}(allowlist)")
            continue
        d, field = _file_date(name, parsed[name], manifest)
        if d is None:
            stale.append(f"{name}({field})")
        elif busdays(d, ref) > STALE_MAX_BUSINESS_DAYS:
            stale.append(f"{name}({field}={d}, {busdays(d, ref)} bdays)")
        elif field != "generated_at":
            notes.append(f"{name}({field}={d})")
    out.append(("H6", f"copied JSON not older than {STALE_MAX_BUSINESS_DAYS} business days vs ref",
                not stale and not unreadable,
                f"stale={stale or 'none'} · checked={len(parsed)} · non-generated_at={notes or 'none'}"))
    return out


def check_h7(git: Git) -> List[Result]:
    """WARN: ticker ใน combined.json ที่ไม่มีใน sector_map.json (เช่นหุ้นใหม่ / เปลี่ยนชื่อที่ยังไม่ได้จัดกลุ่ม)"""
    comb_raw, map_raw = git.read(f"{SCANS}/combined.json"), git.read(f"{SCANS}/sector_map.json")
    if comb_raw is None or map_raw is None:
        missing = [n for n, r in (("combined.json", comb_raw), ("sector_map.json", map_raw)) if r is None]
        return [("H7", "combined.json tickers all in sector_map", WARN, f"cannot check - not found: {missing}")]
    mapped = {str(t).upper() for t in (load_json(map_raw)[0] or {}).get("ticker_to_sector", {})}
    unmapped = sorted({str(r.get("ticker")) for r in _combined_rows(comb_raw)
                       if str(r.get("ticker", "")).upper() not in mapped})
    return [("H7", "combined.json tickers all in sector_map", WARN if unmapped else True,
             f"not in sector_map ({len(unmapped)}): {unmapped or 'none'}")]


def check_h8(git: Git) -> List[Result]:
    comb_raw = git.read(f"{SCANS}/combined.json")
    if comb_raw is None:
        return [("H8", "combined.json has Is_Fund = true rows", False, "combined.json not found")]
    rows = _combined_rows(comb_raw)
    flagged = {str(r.get("ticker")).upper() for r in rows if r.get("Is_Fund") is True}
    out: List[Result] = [("H8", "combined.json has Is_Fund = true rows", len(flagged) > 0,
                          f"Is_Fund=true: {len(flagged)} / {len(rows)} rows")]

    map_raw = git.read(f"{SCANS}/sector_map.json")
    t2s = (load_json(map_raw)[0] or {}).get("ticker_to_sector", {}) if map_raw is not None else {}
    funds = flagged | {str(t).upper() for t in t2s if is_fund_ticker(t, t2s)}
    hits, missing = [], []
    for name in FUND_FREE_SCANS:
        raw = git.read(f"{SCANS}/{name}")
        if raw is None:
            missing.append(name)
            continue
        d = load_json(raw)[0]
        recs = d.get("data") or [] if isinstance(d, dict) else d or []
        found = sorted({str(r.get("Ticker")) for r in recs if str(r.get("Ticker", "")).upper() in funds})
        if found:
            hits.append(f"{name}: {found}")
    out.append(("H8", "no fund/REIT in stock scanner JSON", not hits,
                f"found={hits or 'none'} · funds known={len(funds)} · "
                f"checked={len(FUND_FREE_SCANS) - len(missing)} · not found={missing or 'none'}"))
    return out


def check_h9(git: Git, ref: date) -> List[Result]:
    title = f"news_flags.json not older than {NEWS_FLAGS_MAX_BUSINESS_DAYS} business day vs ref"
    raw = git.read(NEWS_FLAGS)
    if raw is None:
        return [("H9", title, False, f"{NEWS_FLAGS} not found")]
    try:
        d = load_json(raw)[0]
        gen = to_bkk_date(d["generated_at"])
    except (ValueError, UnicodeDecodeError, KeyError, TypeError) as e:
        return [("H9", title, False, f"no readable generated_at ({e.__class__.__name__})")]
    age = busdays(gen, ref)
    return [("H9", title, age <= NEWS_FLAGS_MAX_BUSINESS_DAYS,
             f"generated_at={d['generated_at']} ({gen}, {age} bdays before ref {ref}) · "
             f"tickers={len(d.get('flags') or {})}")]


def check_h10(git: Git, ref: date) -> List[Result]:
    title = f"macro prices not older than {MACRO_MAX_BUSINESS_DAYS} business days vs ref"
    raw = git.read(MACRO_JSON)
    if raw is None:
        return [("H10", title, False, f"{MACRO_JSON} not found")]
    try:
        items = load_json(raw)[0]["commodities"]
    except (ValueError, UnicodeDecodeError, KeyError, TypeError) as e:
        return [("H10", title, False, f"no readable commodities ({e.__class__.__name__})")]
    stale, checked = [], 0
    for sym, item in items.items():
        if sym in MACRO_ALLOWLIST:
            continue
        checked += 1
        d = (item.get("latest") or {}).get("date")
        try:
            age = busdays(date.fromisoformat(str(d)[:10]), ref)
        except ValueError:
            stale.append(f"{sym} (no date)")
            continue
        if age > MACRO_MAX_BUSINESS_DAYS:
            stale.append(f"{sym} {d} ({age} bdays)")
    return [("H10", title, not stale,
             f"stale={stale or 'none'} · checked={checked}/{len(items)} · allowlist={sorted(MACRO_ALLOWLIST) or 'none'}")]


def check_h11(path: Path, ref: date) -> List[Result]:
    title = f"no missing-data day in the last {MISSING_DATA_RECENT_BUSINESS_DAYS} business days"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        days = [x for x in d.get("days") or [] if isinstance(x, dict) and x.get("date")]
    except (OSError, ValueError) as e:
        return [("H11", title, WARN, f"{path.name} not readable ({e.__class__.__name__}) - 2_download_history did not write it")]
    recent, older = [], 0
    for x in days:
        try:
            age = busdays(date.fromisoformat(str(x["date"])[:10]), ref)
        except ValueError:
            continue
        if 0 <= age <= MISSING_DATA_RECENT_BUSINESS_DAYS:
            recent.append(f"{x['date']} ({x.get('copy_rows')}/{x.get('rows')} copy rows dropped)")
        else:
            older += 1
    return [("H11", title, WARN if recent else True,
             f"recent={recent or 'none'} · older days in the 3y download={older} · "
             f"copy rows dropped this run={d.get('rows_dropped', '?')}")]


def stale_growth_rows(recs: List[dict], ref: date) -> List[str]:
    """แถวที่ใช้ค่า growth จากงวดค้าง / ไม่มีงวด → ["TFG NetProfit_Growth_QoQY Q1/26", ...]"""
    out = []
    for r in recs:
        fy = fy_end_month(r.get("Rev_Growth_Period_End"))
        for col, period_col, annual in GROWTH_PERIOD_COLS:
            v = r.get(col)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                continue
            p = r.get(period_col)
            fresh = annual_is_fresh(p, ref) if annual else quarter_is_fresh(p, ref, fy)
            if not fresh:
                out.append(f"{r.get('Ticker')} {col} {(short_fy if annual else short_quarter)(p) if p else 'no period'}")
    return out


def check_h13(git: Git, ref: date) -> List[Result]:
    title = "growth scans use the latest due quarter (no stale financials)"
    hits, missing, rows = [], [], 0
    for name in GROWTH_SCANS:
        raw = git.read(f"{SCANS}/{name}")
        if raw is None:
            missing.append(name)
            continue
        d = load_json(raw)[0]
        recs = (d.get("data") or [] if isinstance(d, dict) else d or [])
        rows += len(recs)
        hits += [f"{name.removesuffix('.json')}: {h}" for h in stale_growth_rows(recs, ref)]
    return [("H13", title, WARN if hits or missing else True,
             f"stale ({len(hits)}): {hits or 'none'} · rows checked={rows} · not found={missing or 'none'}")]


def check_h12(git: Git, history_dir: Path, ref: date) -> List[Result]:
    title = "history index.json = Big Lot folders (latest day + every day)"
    files = git.list_files("public/data/history/")
    folders = sorted({m.group(1) for f in files or [] if (m := BIGLOT_FILE_RE.match(f))})
    if not folders:
        return [("H12", title, False, "no public/data/history/<date>/biglot.json found at rev")]
    raw = git.read(HISTORY_INDEX)
    if raw is None:
        return [("H12", title, False, f"{HISTORY_INDEX} not found (folders latest={folders[-1]})")]
    try:
        idx = load_json(raw)[0]
        if not isinstance(idx, list) or not all(isinstance(x, str) for x in idx):
            raise TypeError("not a list of dates")
    except (ValueError, UnicodeDecodeError, TypeError) as e:
        return [("H12", title, False, f"{HISTORY_INDEX} not readable ({e.__class__.__name__}: {e})")]
    index_last = max(idx, default=None)
    missing = sorted(set(folders) - set(idx))  # folder has biglot.json, index does not list it
    extra = sorted(set(idx) - set(folders))    # index lists a day with no biglot.json
    ok = index_last == folders[-1] and not missing and not extra

    def short(xs: List[str]) -> Any:
        return (xs if len(xs) <= 5 else xs[:2] + ["..."] + xs[-2:]) or "none"

    out: List[Result] = [("H12", title, ok,
                          f"index last={index_last} folders last={folders[-1]} · index={len(idx)} folders={len(folders)} · "
                          f"missing from index={short(missing)} ({len(missing)}) · not a folder={short(extra)} ({len(extra)})")]
    # นับ "วันทำการ" จากแท่ง SET_INDEX.csv (TradingView ไม่มีแท่งวันหยุด → วันหยุดพิเศษเช่น 2026-10-16 ไม่ถูกนับ)
    # ไม่มี/อ่านไม่ได้ SET_INDEX.csv → ถอยไปนับจันทร์–ศุกร์
    last = date.fromisoformat(folders[-1])
    days = index_dates(history_dir / "SET_INDEX.csv")
    if days:
        age, unit = sum(1 for d in days if last < d <= ref), "trading days"
    else:
        age, unit = busdays(last, ref), "bdays (no SET_INDEX.csv)"
    out.append(("H12", f"latest Big Lot folder not older than {BIGLOT_MAX_BUSINESS_DAYS} trading days vs ref",
                True if age <= BIGLOT_MAX_BUSINESS_DAYS else WARN,
                f"latest={folders[-1]} ({age} {unit} before ref {ref}) - upstream (RYT9) or save_biglot.py, not the index"))
    return out


def check_h15(git: Git, due: date) -> List[Result]:
    """due = วันรายงานใหม่สุดที่ควรมีแล้ว (sec_due_date: ข้อมูลของวัน D มาเช้าวันทำการถัดไป) · อ่านจากวันใหม่สุด
    ย้อนลงไปจนเจอวันที่มีรายการจริง (ปกติอ่านแค่ 1–2 ไฟล์ต่อรายงาน)"""
    ref = due
    files = git.list_files("data/history/") or []
    by_name: Dict[str, List[str]] = {"r59": [], "r246": []}
    for f in files:
        if m := SEC_FILE_RE.match(f):
            by_name[m.group(2)].append(m.group(1))
    out: List[Result] = []
    for name, days in by_name.items():
        snaps: Dict[str, Any] = {}
        for d in sorted(days, reverse=True):
            raw = git.read(f"data/history/{d}/{name}.json")
            try:
                snaps[d] = load_json(raw)[0] if raw is not None else None
            except (ValueError, UnicodeDecodeError):
                snaps[d] = None
            if has_real_rows(snaps[d]):
                break
        st = sec_status(snaps, ref)
        out.append(("H15", f"SEC {name} has new filings within {SEC_MAX_TRADING_DAYS} trading days",
                    WARN if st["stale"] else True,
                    f"latest with rows={st['latest_rows'] or 'none'} ({st['age'] if st['age'] is not None else '-'} trading days before due {ref}) "
                    f"· latest fetched ok={st['latest_fetch'] or 'none'} · day D lands D+1 morning via RYT9 / SET news "
                    f"(stockdesk save_sec_from_news.py in news-fetch.yml) · no file = not fetched yet / failed"))
    return out


def check_h14(path: Path, non_trading_day: bool = False) -> List[Result]:
    title = (f"price fallback (stale file reused) <= {price_freshness.FALLBACK_WARN_SHARE:.0%} of universe, "
             "no Yahoo outage")
    payload = price_freshness.read_payload(path)
    if payload is None:
        return [("H14", title, WARN, f"{path.name} not found - 2_download_history did not write it "
                                     "(expected on the first run after deploy)")]
    level, message = price_freshness.judge(payload)
    if level == price_freshness.FAIL and non_trading_day:
        # วันตลาดไม่เปิด: ไม่มีอะไรถูก copy / push → ไม่มีราคาเก่าขึ้นเว็บ · เตือนแต่ไม่ทำให้ job แดง
        return [("H14", title, WARN, f"(non-trading day, nothing pushed) {message}")]
    return [("H14", title, {price_freshness.OK: True, price_freshness.WARN: WARN, price_freshness.FAIL: False}[level],
             message)]


def check_h16(path: Path, ref: Optional[date]) -> List[Result]:
    title = "no per-stock price gap left unfilled (Yahoo missing -> TradingView)"
    d = price_gaps.read_json(path)
    if d is None:
        return [("H16", title, WARN, f"{path.name} not found / not readable - 2_download_history did not write it")]
    if d.get("error"):
        return [("H16", title, WARN, f"gap scan failed this run: {d['error']}")]
    items = [x for x in d.get("items") or [] if isinstance(x, dict)]
    failed = [f"{x.get('ticker')} ({x.get('type')}, {x.get('missing_days')}d, source={x.get('source_used')})"
              for x in items if x.get("refill") == "failed"]
    unchecked = [f"{x.get('ticker')} ({x.get('missing_days')}d)" for x in items
                 if x.get("type") == price_gaps.UNCHECKED and x.get("refill") != "failed"]
    wide = []
    for x in d.get("market_wide_missing_days") or []:
        try:
            day = date.fromisoformat(str(x.get("date"))[:10])
        except (ValueError, AttributeError):
            continue
        if ref is None or 0 <= busdays(day, ref) <= MISSING_DATA_RECENT_BUSINESS_DAYS:
            wide.append(f"{day} ({x.get('absent')}/{x.get('rows')})")
    refilled = [x.get("ticker") for x in items if str(x.get("source_used", "")).startswith("tradingview")]
    no_trading = [x.get("ticker") for x in items if x.get("type") == price_gaps.NO_TRADING]
    # Yahoo หยุดส่ง (แท่งล่าสุดไม่สด · เพิ่ม 2026-12)
    stale_items = [x for x in items if x.get("detected_as") == price_gaps.STALE_TAIL]
    stale_failed = [x.get("ticker") for x in stale_items if x.get("refill") == "failed"]
    stale_skipped = [str(t) for t in d.get("stale_skipped_over_cap") or []]
    stopped = [x.get("ticker") for x in stale_items if x.get("type") == price_gaps.YAHOO_STOPPED]
    suspended = [x.get("ticker") for x in stale_items if x.get("type") == price_gaps.SUSPENDED]
    problems = bool(failed or unchecked or wide or d.get("over_cap") or stale_skipped)
    over = (f"OVER CAP: forced + gap stocks > cap {d.get('tv_fetch_cap')} - looks systemic, nothing fetched · "
            if d.get("over_cap") else "")
    stale_txt = (f"Yahoo stopped: refill failed={stale_failed or 'none'} · not checked (cap full)={stale_skipped or 'none'}"
                 f" · from TradingView={stopped or 'none'} · suspended/delisted (label only)={suspended or 'none'} · ")
    return [("H16", title, WARN if problems else True,
             f"{over}{stale_txt}refill failed={failed or 'none'} · unchecked={unchecked or 'none'} · "
             f"market-wide missing days (recent)={wide or 'none'} · from TradingView={refilled or 'none'} · "
             f"no trading (TV also empty)={no_trading or 'none'} · checked={d.get('checked_count')} "
             f"window={d.get('window_days')}d · not fresh (not checked)={d.get('stale_count')}")]


def check_h14_weekday_skip(today: date) -> List[Result]:
    """NON_TRADING_DAY ในวันจันทร์–ศุกร์ที่ไม่ใช่วันหยุด SET ตามรายการ → WARN (อาจเป็นแหล่งข้อมูลล่ม)"""
    msg = non_trading_warning(today)
    if msg is None:
        return []
    return [("H14", "NON_TRADING_DAY on a weekday is a listed SET holiday", WARN, msg)]


def check_h19(path: Path, non_trading_day: bool = False) -> List[Result]:
    """lekkung-core ติดตั้งได้ และ 3_calculate_rs ใช้สูตรจาก core (ไม่ใช่สูตรสำรอง legacy)"""
    title = "RS formula comes from lekkung-core (packages/core)"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as e:
        return [("H19", title, False, f"{path.name} not found / not readable ({e.__class__.__name__}) - "
                                      "step \"Install lekkung-core\" did not run")]
    install, impl = d.get("core_install"), d.get("rs_impl")
    if install != "success":
        return [("H19", title, False,
                 f"ติดตั้ง lekkung-core ไม่ได้ (core_install={install}) - รอบนี้ใช้สูตรสำรองในเครื่อง "
                 "ตัวเลขยังเหมือนเดิม แต่ต้องแก้ก่อนลบสูตรสำรอง (ดู log step \"Install lekkung-core\")")]
    if impl is None:
        if non_trading_day:
            return [("H19", title, True, "core_install=success (non-trading day, 3_calculate_rs did not run)")]
        return [("H19", title, False, "3_calculate_rs.py did not record rs_impl in core_status.json")]
    if impl == "legacy":
        return [("H19", title, False,
                 "3_calculate_rs ใช้สูตรสำรอง (tools/core/_rs_score_legacy.py) เพราะ import lekkung_core ไม่ได้ - "
                 "ตัวเลขยังเหมือนเดิม แต่ต้องแก้ก่อนลบสูตรสำรอง")]
    return [("H19", title, True, f"{impl} ({d.get('core_source', 'packages/core')})")]


# H18 — universe รอบนี้ (1_get_symbols.py) / หุ้นประวัติสั้น (2_download_history.py)
SYMBOLS_CSV = RESULTS_DIR / "active_symbols.csv"
SHORT_HISTORY_JSON = RESULTS_DIR / "short_history.json"
H18_TRADING_SOURCES = ("tv", "grace", "listed")


def _read_sources(path: Path) -> Optional[Dict[str, str]]:
    """active_symbols.csv → {ticker: Source} (ไม่มีคอลัมน์ Source = "listed") · อ่านไม่ได้ = None"""
    import csv
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return {str(r.get("Ticker") or "").strip().upper(): str(r.get("Source") or "listed").strip()
                    for r in csv.DictReader(f) if r.get("Ticker")}
    except Exception:  # noqa: BLE001
        return None


def why_missing(ticker: str, history_dir: Path, dropped: set, short: Dict[str, Any], ref: Optional[date]) -> str:
    """ขั้นที่หุ้นตัวนี้น่าจะหลุด (อ่านจากไฟล์ของรอบนี้เท่านั้น)"""
    from tools.scanner.utils import last_traded_date
    if ticker in dropped:
        return "ดาวน์โหลด Yahoo ไม่ได้ + ไม่มีไฟล์เดิม (เปลี่ยนชื่อ? → data/scans/ticker_renames.json)"
    if ticker in short:
        return f"ประวัติสั้น {short[ticker]} แถว"
    path = history_dir / f"{ticker}.csv"
    if not path.exists():
        return "ไม่มีไฟล์ราคา"
    last = last_traded_date(path)
    if last is None:
        return "ไฟล์ราคาไม่มีแถว Volume > 0"
    if ref is not None and busdays(last, ref) > 0:
        return f"ไฟล์ราคาค้าง (ซื้อขายล่าสุด {last})"
    return "ไม่ทราบ (มีไฟล์สด แต่ไม่อยู่ในผลสแกน)"


def check_h18(git: Git, symbols_file: Path, freshness_file: Path, short_file: Path, history_dir: Path,
              ref: Optional[date]) -> List[Result]:
    title = "universe tickers (on TradingView + in sector_map) all in combined.json"
    sources = _read_sources(symbols_file)
    if not sources:
        return [("H18", title, WARN, f"{symbols_file.name} not found / not readable - cannot check")]
    raw = git.read(f"{SCANS}/combined.json")
    if raw is None:
        return [("H18", title, WARN, "combined.json not found - cannot check")]
    combined = {str(r.get("ticker", "")).upper() for r in _combined_rows(raw)}
    sm_raw = git.read(f"{SCANS}/sector_map.json")
    try:
        t2s = (json.loads(sm_raw) if sm_raw else {}).get("ticker_to_sector", {})
    except ValueError:
        t2s = {}
    missing = sorted(t for t in sources if t not in combined and not is_fund_ticker(t, t2s))
    try:
        dropped = {str(t).upper() for t in (json.loads(freshness_file.read_text(encoding="utf-8")).get("dropped_tickers") or [])}
    except Exception:  # noqa: BLE001
        dropped = set()
    try:
        short = {str(k).upper(): v for k, v in (json.loads(short_file.read_text(encoding="utf-8")).get("tickers") or {}).items()}
    except Exception:  # noqa: BLE001
        short = {}
    trading = [t for t in missing if sources[t] in H18_TRADING_SOURCES and t in t2s]
    unmapped = [t for t in missing if sources[t] in H18_TRADING_SOURCES and t not in t2s]
    other = [t for t in missing if sources[t] not in H18_TRADING_SOURCES]
    detail = "; ".join(f"{t} ({sources[t]}): {why_missing(t, history_dir, dropped, short, ref)}" for t in trading)
    return [("H18", title, WARN if trading else True,
             f"missing (on TradingView + in sector_map)={detail or 'none'} · on TradingView, not in sector_map (no warn)="
             f"{unmapped or 'none'} · sector_map only, not on TradingView (no warn)={other or 'none'} · "
             f"universe={len(sources)} combined={len(combined)}")]


# H17 — วันหยุด SET ใน stockdesk (คัดลอกจาก tools/core/set_holidays.py ด้วยมือ)
SET_HOLIDAYS_TS = "lib/setHolidays.ts"


def parse_ts_holidays(text: str) -> Optional[Tuple[Dict[int, set], set]]:
    """lib/setHolidays.ts (ข้อความ) → ({ปี: {date}}, {date ของ SPECIAL}) · หา HOLIDAYS / SPECIAL ไม่เจอ = None
    รูปแบบ: const HOLIDAYS = { 2026: ['01-01', ...], ... }; · const SPECIAL = ['2026-10-16', ...];"""
    code = re.sub(r"//[^\n]*", "", text)  # ตัดคอมเมนต์ท้ายบรรทัด (ชื่อวันหยุด)
    m_h = re.search(r"const\s+HOLIDAYS\b[^=]*=\s*\{(.*?)\};", code, re.S)
    m_s = re.search(r"const\s+SPECIAL\b[^=]*=\s*\[(.*?)\];", code, re.S)
    if not m_h or not m_s:
        return None
    holidays: Dict[int, set] = {}
    try:
        for y, body in re.findall(r"(\d{4})\s*:\s*\[(.*?)\]", m_h.group(1), re.S):
            holidays[int(y)] = {date.fromisoformat(f"{y}-{md}") for md in re.findall(r"['\"](\d\d-\d\d)['\"]", body)}
        special = {date.fromisoformat(s) for s in re.findall(r"['\"](\d{4}-\d\d-\d\d)['\"]", m_s.group(1))}
    except ValueError:
        return None
    if not holidays:
        return None
    return holidays, special


def check_h17(git: Git, py_holidays: Optional[Dict[int, Any]] = None,
              py_special: Optional[Dict[date, str]] = None) -> List[Result]:
    title = "SET holidays: set_holidays.py = stockdesk lib/setHolidays.ts"
    py_holidays = SET_HOLIDAYS if py_holidays is None else py_holidays
    py_special = SET_SPECIAL if py_special is None else py_special
    raw = git.read(SET_HOLIDAYS_TS)
    if raw is None:
        return [("H17", title, WARN, f"{SET_HOLIDAYS_TS} not found in stockdesk @ {git.rev} - not compared")]
    parsed = parse_ts_holidays(raw.decode("utf-8", errors="replace"))
    if parsed is None:
        return [("H17", title, WARN, f"{SET_HOLIDAYS_TS}: HOLIDAYS / SPECIAL not found (format changed?) - not compared")]
    ts_holidays, ts_special = parsed
    py_all = {d for days in py_holidays.values() for d in days} | set(py_special)
    ts_all = {d for days in ts_holidays.values() for d in days} | ts_special
    missing = sorted(py_all - ts_all)   # มีใน .py แต่ .ts ไม่มี
    extra = sorted(ts_all - py_all)     # มีใน .ts แต่ .py ไม่มี
    years_py, years_ts = sorted(py_holidays), sorted(ts_holidays)
    problems = []
    if missing:
        problems.append("missing in .ts: " + ", ".join(d.isoformat() for d in missing))
    if extra:
        problems.append("extra in .ts: " + ", ".join(d.isoformat() for d in extra))
    if years_py != years_ts:
        problems.append(f"calendar years .py={years_py} .ts={years_ts}")
    if problems:
        return [("H17", title, WARN, " · ".join(problems) + " - fix both files to the SET calendar")]
    return [("H17", title, True, f"same {len(py_all)} days · years {years_py}")]


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stockdesk-repo", type=Path, default=ROOT / "stockdesk_repo")
    ap.add_argument("--rev", default="origin/main",
                    help="stockdesk revision to read (default origin/main = what the pushes above landed)")
    ap.add_argument("--history-dir", type=Path, default=HISTORY_DIR)
    ap.add_argument("--output-dir", type=Path, default=RESULTS_DIR / "output",
                    help="dir whose *.json names = files copied to stockdesk this run")
    ap.add_argument("--run-start",
                    help="ISO time this run started - daily-scan.yml passes $RUN_START "
                         "(missing/empty: fall back to mtime of run_all.py + WARNING)")
    ap.add_argument("--missing-data-file", type=Path, default=MISSING_DATA_JSON,
                    help="missing_data_days.json written by 2_download_history this run (H11)")
    ap.add_argument("--price-freshness-file", type=Path, default=PRICE_FRESHNESS_FILE,
                    help="price_freshness.json written by 2_download_history this run (H14)")
    ap.add_argument("--price-gaps-file", type=Path, default=PRICE_GAPS_JSON,
                    help="price_gaps.json written by 2_download_history this run (H16)")
    ap.add_argument("--core-status-file", type=Path, default=CORE_STATUS_FILE,
                    help="core_status.json written by step Install lekkung-core + 3_calculate_rs this run (H19)")
    ap.add_argument("--symbols-file", type=Path, default=SYMBOLS_CSV,
                    help="active_symbols.csv written by 1_get_symbols this run (H18)")
    ap.add_argument("--short-history-file", type=Path, default=SHORT_HISTORY_JSON,
                    help="short_history.json written by 2_download_history this run (H18)")
    ap.add_argument("--today", type=date.fromisoformat, default=None,
                    help="วันที่รันตามเวลา Bangkok (default: วันนี้) — ใช้กับการเตือน NON_TRADING_DAY วันธรรมดาที่ไม่ใช่วันหยุด")
    ap.add_argument("--non-trading-day", action="store_true",
                    help="run_all.py skipped this run (NON_TRADING_DAY): skip H3/H4/H5/H6, which check this run's output, and H10")
    args = ap.parse_args()

    if args.run_start:
        run_start = datetime.fromisoformat(args.run_start)
        run_start_src = "--run-start"
    else:
        # ตัวสำรอง: mtime ของ run_all.py = ตอน actions/checkout (ใกล้เวลาเริ่ม job แต่ไม่ใช่ตัวจริง)
        run_start = datetime.fromtimestamp((ROOT / "run_all.py").stat().st_mtime, BANGKOK_TZ)
        run_start_src = "mtime of run_all.py"
        print("WARNING: --run-start not given (RUN_START empty?) - falling back to mtime of run_all.py")
    if run_start.tzinfo is None:
        run_start = run_start.replace(tzinfo=BANGKOK_TZ)
    git = Git(args.stockdesk_repo, args.rev)
    names = sorted(p.name for p in args.output_dir.glob("*.json")) if args.output_dir.is_dir() else []

    ref = reference_date(args.history_dir)
    print(f"stockdesk: {args.stockdesk_repo} @ {args.rev} · history: {args.history_dir}")
    print(f"reference date (latest Volume>0 bar across stock files): {ref}")
    print(f"run start: {run_start.isoformat(timespec='seconds')} (from {run_start_src})")
    print(f"copied JSON this run ({len(names)}): {', '.join(names) or '-'}")
    if args.non_trading_day:
        print("NON_TRADING_DAY run: nothing was copied or pushed - H3/H4/H5/H6 (this run's output) and H10 skipped")

    results: List[Result] = []
    if ref is None:
        results.append(("REF", "reference date", False, f"no stock file with Volume>0 in {args.history_dir}"))
    else:
        results += check_h1(args.history_dir, ref)
        results += check_h2(git, ref)
        if not args.non_trading_day:
            results += check_h3(git, args.history_dir, ref, run_start)
    if not args.non_trading_day:
        results += check_h4(git)
    if ref is not None and not args.non_trading_day:
        results += check_h5_h6(git, names, ref)
    results += check_h7(git)
    results += check_h8(git)
    if ref is not None:
        results += check_h9(git, ref)
    if ref is not None and not args.non_trading_day:
        results += check_h10(git, ref)
    if ref is not None:
        results += check_h11(args.missing_data_file, ref)
        results += check_h12(git, args.history_dir, ref)
        results += check_h13(git, ref)
        results += check_h15(git, sec_due_date(datetime.now(BANGKOK_TZ)))
    results += check_h14(args.price_freshness_file, args.non_trading_day)
    results += check_h16(args.price_gaps_file, ref)
    results += check_h17(git)
    if not args.non_trading_day:
        results += check_h18(git, args.symbols_file, args.price_freshness_file, args.short_history_file,
                             args.history_dir, ref)
    results += check_h19(args.core_status_file, args.non_trading_day)
    if args.non_trading_day:
        results += check_h14_weekday_skip(args.today or datetime.now(BANGKOK_TZ).date())

    print()
    w = max(len(r[1]) for r in results)
    print(f"{'ID':<4} {'CHECK':<{w}}  {'RESULT':<6}  VALUE")
    print(f"{'-' * 4} {'-' * w}  {'-' * 6}  {'-' * 40}")
    for hid, title, ok, value in results:
        label = WARN if ok == WARN else ('PASS' if ok else 'FAIL')
        print(f"{hid:<4} {title:<{w}}  {label:<6}  {value}")

    warned = [r for r in results if r[2] == WARN]
    failed = [r for r in results if r[2] is not True and r[2] != WARN]
    print()
    for hid, title, _, value in warned:
        print(f"::warning::{hid} {title}: {value}")
    if failed:
        for hid, title, _, value in failed:
            print(f"::error::{hid} {title}: {value}")
        print(f"❌ {len(failed)}/{len(results)} checks failed: {', '.join(sorted({r[0] for r in failed}))}")
        return 1
    passed = len(results) - len(warned)
    print(f"✅ all {passed} checks passed" + (f" · ⚠️ {len(warned)} warning(s): {', '.join(sorted({r[0] for r in warned}))}" if warned else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
