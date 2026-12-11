"""
calculate_breadth.py
คำนวณ SET Market Breadth (%เหนือ MA10/20/50/200, %ทำ 52W High/Low ใหม่รายวัน),
SET Index OHLCV + FTD/DD markers, market_stage สรุป, และ sparklines (close ย้อนหลัง)
จาก price history ที่ดาวน์โหลดไว้แล้วใน data/history/

เขียนผลเป็น breadth.json และ sparklines.json ไปที่ data/results/output/
(pipeline เดิม - update_stockdesk.bat และ daily-scan.yml - copy *.json จากโฟลเดอร์นี้
ไป stockdesk/data/scans/ อยู่แล้ว ไม่ต้องแก้ path เพิ่ม)

รันต่อท้าย pipeline เดิม (ต่อจาก convert_to_json.py ใน run_all.py scan_scripts)
"""
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import json
from datetime import datetime, timezone, timedelta

import pandas as pd

sys.path.append(str(Path(__file__).resolve().parents[2]))
from tools.core.set_index_source import apply_universe_volume, fetch_set_index_ohlc
from config import (
    HISTORY_DIR,
    RESULTS_DIR,
    BREADTH_MA_PERIODS,
    BREADTH_BACKFILL_DAYS,
    BREADTH_MIN_HISTORY_DAYS,
    NEW_HIGH_LOW_WINDOW,
    SPARKLINE_DAYS,
    SET_INDEX_YF_SYMBOL,
    SET_INDEX_FETCH_PERIOD,
    DD_MIN_DECLINE_PCT,
    FTD_MIN_GAIN_PCT,
    FTD_WINDOW_START_DAY,
    FTD_WINDOW_END_DAY,
    MARKET_STAGE_DD_CORRECTION,
    MARKET_STAGE_DD_PRESSURE,
    MARKET_STAGE_MA50_PRESSURE_PCT,
)

OUTPUT_DIR = RESULTS_DIR / "output"
BKK_TZ = timezone(timedelta(hours=7))
DD_MARKER_LOOKBACK_DAYS = 25  # market_stage ใช้นับ DD ใน 25 session ล่าสุด


def now_iso() -> str:
    return datetime.now(BKK_TZ).strftime("%Y-%m-%dT%H:%M:%S+07:00")


# ─── โหลด price history ทั้ง universe ──────────────────────────────────────────

def load_ticker_close(file_path: Path) -> pd.Series | None:
    """อ่าน history 1 ตัว คืน Close series ที่ index เป็น Date (ตัดทิ้งถ้าประวัติสั้นกว่าเกณฑ์)"""
    df = pd.read_csv(file_path)
    df = df.rename(columns={df.columns[0]: "Date"})
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df["Close"] = pd.to_numeric(df["Close"], errors="coerce")
    df = df.dropna(subset=["Date", "Close"]).set_index("Date").sort_index()
    if len(df) < BREADTH_MIN_HISTORY_DAYS:
        return None
    series = df["Close"]
    series.name = file_path.stem.strip()
    return series


def load_universe_closes(history_dir: Path | None = None) -> dict[str, pd.Series]:
    closes: dict[str, pd.Series] = {}
    for file_path in sorted((history_dir or HISTORY_DIR).glob("*.csv")):
        if file_path.stem == "SET_INDEX":   # Z2: ข้าม SET index ไม่ใช่หุ้น
            continue
        try:
            series = load_ticker_close(file_path)
        except Exception:
            series = None
        if series is not None and not series.empty:
            closes[series.name] = series
    return closes


# ─── SET Index (^SET.BK ไม่เคยถูกเก็บใน data/history ของ pipeline นี้มาก่อน ต้องดึงสด) ──

def read_set_index_csv(set_csv: Path) -> pd.DataFrame | None:
    """SET_INDEX.csv → OHLCV (Date index) · ไม่ครบ (cols ขาด / < 200 แท่ง) → None · อ่านไม่ได้ → raise
    (ไม่ดึงข้อมูลภายนอก — ใช้ร่วมกับ build_market_regime_history.py)"""
    df = pd.read_csv(set_csv)
    df = df.rename(columns={df.columns[0]: "Date"})
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date", "Close"]).set_index("Date").sort_index()
    # ต้องมี columns ที่ downstream ใช้: Open/High/Low/Close/Volume
    need = {"Open", "High", "Low", "Close", "Volume"}
    if need.issubset(df.columns) and len(df) >= 200:
        return df[["Open", "High", "Low", "Close", "Volume"]]
    return None


