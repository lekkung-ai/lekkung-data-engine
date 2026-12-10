"""
scan_stage_all.py
คำนวณ Market Stage สำหรับทุกหุ้นที่มีประวัติราคา >= 201 แท่ง
โดยไม่มีตัวกรอง ADTV (สำหรับ SectorTickerGrid ใน dashboard)
Output: stage_all.csv -> stage_all.json
"""
import pandas as pd
import warnings
import sys
from pathlib import Path

warnings.filterwarnings('ignore')

sys.path.append(str(Path(__file__).resolve().parents[2]))
from config import HISTORY_DIR, IPO_STAGE
from utils import iter_stock_files
from data_utils import load_close_volume
from stage_core import CONFIRM_LOOKBACK, UNKNOWN, confirmed_today, emas, get_stage, raw_stages  # สูตร Stage + การยืนยันชุดเดียวกับ scan_pine_stages.py

OUTPUT_FILE = Path(__file__).resolve().parents[2] / 'data' / 'results' / 'stage_all.csv'
UNKNOWN_LABEL = "Unknown"
MIN_BARS = 201  # สั้นกว่านี้ = IPO (scan_pine_stages ใช้ 200 — คงของเดิมแต่ละไฟล์ ผลดิบไม่เปลี่ยน)


def scan_stage_all():
    if not HISTORY_DIR.exists():
        print("ไม่พบโฟลเดอร์ history")
        return

    print("คำนวณ Stage ทุกหุ้น (ไม่มี ADTV filter)...")
    results = []

    for file_path in sorted(iter_stock_files(HISTORY_DIR, include_short_history=True)):
        ticker = file_path.stem
        try:
            loaded = load_close_volume(file_path, min_len=1)
            if loaded is None:
                continue
            p_series, _ = loaded
            if len(p_series) < MIN_BARS:
                # ประวัติสั้น (IPO): เดิมถูกตัดทิ้ง → ใส่ stage "IPO" (ไม่เดา) + ราคา / Chg30D ถ้าคำนวณได้
                last = len(p_series) - 1
                chg30d = None
                if last >= 30 and float(p_series.iloc[last - 30]) > 0:
                    p_30d = float(p_series.iloc[last - 30])
                    chg30d = round(((float(p_series.iloc[last]) - p_30d) / p_30d) * 100, 2)
                results.append({"Ticker": ticker, "Stage": IPO_STAGE,
                                "Price": round(p_series.iloc[last], 2), "Chg30D": chg30d,
                                "Stage_Confirmed": IPO_STAGE, "Stage_Pending": None, "Stage_Pending_Days": None})
                continue

            e15, e50, e200 = emas(p_series)

            last = len(p_series) - 1
            if pd.isna(e200.iloc[last]):
                continue

            stage = get_stage(
                p_series.iloc[last],
                e15.iloc[last],
                e50.iloc[last],
                e200.iloc[last],
            )
            conf = confirmed_today(raw_stages(p_series, e15, e50, e200, CONFIRM_LOOKBACK))
            confirmed = conf["Stage_Confirmed"] or stage
            if stage == UNKNOWN:
                stage = UNKNOWN_LABEL  # ไฟล์นี้ใช้ชื่อ "Unknown" มาแต่เดิม (stage_all.json) — คงไว้
            if confirmed == UNKNOWN:
                confirmed = UNKNOWN_LABEL

            chg30d = None
            if last >= 30:
                p_30d = float(p_series.iloc[last - 30])
                if p_30d > 0:
                    chg30d = round(((float(p_series.iloc[last]) - p_30d) / p_30d) * 100, 2)

            results.append({
                "Ticker": ticker,
                "Stage": stage,
                "Price": round(p_series.iloc[last], 2),
                "Chg30D": chg30d,
                "Stage_Confirmed": confirmed,
                "Stage_Pending": conf["Stage_Pending"],
                "Stage_Pending_Days": conf["Stage_Pending_Days"],
            })
        except Exception:
            pass

    if results:
        df = pd.DataFrame(results).sort_values("Ticker")
        df["Stage_Pending_Days"] = pd.to_numeric(df["Stage_Pending_Days"], errors="coerce").astype("Int64")
        df.to_csv(OUTPUT_FILE, index=False, encoding='utf-8-sig')
        print(f"เสร็จ: {len(results)} หุ้น -> {OUTPUT_FILE}")
        stage_counts = df['Stage'].value_counts()
        print(stage_counts.to_string())
    else:
        print("ไม่มีข้อมูล")


if __name__ == "__main__":
    scan_stage_all()
