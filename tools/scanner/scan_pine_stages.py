import sys
import warnings
from pathlib import Path

import pandas as pd

warnings.filterwarnings("ignore")

# 🔌 เชื่อมต่อ config.py
sys.path.append(str(Path(__file__).resolve().parents[2]))
from config import ADTV_MIN_MB, HISTORY_DIR, IPO_STAGE, PINE_STAGES_FILE
from utils import calculate_adtv, load_price_volume, iter_stock_files
from stage_core import CONFIRM_LOOKBACK, confirmed_today, emas, get_stage, raw_stages  # สูตร Stage + การยืนยันชุดเดียว (ใช้ร่วมกับ scan_stage_all.py)

INT_NULLABLE_COLS = ("Stage_Pending_Days", "Bar_Count_Confirmed")  # จำนวนเต็ม / ว่าง (ไม่ให้เป็น 2.0 ใน CSV)
EMA200_MIN_BARS = 200  # tv_ema(…, 200) ต้องมีอย่างน้อยเท่านี้ — น้อยกว่า = ยังคำนวณ stage ไม่ได้ (IPO)


def scan_pine_script_stages():
    if not HISTORY_DIR.exists():
        print("❌ ไม่พบโฟลเดอร์ history")
        return

    print("🕵️‍♂️ [Quant Engine] กำลังคำนวณ Market Stage (Pine Script Logic)...")
    results = []

    # รวมหุ้นประวัติสั้น (IPO) ด้วย — stage = "IPO" แทนการเดา
    for file_path in iter_stock_files(HISTORY_DIR, include_short_history=True):
        ticker = file_path.stem
        try:
            p_series, v_series = load_price_volume(file_path, min_length=1)
            if p_series is None or len(p_series) == 0:
                continue

            adtv_mb = calculate_adtv(p_series, v_series, window=50)

            ema_15, ema_50, ema_200 = emas(p_series)

            idx_last = len(p_series) - 1
            latest_stage = get_stage(
                p_series.iloc[idx_last],
                ema_15.iloc[idx_last],
                ema_50.iloc[idx_last],
                ema_200.iloc[idx_last],
            )
            if len(p_series) < EMA200_MIN_BARS:
                latest_stage = IPO_STAGE  # EMA200 ยังไม่มี — ไม่ใช่ UNKNOWN จากข้อมูลเสีย

            bar_count = 0
            for i in range(201):
                curr_idx = idx_last - i
                if curr_idx < 0 or pd.isna(ema_200.iloc[curr_idx]):
                    break
                st = get_stage(
                    p_series.iloc[curr_idx],
                    ema_15.iloc[curr_idx],
                    ema_50.iloc[curr_idx],
                    ema_200.iloc[curr_idx],
                )
                if st == latest_stage:
                    bar_count += 1
                elif st == "S.Bull" and latest_stage == "Bull":
                    bar_count += 1
                else:
                    break

            # Stage ยืนยัน (แบบ D · stage_core) — ฟิลด์เพิ่ม Stage / Bar_Count เดิมไม่แตะ · IPO = ยืนยันเป็น IPO
            if latest_stage == IPO_STAGE:
                conf = {"Stage_Confirmed": IPO_STAGE, "Stage_Pending": None, "Stage_Pending_Days": None,
                        "Bar_Count_Confirmed": None}
            else:
                conf = confirmed_today(raw_stages(p_series, ema_15, ema_50, ema_200, CONFIRM_LOOKBACK))
                conf["Stage_Confirmed"] = conf["Stage_Confirmed"] or latest_stage

            rank_map = {
                "S.Bull": 1,
                "Bull": 2,
                "Accumulation": 3,
                "Recovery": 4,
                "Warning": 5,
                "Distribution": 6,
                "Bear": 7,
                "UNKNOWN": 8,
                IPO_STAGE: 9,
            }

            results.append(
                {
                    "Ticker": ticker,
                    "Stage": latest_stage,
                    "Price": round(p_series.iloc[-1], 2),
                    "EMA50": round(ema_50.iloc[-1], 2),
                    "EMA200": round(ema_200.iloc[-1], 2),
                    "Bar_Count": bar_count,
                    **conf,
                    "ADTV(MB)": round(adtv_mb, 1),
                    "_Rank": rank_map.get(latest_stage, 8),
                }
            )
        except Exception:
            pass

    if results:
        df_final = (
            pd.DataFrame(results)
            .sort_values(by=["_Rank", "ADTV(MB)"], ascending=[True, False])
            .drop(columns=["_Rank"])
        )
        for col in INT_NULLABLE_COLS:
            df_final[col] = pd.to_numeric(df_final[col], errors="coerce").astype("Int64")
        df_final.to_csv(PINE_STAGES_FILE, index=False, encoding="utf-8-sig")

        stages = [
            "S.Bull",
            "Bull",
            "Accumulation",
            "Recovery",
            "Warning",
            "Distribution",
            "Bear",
        ]
        for st in stages:
            df_st = df_final[df_final["Stage"] == st]
            if not df_st.empty:
                print(f"\n🔥 {st} (จำนวน {len(df_st)} ตัว)")
                print(df_st.head(10).drop(columns=["Stage"]).to_string(index=False))
    else:
        print("📉 ไม่มีข้อมูล")


if __name__ == "__main__":
    scan_pine_script_stages()
