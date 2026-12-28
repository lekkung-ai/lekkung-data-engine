"""
config.py — Single source of truth (ฉบับสมบูรณ์)
แผนที่ศูนย์กลางของ data_engine ครอบคลุมทั้ง Tools และ Data
"""

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    # Load .env file if it exists in the ROOT or current directory
    load_dotenv()
except ImportError:
    pass

# ============================================================
# 📍 ROOT — จุดศูนย์กลาง (พิกัดปัจจุบันคือโฟลเดอร์ data_engine)
# ============================================================
ROOT = Path(__file__).resolve().parent

# ============================================================
# 🛠️ TOOLS PATHS (ระบุพิกัดโฟลเดอร์เก็บโค้ดต่างๆ)
# ============================================================
TOOLS_DIR = ROOT / "tools"
CORE_DIR = TOOLS_DIR / "core"
SCANNER_DIR = TOOLS_DIR / "scanner"
NEWS_TOOLS_DIR = TOOLS_DIR / "news"
AI_AGENTS_DIR = TOOLS_DIR / "ai_agents"

# ============================================================
# 📁 DATA PATHS (ระบุพิกัดโฟลเดอร์เก็บไฟล์ CSV)
# ============================================================
DATA_DIR = ROOT / "data"
HISTORY_DIR = DATA_DIR / "history"
RESULTS_DIR = DATA_DIR / "results"
NEWS_DIR = DATA_DIR / "news"
LOGS_DIR = DATA_DIR / "logs"
MANUAL_DIR = DATA_DIR / "manual_input"
META_DIR = DATA_DIR / "meta"  # สรุปต่อรอบที่ pipeline เขียนให้ด่าน/health check อ่าน (ไม่ commit)

# 📄 กำหนดชื่อไฟล์ผลลัพธ์ (Result Files)
SYMBOLS_FILE = RESULTS_DIR / "active_symbols.csv"
# หุ้นประวัติสั้น (IPO) ที่ 2_download_history.py เก็บไฟล์ไว้แต่ไม่เข้า RS / scanner (ดู SHORT_HISTORY_* ด้านล่าง)
SHORT_HISTORY_FILE = RESULTS_DIR / "short_history.json"
DAILY_FILE = RESULTS_DIR / "daily_prices.csv"
# สรุปความสดของราคารอบนี้ (2_download_history.py เขียน · scripts/price_freshness_gate.py + health_check H14 อ่าน)
PRICE_FRESHNESS_FILE = META_DIR / "price_freshness.json"
# lekkung-core รอบนี้: daily-scan step "Install lekkung-core" เขียน core_install · 3_calculate_rs.py เติม rs_impl · health_check H19 อ่าน
CORE_STATUS_FILE = META_DIR / "core_status.json"
RS_FILE = RESULTS_DIR / "rs_ranking.csv"
SEPA_FILE = RESULTS_DIR / "sepa_result.csv"
# SEPA 8 ข้อของทุกหุ้นที่คำนวณได้ (รวมตัวไม่ผ่าน) → หน้า /stock/[ticker] · ไม่กระทบ sepa_result.csv
SEPA_CHECKLIST_FILE = RESULTS_DIR / "sepa_checklist.csv"
COMBO_FILE = RESULTS_DIR / "sepa_stage2_combo.csv"
WYCKOFF_FILE = RESULTS_DIR / "wyckoff_stages.csv"
PINE_STAGES_FILE = RESULTS_DIR / "pine_stages.csv"
ACCUM_FILE = RESULTS_DIR / "accumulation_breakout.csv"
KELL_FILE = RESULTS_DIR / "oliver_kell_signals.csv"
# Kell 7 ข้อของทุกหุ้นที่คำนวณได้ (รวมตัวไม่ผ่าน) → หน้า /stock/[ticker] · ไม่กระทบ oliver_kell_signals.csv
KELL_CHECKLIST_FILE = RESULTS_DIR / "kell_checklist.csv"
VDU_FILE = RESULTS_DIR / "vdu_signals.csv"
WARRANT_FILE = RESULTS_DIR / "warrant_vs_parent.csv"
CANSLIM_FILE = RESULTS_DIR / "canslim_result.csv"
WARRANTS_MASTER = MANUAL_DIR / "warrants_master.csv"

# 🗞️ กำหนดชื่อไฟล์ข่าว (News Files)
NEWS_FILE = NEWS_DIR / "news_feed.csv"
SEPA_NEWS_FILE = NEWS_DIR / "sepa_news.csv"

# 📝 ไฟล์บันทึกการทำงาน (Log)
LOG_FILE = LOGS_DIR / "run_log.txt"

