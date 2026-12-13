"""Unit test ของ lekkung_core.rs — ข้อมูลสังเคราะห์เท่านั้น (golden จริง: tests/test_rs_golden.py)"""
import numpy as np
import pandas as pd
import pytest

from lekkung_core.rs import (MIN_DAYS, PERIODS, WEIGHTS, group_rank, rs_raw, rs_rating_history,
                             rs_ratings)


def _series(n, start=10.0, step=0.01):
    return pd.Series(start * (1 + step) ** np.arange(n))


def test_constants_unchanged():
    assert PERIODS == [63, 126, 189, 252]
    assert WEIGHTS == [0.4, 0.2, 0.2, 0.2]
    assert MIN_DAYS == 126


def test_short_history_is_none():
    assert rs_raw(_series(125)) is None
    assert rs_raw(_series(126)) is not None


def test_full_history_weighted_average():
    s = _series(300)
    c = s.iloc[-1]
    expected = sum(w * (c - s.iloc[-p]) / s.iloc[-p] for p, w in zip(PERIODS, WEIGHTS)) / 1.0
    assert rs_raw(s) == pytest.approx(expected, abs=1e-15)


def test_partial_history_renormalizes():
    s = _series(200)  # 63, 126, 189 fit · 252 does not
    c = s.iloc[-1]
    used = [(63, 0.4), (126, 0.2), (189, 0.2)]
    expected = sum(w * (c - s.iloc[-p]) / s.iloc[-p] for p, w in used) / 0.8
    assert rs_raw(s) == pytest.approx(expected, abs=1e-15)


def test_ratings_range_top_is_99_and_funds_na():
    raw = pd.Series({f"T{i}": float(i) for i in range(100)} | {"FUND": 1000.0})
    is_fund = pd.Series(raw.index == "FUND", index=raw.index)
    r = rs_ratings(raw, is_fund)
    assert str(r.dtype) == "Int64"
    assert r["T99"] == 99 and r["T0"] >= 1
    assert pd.isna(r["FUND"])
    assert r.drop("FUND").between(1, 99).all()


def test_history_last_day_equals_direct():
    idx = pd.bdate_range("2025-01-01", periods=300)
    rng = np.random.default_rng(0)
    closes = {f"T{i}": pd.Series(np.cumprod(1 + rng.normal(0, 0.02, 300)) * 10, index=idx) for i in range(30)}
    funds = {"T0"}
    hist = rs_rating_history(closes, funds, [idx[-1], idx[-50]])
    raw = pd.Series({t: rs_raw(s) for t, s in closes.items()})
    direct = rs_ratings(raw, pd.Series([t in funds for t in raw.index], index=raw.index))
    assert hist.loc[idx[-1]].astype("Int64").equals(direct.astype("Int64"))
    assert hist.loc[idx[-50]].notna().sum() == 29  # ณ วันนั้น 250 แท่ง ยังได้คะแนนครบ (ลบกองทุน)


def test_group_rank_min_members_filter_and_median():
    ratings = pd.Series({"A": 90, "B": 70, "C": 10, "D": 50, "E": pd.NA}, dtype="Int64")
    groups = {"g1": ["A", "B", "C"], "g2": ["D", "E"], "g3": ["A", "D"]}
    df = group_rank(ratings, groups)
    assert df.loc["g1", "rs_agg"] == 70 and df.loc["g1", "n_rated"] == 3
    assert pd.isna(df.loc["g2", "rs_agg"])          # E ไม่มี RS → เหลือ 1 ตัว < 2
    assert df.loc["g3", "rs_agg"] == 70
    assert df.loc["g1", "rank"] == 1 and df.loc["g3", "rank"] == 1
    liq = group_rank(ratings, groups, members_filter={"A", "C"})
    assert liq.loc["g1", "rs_agg"] == 50 and liq.loc["g1", "n_rated"] == 2
    assert pd.isna(liq.loc["g3", "rs_agg"])


def test_group_rank_bad_agg():
    with pytest.raises(ValueError):
        group_rank(pd.Series(dtype="Int64"), {}, agg="max")
