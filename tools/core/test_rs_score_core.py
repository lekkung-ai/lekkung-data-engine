"""ขั้น 3 ของ pilot core: tools/core/rs_score.py ใช้สูตรจาก lekkung_core (packages/core) + สูตรสำรอง legacy
+ health_check H19 — ไม่ต่อเครือข่าย · ไม่รัน pipeline จริง

    pip install --no-deps ./packages/core
    python -m pytest tools/core/test_rs_score_core.py
"""
import ast
import builtins
import importlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.core import _rs_score_legacy as legacy  # noqa: E402
from tools.core import rs_score  # noqa: E402

lekkung_core = pytest.importorskip("lekkung_core", reason="ติดตั้งก่อน: pip install --no-deps ./packages/core")
from lekkung_core import rs as core_rs  # noqa: E402


def _health_check():
    spec = importlib.util.spec_from_file_location("health_check_h19", ROOT / "scripts" / "health_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fn_bodies(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = {}
    for n in tree.body:
        if isinstance(n, ast.FunctionDef):
            body = n.body[1:] if (n.body and isinstance(n.body[0], ast.Expr)
                                  and isinstance(getattr(n.body[0], "value", None), ast.Constant)) else n.body
            out[n.name] = [ast.dump(b) for b in body]
    return out


def test_rs_score_uses_lekkung_core():
    assert rs_score.RS_IMPL == "lekkung_core " + lekkung_core.__version__
    assert rs_score.rs_raw is core_rs.rs_raw
    assert rs_score.rs_ratings is core_rs.rs_ratings
    assert (rs_score.PERIODS, rs_score.WEIGHTS, rs_score.MIN_DAYS) == (core_rs.PERIODS, core_rs.WEIGHTS, core_rs.MIN_DAYS)


def test_legacy_is_same_formula_as_core():
    """สูตรสำรองต้องเหมือน core ทุกคำสั่ง (ไม่นับ docstring) → fallback ให้ตัวเลขเท่าเดิม"""
    leg = _fn_bodies(ROOT / "tools" / "core" / "_rs_score_legacy.py")
    core = _fn_bodies(Path(core_rs.__file__))
    for name in ("rs_raw", "rs_ratings"):
        assert leg[name] == core[name], name
    assert (legacy.PERIODS, legacy.WEIGHTS, legacy.MIN_DAYS) == (core_rs.PERIODS, core_rs.WEIGHTS, core_rs.MIN_DAYS)


def test_legacy_and_core_give_identical_numbers():
    rng = np.random.default_rng(7)
    raws_l, raws_c = {}, {}
    for i, n in enumerate([100, 126, 150, 189, 200, 252, 300, 400] * 5):
        s = pd.Series(np.cumprod(1 + rng.normal(0, 0.02, n)) * 10)
        a, b = legacy.rs_raw(s), core_rs.rs_raw(s)
        assert a == b
        if a is not None:
            raws_l[f"T{i}"], raws_c[f"T{i}"] = a, b
    raw = pd.Series(raws_l)
    fund = pd.Series([i % 7 == 0 for i in range(len(raw))], index=raw.index)
    pd.testing.assert_series_equal(legacy.rs_ratings(raw, fund), core_rs.rs_ratings(pd.Series(raws_c), fund))


def test_fallback_when_core_missing(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "lekkung_core" or name.startswith("lekkung_core."):
            raise ImportError("simulated: lekkung-core not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    try:
        mod = importlib.reload(rs_score)
        assert mod.RS_IMPL == "legacy"
        assert mod.rs_raw is legacy.rs_raw
    finally:
        monkeypatch.setattr(builtins, "__import__", real_import)
        importlib.reload(rs_score)
    assert rs_score.RS_IMPL.startswith("lekkung_core ")


def test_record_rs_impl_merges(tmp_path):
    p = tmp_path / "meta" / "core_status.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"core_install": "success", "core_source": "packages/core@abc1234"}), encoding="utf-8")
    rs_score.record_rs_impl(p)
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d == {"core_install": "success", "core_source": "packages/core@abc1234", "rs_impl": rs_score.RS_IMPL}
    q = tmp_path / "new" / "core_status.json"  # ไม่มีไฟล์เดิม (รันในเครื่อง) ก็เขียนได้
    rs_score.record_rs_impl(q)
    assert json.loads(q.read_text(encoding="utf-8")) == {"rs_impl": rs_score.RS_IMPL}


@pytest.mark.parametrize("content,non_trading,ok", [
    ({"core_install": "success", "rs_impl": "lekkung_core 0.1.0"}, False, True),
    ({"core_install": "success"}, True, True),
    ({"core_install": "success"}, False, False),
    ({"core_install": "failure", "rs_impl": "legacy"}, False, False),
    ({"core_install": "success", "rs_impl": "legacy"}, False, False),
    (None, False, False),
])
def test_health_check_h19(tmp_path, content, non_trading, ok):
    hc = _health_check()
    p = tmp_path / "core_status.json"
    if content is not None:
        p.write_text(json.dumps(content), encoding="utf-8")
    (res,) = hc.check_h19(p, non_trading)
    assert res[0] == "H19" and res[2] is ok, res