def fetch_set_index() -> pd.DataFrame:
    # Z2: อ่าน SET_INDEX.csv (จาก 2_download_history) ก่อน — เลี่ยง yfinance rate-limit สด
    set_csv = HISTORY_DIR / "SET_INDEX.csv"
    if set_csv.exists():
        try:
            df = read_set_index_csv(set_csv)
            if df is not None:
                print(f"  ✓ [Breadth] SET Index จาก SET_INDEX.csv: {len(df)} แท่ง")
                return df
            print("  ⚠️ [Breadth] SET_INDEX.csv ไม่ครบ (rows < 200 หรือ cols ขาด) → fallback set_index_source")
        except Exception as e:
            print(f"  ⚠️ [Breadth] อ่าน SET_INDEX.csv ไม่ได้: {e} → fallback set_index_source")

    # fallback: ไม่มี/ใช้ SET_INDEX.csv ไม่ได้ → ใช้แหล่งเดียวกับ 2_download_history (set_index_source:
    # TradingView หลัก) ห้ามดึงเองอีกทาง. Volume = มูลค่าซื้อขายรวม universe เหมือนไฟล์ (ดูหัว set_index_source.py)
    try:
        new, source = fetch_set_index_ohlc(None, SET_INDEX_YF_SYMBOL, SET_INDEX_FETCH_PERIOD)
        if new is None or new.empty:
            raise RuntimeError("no SET index source available")
        df, n_vol = apply_universe_volume(new, HISTORY_DIR)
        if n_vol == 0:
            raise RuntimeError("universe traded value unavailable")
        print(f"  ✓ [Breadth] SET Index จาก {source} (ไม่บันทึกไฟล์): {len(df)} แท่ง")
        return df[["Open", "High", "Low", "Close", "Volume"]]
    except Exception as e:
        print(f"  ❌ [Breadth] SET Index ดึงไม่สำเร็จ: {e}")
        return pd.DataFrame()


FTD_DD_RULE_TEXT = (
    "DD (Distribution Day): SET index ปิดลบ >= {dd_pct}% ด้วย volume มากกว่าวันก่อนหน้า "
    "(นับทุกครั้งที่เข้าเงื่อนไข ไม่ขึ้นกับสถานะ rally attempt). "
    "FTD (Follow-Through Day): เกิดได้เฉพาะวันที่ {win_start}-{win_end} ของ 'rally attempt' "
    "(วันที่ 1 = วันแรกที่ index ปิดบวกหลังวันก่อนหน้าปิดลบ) โดยวันนั้นต้องปิดบวก >= {ftd_pct}% "
    "ด้วย volume มากกว่าวันก่อนหน้า. rally attempt ถือว่าล้มเหลวและเริ่มนับวันที่ 1 ใหม่ ถ้า close "
    "หลุดต่ำกว่า low ของวันที่ 1 ก่อนเกิด FTD. rally attempt หมดอายุเมื่อจบวันที่ {win_end} แล้วยังไม่เกิด FTD: "
    "ถ้าวันที่ {win_end} ปิดลบ วันปิดบวกถัดไปเป็นวันที่ 1 ของ rally attempt ใหม่ ถ้าปิดบวก/ทรงตัว "
    "ต้องรอให้ index ปิดลบก่อน 1 วันจึงเริ่มนับใหม่ (วันที่ขึ้นต่อเนื่องหลังหมดอายุยังนับเป็นรอบเดิม). "
    "หลัง FTD ยืนยันแล้ว จะกลับไปเฝ้าหา rally attempt ใหม่ "
    "อีกครั้งเมื่อ index ปิดลบเป็นวันแรก (pullback ครั้งถัดไป). "
    "หมายเหตุ: เป็นการตีความเกณฑ์ O'Neil แบบย่อของทีมเรา ไม่ใช่สูตรทางการของ IBD "
    "ปรับ threshold ได้ที่ config.py (DD_MIN_DECLINE_PCT / FTD_MIN_GAIN_PCT / FTD_WINDOW_START_DAY / FTD_WINDOW_END_DAY)"
).format(
    dd_pct=DD_MIN_DECLINE_PCT,
    ftd_pct=FTD_MIN_GAIN_PCT,
    win_start=FTD_WINDOW_START_DAY,
    win_end=FTD_WINDOW_END_DAY,
)


# breadth date kept only when at least this share of the usual number of stocks have a real bar
BREADTH_MIN_DAY_SHARE = 0.5


def compute_ftd_dd(set_df: pd.DataFrame) -> list[str | None]:
    return compute_ftd_dd_detail(set_df)[0]