# ============================================================
# 🎛️ SCANNER THRESHOLDS — ปรับจูนค่าเกณฑ์การสแกนหุ้น
# ============================================================
ADTV_MIN_MB = 10.0
MIN_HISTORY_DAYS = 252
# หุ้น IPO / ประวัติสั้น: เก็บไฟล์ราคาเมื่อมีอย่างน้อย SHORT_HISTORY_MIN_ROWS แถว (เดิมต้อง 200)
# หุ้นที่ต่ำกว่า FULL_HISTORY_MIN_ROWS (= เกณฑ์เดิม) อยู่ใน short_history.json → iter_stock_files
# ไม่ส่งให้ RS / scanner ตามเดิม มีแต่ stage scanner ที่ขอรวม (stage = "IPO")
SHORT_HISTORY_MIN_ROWS = 20
FULL_HISTORY_MIN_ROWS = 200
NEW_LISTING_DAYS = 252  # combined.json Is_New_Listing = History_Days < ค่านี้
IPO_STAGE = "IPO"      # stage ของหุ้นที่ข้อมูลไม่พอคำนวณ stage
RS_MIN_THRESHOLD = 70
SEPA_SLOPE_MIN = 0.0
WEINSTEIN_SLOPE = 1.0

# 📉 PRICE DOWNLOAD FALLBACK (2_download_history.py) — when yf.download fails
# or returns <200 bars for a ticker even after a short retry, reuse its
# existing data/history/{ticker}.csv file instead of dropping it from
# daily_prices.csv entirely, as long as that file isn't too stale.
PRICE_FALLBACK_MAX_STALE_BUSINESS_DAYS = 5  # older than this -> drop (likely SP/delisted), not silently reused
PRICE_FALLBACK_WARN_PCT = 0.10  # fallback rate above this fraction of the universe -> print a loud warning (systemic Yahoo issue, not per-ticker)
# ดึงเป็นล็อต (yf.download) แล้วมีหุ้นที่ไม่ได้มากกว่านี้ = Yahoo น่าจะล่ม → ข้ามการดึงซ้ำทีละตัว (ถ้าล่มจริง 873 ตัว x
# พัก 4 วินาที = 1 ชม.+) แล้วบันทึก yahoo_outage_suspected ใน PRICE_FRESHNESS_FILE · ปกติพลาด 5–7 ตัว/รอบ (ตัดประจำ)
PRICE_OUTAGE_BULK_FAILURES = 50

# 🕳️ PRICE GAPS (tools/core/price_gaps.py · 2_download_history.py) — หุ้นรายตัวที่ราคา Yahoo มีรูกลางไฟล์
# ทั้งที่แท่งล่าสุดยังสด (เช่น BANPU 2026-08 ~ 12) · เทียบวันที่ของหุ้นกับวันที่ของ SET_INDEX.csv
# ข้อมูลจริง 2026-12-04 (880 ตัว): 60 วันล่าสุดมีหุ้นขาด ≥ 1 วันแค่ 4 ตัว (ISSARA 5, L&E 4, M-PAT 1, MNIT2 1)
# 120 วันก็ยังเป็น 4 ตัวเดิม · 250 วันมี 194 ตัวเพราะวันข้อมูลหายทั้งตลาด 2026-05-26 (190 ตัว — ไม่นับ ดูด้านล่าง)
PRICE_GAP_WINDOW_DAYS = 60       # ดูย้อนหลังกี่วันทำการของ SET_INDEX
PRICE_GAP_MIN_MISSING_DAYS = 1   # ขาดตั้งแต่กี่วันถึงนับเป็นรู (ทุกวันที่ขาด → ไปเช็ค TradingView ว่าซื้อขายจริงไหม)
PRICE_GAP_FRESH_LAG_DAYS = 2     # แท่งล่าสุดช้ากว่า SET_INDEX ไม่เกินกี่วันทำการ = ยัง "สด" (เกินกว่านี้ไม่นับ — ตัวกรองไฟล์ค้างจัดการ)
# วันที่หุ้น "ไม่มีแถว" ≥ สัดส่วนนี้ของหุ้นที่สด = ข้อมูลหายทั้งตลาด ไม่ใช่รูของหุ้นรายตัว → ไม่นับต่อตัว แต่รายงานแยก
PRICE_GAP_MARKET_WIDE_SHARE = 0.10
# เติมจาก TradingView (SET:<TICKER>) — ใช้แหล่งเดียวทั้งไฟล์เสมอ (ห้ามต่อ TradingView เข้ากับ Yahoo)
#   = รายชื่อบังคับ + ทุกตัวที่ TradingView มีการซื้อขายจริง (Volume > 0) ในวันที่ Yahoo ขาด
PRICE_GAP_TV_FORCED = ["BANPU"]  # Yahoo หยุดที่ 2026-08-11 หลังกลับมาซื้อขาย 2026-08-05 (TV ครบ 85 วัน ถึง 12-04)
# เพดานการดึง TradingView ต่อรอบ (บังคับ + หุ้นที่มีรู) · ปกติ 4–5 ตัว · เกินนี้ = น่าจะเป็นปัญหาระบบ → ไม่ดึงเลย + เตือน
PRICE_GAP_TV_FETCH_CAP = 15
# "dividends" = ปรับปันผลเหมือน Yahoo auto_adjust: PTT/CPALL/ADVANC/KBANK/SCC ราคาปิดต่างจาก Yahoo เฉลี่ย 0.000–0.043%
# ("splits" ต่าง 3.9–10.8% ช่วงเก่า) · Volume ของ TradingView สูงกว่า Yahoo ~1–2% ทั้ง 2 แบบ
PRICE_GAP_TV_ADJUSTMENT = "dividends"
PRICE_GAP_TV_BARS = 800          # > 3 ปี แล้วตัดเหลือ 3 ปีเท่า Yahoo (period="3y")
# ไฟล์ราคาไหนมาจาก TradingView (ไว้ใช้ตอน TradingView ล้มรอบถัดไป: ไฟล์เก่าที่มาจาก TV ใช้แทนได้ ≤ 5 วันทำการ)
# อยู่ใน HISTORY_DIR เพราะ CI เก็บโฟลเดอร์นี้ข้ามรอบด้วย actions/cache (ไม่ใช่ .csv → ไม่ถูกอ่านเป็นไฟล์หุ้น)
PRICE_SOURCES_FILE = HISTORY_DIR / "_price_sources.json"

