"""RS Score (IBD-proxy) — กฎเดียวของ RS_Raw / RS_Rating ทั้ง data-engine

3_calculate_rs.py ใช้กับวันล่าสุด (rs_ranking.csv) · scan_rs7.py เรียกฟังก์ชันเดียวกันกับ series ที่ตัด
ถึงแต่ละวันเพื่อได้ RS Rating ย้อนหลัง — ห้ามเขียนสูตร RS ชุดที่สองที่อื่น

สูตรอยู่ที่ packages/core (lekkung_core.rs · ผ่าน golden 2026-12-15/17/18) · daily-scan.yml ติดตั้งด้วย
step "Install lekkung-core" (pip install --no-deps ./packages/core)
ช่วงเปลี่ยนผ่าน: import lekkung_core ไม่ได้ → ใช้สำเนาเดิม tools/core/_rs_score_legacy.py (ตัวเลขเท่ากัน)
และ RS_IMPL = "legacy" → health_check H19 FAIL ให้เห็น · ไฟล์ที่ import rs_score ไม่ต้องแก้

IBD-proxy RS: 3/6/9/12-month returns weighted 0.4/0.2/0.2/0.2 (latest quarter counts double).
Stocks with less than the full 252 days still get scored on whichever of these periods actually
fit, as long as at least the 126-day period is available (below that, exclude entirely).
"""
import json
from pathlib import Path

import pandas as pd

try:
    import lekkung_core
    from lekkung_core.rs import MIN_DAYS, PERIODS, WEIGHTS, rs_raw, rs_ratings  # noqa: F401
    RS_IMPL = "lekkung_core " + lekkung_core.__version__
except ImportError:
    from tools.core._rs_score_legacy import MIN_DAYS, PERIODS, WEIGHTS, rs_raw, rs_ratings  # noqa: F401
    RS_IMPL = "legacy"


def load_close_series(file_path: Path) -> pd.Series:
    """Close ของไฟล์ history (รองรับ header 2 ชั้นแบบ yfinance) · to_numeric + dropna"""
    with open(file_path, "r", encoding="utf-8") as f:
        first_line = f.readline()
    df = pd.read_csv(file_path, header=[0, 1] if "Price" in first_line else 0)
    if isinstance(df.columns, pd.MultiIndex):
        close_col = [col for col in df.columns if "Close" in col[0]][0]
        return pd.to_numeric(df[close_col], errors="coerce").dropna()
    return pd.to_numeric(df["Close"], errors="coerce").dropna()


def record_rs_impl(status_file: Path) -> None:
    """เขียน rs_impl ลง core_status.json (รวมกับที่ step "Install lekkung-core" เขียนไว้) ให้ health_check H19 อ่าน"""
    data = {}
    try:
        data = json.loads(status_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        pass
    data["rs_impl"] = RS_IMPL
    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