def compute_ftd_dd_detail(set_df: pd.DataFrame) -> tuple[list[str | None], list[int]]:
    """(marker, rally_day) · rally_day[i] = วันที่เท่าไรของ rally attempt ณ แท่ง i (0 = ไม่อยู่ในช่วงนับ)
    — วันที่เกิด FTD คือ rally_day ของแท่งนั้น · scan_rs7 ใช้ฟังก์ชันนี้ (FTD ชุดเดียวของระบบ)"""
    n = len(set_df)
    marker: list[str | None] = [None] * n
    rally_day: list[int] = [0] * n
    close = set_df["Close"].to_numpy()
    low = set_df["Low"].to_numpy()
    vol = set_df["Volume"].to_numpy()

    # searching -> counting -> confirmed | expired
    #   counting: rally attempt day 1..FTD_WINDOW_END_DAY. Ends early (back to searching) when close
    #             undercuts the day-1 low.
    #   expired:  the attempt reached the end of day FTD_WINDOW_END_DAY with no FTD. Without this state the
    #             attempt never ended in a rising market (stuck in counting from 2025-04, day 393 on
    #             2026-11-27, so no FTD could ever fire). A new attempt needs a pullback first (O'Neil: a
    #             rally attempt starts with an up day after a down day), so:
    #               - day FTD_WINDOW_END_DAY closed down -> searching (the next up close is a new day 1)
    #               - it closed up/flat -> expired: wait for the first down close, then searching. The days
    #                 that keep rising right after expiry belong to the old attempt and never start a new one.
    state = "searching"
    day1_low = None
    day_count = 0

    for i in range(1, n):
        pct_chg = (close[i] - close[i - 1]) / close[i - 1] * 100
        higher_vol = vol[i] > vol[i - 1]

        if pct_chg <= -DD_MIN_DECLINE_PCT and higher_vol:
            marker[i] = "DD"

        if state == "searching":
            if close[i] > close[i - 1]:
                state = "counting"
                day1_low = low[i]
                day_count = 1
                rally_day[i] = 1
        elif state == "counting":
            day_count += 1
            rally_day[i] = day_count
            if close[i] < day1_low:
                state = "searching"
                day1_low = None
                day_count = 0
            elif (
                FTD_WINDOW_START_DAY <= day_count <= FTD_WINDOW_END_DAY
                and pct_chg >= FTD_MIN_GAIN_PCT
                and higher_vol
            ):
                marker[i] = "FTD"
                state = "confirmed"
            elif day_count >= FTD_WINDOW_END_DAY:
                state = "searching" if close[i] < close[i - 1] else "expired"
                day1_low = None
                day_count = 0
        elif state in ("confirmed", "expired"):
            if close[i] < close[i - 1]:
                state = "searching"

    return marker, rally_day


# ─── Breadth stats (%เหนือ MA, %52W high/low ใหม่) ─────────────────────────────

def _rolling_own_bars(close_df: pd.DataFrame, window: int, how: str) -> pd.DataFrame:
    """rolling mean/max/min of each stock over its OWN bars, put back on the date grid.
    A stock with no bar on some date (missing-data day, trading_calendar.missing_data_days) has a NaN
    there; rolling over the date grid would then blank its MA for `window` dates afterwards. Without
    such gaps the result is identical to close_df.rolling(window, min_periods=window)."""
    cols = {}
    for c in close_df.columns:
        own = close_df[c].dropna().rolling(window, min_periods=window)
        cols[c] = getattr(own, how)().reindex(close_df.index)
    return pd.DataFrame(cols, index=close_df.index)


def compute_breadth_matrix(close_df: pd.DataFrame) -> pd.DataFrame:
    result = pd.DataFrame(index=close_df.index)

    for period in BREADTH_MA_PERIODS:
        ma = _rolling_own_bars(close_df, period, "mean")
        valid = ma.notna() & close_df.notna()
        denom = valid.sum(axis=1)
        numer = ((close_df > ma) & valid).sum(axis=1)
        result[f"pct_above_ma{period}"] = (numer / denom * 100).round(2)
        result[f"denom_ma{period}"] = denom

    roll_max = _rolling_own_bars(close_df, NEW_HIGH_LOW_WINDOW, "max")
    roll_min = _rolling_own_bars(close_df, NEW_HIGH_LOW_WINDOW, "min")
    valid_hl = roll_max.notna() & close_df.notna()
    denom_hl = valid_hl.sum(axis=1)
    result["pct_new_52wh"] = (((close_df >= roll_max) & valid_hl).sum(axis=1) / denom_hl * 100).round(2)
    result["pct_new_52wl"] = (((close_df <= roll_min) & valid_hl).sum(axis=1) / denom_hl * 100).round(2)
    result["denom_52w"] = denom_hl

    return result


