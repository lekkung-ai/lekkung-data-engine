"""Golden test ของ lekkung_core.rs กับข้อมูลจริงจาก data_engine CI (สเปก pilot RS ranking ข้อ 3.3)

ข้อมูลจริงอยู่นอก repo นี้ (public): lekkung-ai/group-rotation (private) tests/core_golden/<วัน>/
ชี้ด้วย LEKKUNG_CORE_GOLDEN_DIR · ไม่ตั้ง = skip ทั้งไฟล์ · มาจาก step "Capture lekkung-core RS golden" ใน daily-scan.yml:
  closes.parquet   ticker, seq, date, close — ราคาที่ 3_calculate_rs.py ส่งเข้า rs_raw
  exclude.txt      กองทุน/REIT (ไม่จัดอันดับ)
  expected_rs.csv  Ticker, RS_Raw (repr), RS_Rating — rs_ranking.csv ของรอบนั้น
  env.txt / meta.json  เวอร์ชัน python/pandas/numpy ของรอบนั้น
เกณฑ์: RS_Rating ตรง 100% (รวมตัวที่เป็น <NA>) · RS_Raw ต่างได้ ≤ 1e-12 · ชุด ticker ที่ได้คะแนนต้องเท่ากัน
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from lekkung_core.rs import rs_rating_history, rs_ratings, rs_raw

GOLDEN = Path(os.environ["LEKKUNG_CORE_GOLDEN_DIR"]) if os.environ.get("LEKKUNG_CORE_GOLDEN_DIR") else None
DAYS = sorted(p for p in GOLDEN.iterdir() if p.is_dir() and (p / "expected_rs.csv").exists()) if GOLDEN and GOLDEN.exists() else []
RAW_TOL = 1e-12
ARCHIVE_RAW_TOL = 1e-10  # stockdesk rs_ranking.json ปัด RS_Raw เหลือ 10 ตำแหน่ง (คลาดได้ ≤ 5e-11)
ARCHIVE_URL = "https://raw.githubusercontent.com/lekkung-ai/lekkung-stockdesk/main/data/history/{day}/rs_ranking.json"

pytestmark = pytest.mark.skipif(not DAYS, reason="ไม่ได้ตั้ง LEKKUNG_CORE_GOLDEN_DIR หรือไม่มี golden")


def _load(day: Path):
    df = pd.read_parquet(day / "closes.parquet").sort_values(["ticker", "seq"], kind="stable")
    exclude = {t.strip() for t in (day / "exclude.txt").read_text(encoding="utf-8").splitlines() if t.strip()}
    exp = pd.read_csv(day / "expected_rs.csv", dtype={"Ticker": str, "RS_Raw": str}, keep_default_na=False)
    exp["RS_Raw"] = [float(x) if x != "" else np.nan for x in exp["RS_Raw"]]
    exp["RS_Rating"] = pd.to_numeric(exp["RS_Rating"].replace("", np.nan)).astype("Int64")
    exp = exp.set_index("Ticker")
    meta = json.loads((day / "meta.json").read_text(encoding="utf-8"))
    return df, exclude, exp, meta


def _compute(df, exclude):
    raws = {}
    for t, g in df.groupby("ticker", sort=False):
        r = rs_raw(pd.Series(g["close"].to_numpy(dtype="float64")))
        if r is not None:
            raws[str(t)] = r
    raw = pd.Series(raws)
    return raw, rs_ratings(raw, pd.Series([t.upper() in exclude for t in raw.index], index=raw.index))


@pytest.mark.parametrize("day", DAYS, ids=lambda p: p.name)
def test_env_matches_capture(day):
    """ล็อกเวอร์ชัน: pandas/numpy/python minor ต้องตรงกับรอบที่เก็บ golden"""
    _, _, _, meta = _load(day)
    assert pd.__version__ == meta["pandas"], f"pandas {pd.__version__} != golden {meta['pandas']}"
    assert np.__version__ == meta["numpy"], f"numpy {np.__version__} != golden {meta['numpy']}"
    env_py = (day / "env.txt").read_text(encoding="utf-8").splitlines()[0].replace("# python ", "")
    assert ".".join(env_py.split(".")[:2]) == f"{sys.version_info.major}.{sys.version_info.minor}"
    assert meta["selfcheck"]["ok"], f"self-check ใน CI ไม่ผ่าน: {meta['selfcheck']}"


@pytest.mark.parametrize("day", DAYS, ids=lambda p: p.name)
def test_rs_matches_golden(day):
    df, exclude, exp, _ = _load(day)
    raw, rating = _compute(df, exclude)
    assert set(raw.index) == set(exp.index), (
        f"ticker ต่าง: ขาด {sorted(set(exp.index) - set(raw.index))[:10]} เกิน {sorted(set(raw.index) - set(exp.index))[:10]}")
    diff = (raw - exp["RS_Raw"].reindex(raw.index)).abs()
    print(f"{day.name}: n={len(raw)} max|ΔRS_Raw|={diff.max():.3g}")
    assert diff.max() <= RAW_TOL, f"RS_Raw ต่างเกิน {RAW_TOL}: {diff.sort_values().tail(5).to_dict()}"
    got, want = rating.reindex(exp.index), exp["RS_Rating"]
    bad = [t for t in exp.index if not ((pd.isna(got[t]) and pd.isna(want[t])) or got[t] == want[t])]
    assert not bad, f"RS_Rating ไม่ตรง {len(bad)} ตัว: {bad[:10]}"


@pytest.mark.parametrize("day", DAYS, ids=lambda p: p.name)
def test_history_last_day_matches_golden(day):
    df, exclude, exp, _ = _load(day)
    if df["date"].isna().any():
        pytest.skip("บาง ticker ไม่มีวันที่ใน closes.parquet")
    closes = {str(t): pd.Series(g["close"].to_numpy(dtype="float64"), index=pd.to_datetime(g["date"]))
              for t, g in df.groupby("ticker", sort=False)}
    as_of = max(s.index[-1] for s in closes.values())
    hist = rs_rating_history(closes, exclude, [as_of]).iloc[-1]
    got, want = hist.reindex(exp.index), exp["RS_Rating"]
    bad = [t for t in exp.index if not ((pd.isna(got[t]) and pd.isna(want[t])) or got[t] == want[t])]
    assert not bad, f"rs_rating_history วันสุดท้ายไม่ตรง {len(bad)} ตัว: {bad[:10]}"


@pytest.mark.skipif(os.environ.get("GOLDEN_ARCHIVE_CHECK") != "1", reason="ตั้ง GOLDEN_ARCHIVE_CHECK=1 เพื่อเทียบ archive")
@pytest.mark.parametrize("day", DAYS, ids=lambda p: p.name)
def test_golden_matches_stockdesk_archive(day):
    """expected_rs.csv ต้องตรง stockdesk/data/history/<วัน>/rs_ranking.json (ที่ขึ้นเว็บจริง) ทุกแถว
    RS_Rating ต้องตรงทุกตัว · RS_Raw ใน archive ปัด 10 ตำแหน่ง จึงใช้ ARCHIVE_RAW_TOL"""
    _, _, exp, meta = _load(day)
    with urllib.request.urlopen(ARCHIVE_URL.format(day=meta["as_of"]), timeout=30) as r:
        rows = json.load(r)
    arc = {str(x["Ticker"]): x for x in rows}
    assert set(arc) == set(exp.index)
    bad = []
    for t, row in exp.iterrows():
        a = arc[t]
        ra = a.get("RS_Rating")
        if (pd.isna(row["RS_Rating"]) != (ra is None)) or (ra is not None and int(ra) != int(row["RS_Rating"])):
            bad.append(t)
        elif a.get("RS_Raw") is not None and abs(float(a["RS_Raw"]) - row["RS_Raw"]) > ARCHIVE_RAW_TOL:
            bad.append(t)
    assert not bad, f"ไม่ตรง archive {len(bad)} ตัว: {bad[:10]}"