BASE_WINDOW = 150
MAX_BASE_WIDTH = 45.0
FLAT_SLOPE_RANGE = 2.5
NEAR_BREAK_PCT = 5.0

# ============================================================
# 📉 MARKET BREADTH / FTD-DD THRESHOLDS (calculate_breadth.py)
# ============================================================
BREADTH_MA_PERIODS = [10, 20, 50, 200]
BREADTH_BACKFILL_DAYS = 120       # trading days of breadth/SET-index history to output
BREADTH_MIN_HISTORY_DAYS = MIN_HISTORY_DAYS  # universe filter, reuses the 252-day rule used elsewhere
NEW_HIGH_LOW_WINDOW = 252          # trailing window for "new 52W high/low" (calendar convention: 1 trading year)
SPARKLINE_DAYS = 30

SET_INDEX_YF_SYMBOL = "^SET.BK"
SET_INDEX_FETCH_PERIOD = "2y"      # enough lookback for MA200 + FTD/DD state machine warm-up

DD_MIN_DECLINE_PCT = 0.2           # Distribution Day: SET index down >= this %, on higher volume than prior day
FTD_MIN_GAIN_PCT = 1.5             # Follow-Through Day: SET index up >= this %, on higher volume than prior day
FTD_WINDOW_START_DAY = 4           # FTD only counts on day 4-10 of a rally attempt (O'Neil convention)
FTD_WINDOW_END_DAY = 10

MARKET_STAGE_DD_CORRECTION = 6     # dd_count in trailing 25 sessions >= this -> "Correction"
MARKET_STAGE_DD_PRESSURE = 4       # dd_count in trailing 25 sessions >= this -> "Under Pressure"
MARKET_STAGE_MA50_PRESSURE_PCT = 35  # pct_above_ma50 below this -> "Under Pressure" even if DD count is low

# ============================================================
# 🤖 EXTERNAL SERVICES
# ============================================================
LINE_TOKEN = os.getenv("LINE_TOKEN", "")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")  # ใช้ Qwen ตามที่ตกลงกัน
OLLAMA_URL = "http://localhost:11434/api/generate"

# ============================================================
# ⏳ DOWNLOAD SETTINGS
# ============================================================
CHUNK_SIZE = 100
CHUNK_SLEEP = 1.5
FUND_WORKERS = 10  # parallel workers สำหรับดึง fundamentals

# ============================================================
# 📰 NEWS SOURCES
# ============================================================
NEWS_SOURCES = {
    "SET Newsroom": {
        "url": "https://www.set.or.th/api/set/news/search?lang=th&keyword=&pageSize=50",
        "type": "set_json",
    },
    "Finnomena": {
        "url": "https://www.finnomena.com/feed/",
        "type": "rss",
    },
    "Investing.com TH": {
        "url": "https://th.investing.com/rss/news_14.rss",
        "type": "rss",
    },
}
NEWS_MAX_PER_TICKER = 5
NEWS_REQUEST_TIMEOUT = 12

# ============================================================
# 🚫 SYMBOL FILTER
# ============================================================
EXCLUDED_SUFFIXES = ("-R", ".R", "-F", ".F", "-W", "-P", "-IF", "-DR", "-U", "-T")
KNOWN_NON_STOCKS = {
    "WHART",
    "AMATAR",
    "TLGF",
    "DIF",
    "JASIF",
    "BTSGIF",
    "TFFIF",
    "EGATIF",
    "LHPF",
    "SHREIT",
    "POPF",
}


# ============================================================
# 🛠️ HELPERS
# ============================================================
def ensure_dirs():
    """สร้างโฟลเดอร์ data ย่อยๆ ให้ครบ ถ้ายังไม่มี"""
    for d in [HISTORY_DIR, RESULTS_DIR, NEWS_DIR, LOGS_DIR]:
        d.mkdir(parents=True, exist_ok=True)


def p(path_obj) -> str:
    """แปลง Path Object ให้เป็นข้อความ (String)"""
    return str(path_obj)


ensure_dirs()