def breadth_frames(closes: dict[str, pd.Series], set_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """SET + ราคาปิดทั้ง universe → (set_df + คอลัมน์ marker ตัดวันข้อมูลบางแล้ว, breadth matrix วันเดียวกัน,
    วันที่ถูกตัด) · ใช้ร่วมระหว่าง main() (breadth.json) กับ build_market_regime_history.py (ไฟย้อนหลังทุกวัน)"""
    marker = compute_ftd_dd(set_df)
    set_df = set_df.copy()
    set_df["marker"] = marker

    close_df = pd.concat(closes, axis=1).sort_index()
    close_df = close_df.reindex(set_df.index)  # บังคับ align วันที่ให้ตรงกับ SET Index ทุกกราฟ

    valid_rows = close_df.notna().any(axis=1)
    # a date where most stocks have no real bar (missing-data day whose copy rows were dropped, e.g.
    # 2025-10-07) would give a breadth reading from a handful of stocks → leave that date out
    n_bars = close_df.notna().sum(axis=1)
    usual = n_bars.rolling(21, center=True, min_periods=1).median()
    thin = valid_rows & (n_bars < BREADTH_MIN_DAY_SHARE * usual)
    thin_dates = [d.strftime("%Y-%m-%d") for d in close_df.index[thin]]
    close_df = close_df[valid_rows & ~thin]
    set_df = set_df.loc[close_df.index]
    return set_df, compute_breadth_matrix(close_df), thin_dates


def classify_market_stage(breadth_tail: pd.DataFrame, marker_tail: list[str | None]) -> dict:
    dd_count_25d = sum(1 for m in marker_tail[-DD_MARKER_LOOKBACK_DAYS:] if m == "DD")
    pct_ma50_today = breadth_tail["pct_above_ma50"].iloc[-1]
    pct_ma50_today = None if pd.isna(pct_ma50_today) else float(pct_ma50_today)

    if dd_count_25d >= MARKET_STAGE_DD_CORRECTION:
        stage = "Correction"
    elif dd_count_25d >= MARKET_STAGE_DD_PRESSURE or (
        pct_ma50_today is not None and pct_ma50_today < MARKET_STAGE_MA50_PRESSURE_PCT
    ):
        stage = "Under Pressure"
    else:
        stage = "Uptrend"

    rule_text = (
        f"stage = 'Correction' ถ้า dd_count_25d >= {MARKET_STAGE_DD_CORRECTION}; "
        f"'Under Pressure' ถ้า dd_count_25d >= {MARKET_STAGE_DD_PRESSURE} หรือ "
        f"pct_above_ma50 วันล่าสุด < {MARKET_STAGE_MA50_PRESSURE_PCT}%; มิฉะนั้น 'Uptrend'. "
        "เกณฑ์นี้เป็นการตีความของทีมเรา ปรับได้ที่ config.py "
        "(MARKET_STAGE_DD_CORRECTION / MARKET_STAGE_DD_PRESSURE / MARKET_STAGE_MA50_PRESSURE_PCT)"
    )

    return {
        "stage": stage,
        "dd_count_25d": dd_count_25d,
        "pct_above_ma50_today": pct_ma50_today,
        "rule": rule_text,
    }


# ─── Sparklines ─────────────────────────────────────────────────────────────

def build_sparklines(closes: dict[str, pd.Series]) -> dict[str, list[float]]:
    out = {}
    for ticker, series in closes.items():
        tail = series.dropna().tail(SPARKLINE_DAYS)
        out[ticker] = [round(float(v), 3) for v in tail.tolist()]
    return out


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    OUTPUT_DIR.mkdir(exist_ok=True)

    print("📉 [Breadth] กำลังโหลด price history ทั้ง universe...")
    closes = load_universe_closes()
    print(f"  ✓ universe: {len(closes)} ticker (>= {BREADTH_MIN_HISTORY_DAYS} วัน)")

    if not closes:
        print("❌ [Breadth] ไม่พบ ticker ที่มีประวัติพอ ข้ามการคำนวณ")
        return

    print(f"📉 [Breadth] กำลังโหลด SET Index ({SET_INDEX_YF_SYMBOL})...")
    set_df = fetch_set_index()
    if set_df.empty:
        print("❌ [Breadth] ดึง SET Index ไม่สำเร็จ ข้ามการคำนวณ")
        return
    print(f"  ✓ SET Index: {len(set_df)} แท่ง ({set_df.index[0].date()} - {set_df.index[-1].date()})")

    set_df, breadth_df, thin_dates = breadth_frames(closes, set_df)
    if thin_dates:
        print(f"  ⚠️ [Breadth] ข้าม {len(thin_dates)} วันที่หุ้นมีข้อมูลจริงไม่ถึง {BREADTH_MIN_DAY_SHARE:.0%} ของปกติ: "
              + ", ".join(thin_dates))

    market_stage = classify_market_stage(breadth_df, set_df['marker'].tolist())
    print(f"  ✓ market_stage: {market_stage['stage']} (DD 25d: {market_stage['dd_count_25d']}, "
          f"%>MA50: {market_stage['pct_above_ma50_today']})")

    tail_n = min(BREADTH_BACKFILL_DAYS, len(set_df))
    set_tail = set_df.tail(tail_n)
    breadth_tail = breadth_df.tail(tail_n)

    set_index_records = []
    for d, row in set_tail.iterrows():
        set_index_records.append({
            "date": d.strftime("%Y-%m-%d"),
            "open": round(float(row["Open"]), 2),
            "high": round(float(row["High"]), 2),
            "low": round(float(row["Low"]), 2),
            "close": round(float(row["Close"]), 2),
            "volume": int(row["Volume"]),
            # compute_ftd_dd() only ever assigns None/"DD"/"FTD", but pandas
            # can silently upcast an object column of None+str to float64/NaN
            # during a later reindex/concat depending on the pandas version -
            # confirmed happening on the CI runner's pinned version but not
            # locally, which let a bare `NaN` token (invalid JSON - Python's
            # json module writes it anyway unless allow_nan=False) reach
            # breadth.json and break every Vercel build importing it as a
            # module (2026-07-21 incident). pd.isna() catches None either way.
            "marker": None if pd.isna(row["marker"]) else row["marker"],
        })

    breadth_records = []
    for d, row in breadth_tail.iterrows():
        rec = {"date": d.strftime("%Y-%m-%d")}
        for period in BREADTH_MA_PERIODS:
            v = row[f"pct_above_ma{period}"]
            rec[f"pct_above_ma{period}"] = None if pd.isna(v) else float(v)
            rec[f"denom_ma{period}"] = int(row[f"denom_ma{period}"])
        for key in ("pct_new_52wh", "pct_new_52wl"):
            v = row[key]
            rec[key] = None if pd.isna(v) else float(v)
        rec["denom_52w"] = int(row["denom_52w"])
        breadth_records.append(rec)

    out = {
        "generated_at": now_iso(),
        "universe": {
            "count": len(closes),
            "min_history_days": BREADTH_MIN_HISTORY_DAYS,
            "note": "ticker ที่มีข้อมูลราคาปิดย้อนหลัง >= min_history_days วัน ใน data/history/ "
                    "(universe เดียวกับที่ scan_*.py อื่นๆ ใช้กรอง MIN_HISTORY_DAYS)",
        },
        "config": {
            "ma_periods": BREADTH_MA_PERIODS,
            "new_high_low_window": NEW_HIGH_LOW_WINDOW,
            "dd_min_decline_pct": DD_MIN_DECLINE_PCT,
            "ftd_min_gain_pct": FTD_MIN_GAIN_PCT,
            "ftd_window_start_day": FTD_WINDOW_START_DAY,
            "ftd_window_end_day": FTD_WINDOW_END_DAY,
        },
        "ftd_dd_rule": FTD_DD_RULE_TEXT,
        "market_stage": market_stage,
        "set_index": set_index_records,
        "breadth": breadth_records,
    }

    # allow_nan=False turns any future stray NaN/Infinity into a loud crash
    # right here in the pipeline log, instead of writing invalid JSON that
    # only surfaces hours later as a broken Vercel build with no obvious
    # link back to this script (exactly what happened 2026-07-21).
    out_path = OUTPUT_DIR / "breadth.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(f"  ✓ breadth.json: {len(breadth_records)} วัน, {out_path.stat().st_size / 1024:.1f} KB")

    print("📉 [Breadth] กำลังสร้าง sparklines...")
    sparklines = build_sparklines(closes)
    sparklines_out = {
        "generated_at": now_iso(),
        "days": SPARKLINE_DAYS,
        "data": sparklines,
    }
    spark_path = OUTPUT_DIR / "sparklines.json"
    spark_path.write_text(json.dumps(sparklines_out, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    print(f"  ✓ sparklines.json: {len(sparklines)} ticker, {spark_path.stat().st_size / 1024:.1f} KB")


if __name__ == "__main__":
    main()
