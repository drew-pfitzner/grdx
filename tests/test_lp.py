"""Step 5 tests: EziGrade's .lpx solved by HiGHS, and the variable-slope grid designer."""
import time

import numpy as np
import pytest

from grdx import design as plane
from grdx import project
from grdx.lpgrid import NoAnswer
from grdx.lpx import LP, _terms
from grdx.readers import Points, read_ezigrade
from grdx.sections import Sections, replay
from grdx.surface import Surface

SQ = [(400050, 6200050), (400350, 6200050), (400350, 6200350), (400050, 6200350)]
LPX = project.SURVEY_DIR / "wpn - design 1.lpx"
EZ = project.SURVEY_DIR / "test design export.ezigrade"
need = pytest.mark.skipif(not LPX.exists(), reason="WPN survey folder not on this machine")


def surf_of(fn, k=4000, seed=1):
    rng = np.random.default_rng(seed)
    e, n = 400000 + rng.uniform(0, 400, k), 6200000 + rng.uniform(0, 400, k)
    return Surface(Points(e, n, fn(e - 400000, n - 6200000, rng)))


def wavy(x, y, r):          # falls ~0.2 % north, with bumps up to ±0.15 m
    return 100 - 0.002 * y + 0.15 * np.sin(x / 40) * np.cos(y / 55)


LPS = {"method": "lp", "bearing": 0.0, "spacing": 5.0}


def test_lpx_terms():
    assert _terms("+-0.5 X1 + 0.5 Y1 + -0.01 + C0") == ({"X1": -0.5, "Y1": 0.5, "C0": 1.0}, -0.01)
    assert _terms(" 20 X2 -25 Y2 +20 X3") == ({"X2": 20.0, "Y2": -25.0, "X3": 20.0}, 0.0)


@need
def test_ezigrade_lpx_matches_ezigrade():
    lp = LP(LPX)
    res = lp.solve()
    assert res.status == 0
    r = lp.result(res)
    assert len(r["pt"]) == 261 and lp.balance_rows() == [1.2, 1.4]
    assert r["cut"].max() <= 0.300 + 1e-9 and abs(r["grade_min"] - 0.0002) < 1e-9
    assert abs(r["cut_m3"] / r["fill_m3"] - 1.4) < 1e-4      # objective weights ≈ balance-row weights
    # EziGrade's own design = this solution lowered ~3 mm and rounded to the mm
    eg = read_ezigrade(EZ)
    ix = {int(p): i for i, p in enumerate(eg.pt)}
    k = np.array([ix[p] for p in r["pt"]])
    gap = (r["cut"] - r["fill"]) - (eg.z[k] - eg.design[k])
    assert -0.0045 < gap.min() and gap.max() < -0.0025


def test_flat_limits_on_a_plane_move_nothing():
    s = surf_of(lambda x, y, r: 100 - 0.002 * y)                  # 0.2 % north
    rec, g, d = plane.solve(s, SQ, {**LPS, "main_min": 0.1, "main_max": 0.3})
    assert rec["stats"]["cut_m3"] + rec["stats"]["fill_m3"] < 5
    assert abs(rec["main_pct"] - 0.2) < 1e-3


def test_limits_hold():
    s = surf_of(wavy)
    st = {**LPS, "main_min": 0.1, "main_max": 0.3, "cross_min": -0.05, "cross_max": 0.05, "smooth": 0.1,
          "max_cut": 0.15, "max_fill": 0.15, "ratio": 1.3}
    rec, g, d = plane.solve(s, SQ, st)
    t = rec["stats"]
    assert t["max_cut"] <= 0.15 + 1e-6 and t["max_fill"] <= 0.15 + 1e-6
    assert abs(t["ratio"] - 1.3) < 2e-3
    lo, hi = rec["got"]["main"]
    assert lo >= 0.1 - 1e-6 and hi <= 0.3 + 1e-6
    lo, hi = rec["got"]["cross"]
    assert lo >= -0.05 - 1e-6 and hi <= 0.05 + 1e-6
    # every 5 m step downhill falls at least the min grade (bilinear keeps the knot falls)
    fall = (d[:, :-1] - d[:, 1:]) / 5 * 100
    assert np.nanmin(fall) >= 0.1 - 1e-6
    # less dirt than the best-fit plane (the plane is one of the LP's choices)
    b, _, _ = plane.solve(s, SQ, {"method": "bestfit", "bearing": 0.0, "ratio": 1.3})
    free, _, _ = plane.solve(s, SQ, {**LPS, "main_min": None, "main_max": None, "cross_min": None,
                                     "cross_max": None, "smooth": None, "ratio": 1.3})
    assert free["stats"]["cut_m3"] < b["stats"]["cut_m3"]


def test_import_export():
    s = surf_of(wavy)
    base, g, _ = plane.solve(s, SQ, {**LPS, "ratio": 1.4})
    imp, _, _ = plane.solve(s, SQ, {**LPS, "ratio": 1.4, "import_m3": 500})
    exp, _, _ = plane.solve(s, SQ, {**LPS, "ratio": 1.4, "import_m3": -500})
    for r, want in ((base, 0), (imp, 500), (exp, -500)):
        t = r["stats"]
        assert abs(1.4 * t["fill_m3"] - t["cut_m3"] - want) < 3         # cut + import = ratio × fill


def test_no_answer_says_so():
    s = surf_of(wavy)
    with pytest.raises(NoAnswer, match="No design fits"):
        plane.solve(s, SQ, {**LPS, "main_min": 0.2, "main_max": 0.2, "cross_min": 0, "cross_max": 0,
                            "max_cut": 0.01, "max_fill": 0.01})


def test_saved_heights_survive_replay(tmp_path):
    S, s = Sections(tmp_path), surf_of(wavy)
    a = S.add(SQ, "A")
    rec, g, d = plane.solve(s, SQ, {**LPS, "smooth": 0.1})
    S.set_design(a, rec, g, d)
    saved = S.all()[a]["design"]
    f = tmp_path / "history" / "grids" / saved["grid"]
    assert f.exists() and "Variable slope" in S.log.events()[-1]["label"]
    g2, d2 = plane.rebuild(s, SQ, saved)
    assert np.allclose(d2[g2.mask], d[g.mask])
    # a reset area on top of a variable design still works
    rec2, g3, d3 = plane.with_reset(s, SQ, saved, {"poly": [(400100, 6200100), (400200, 6200100), (400200, 6200200)]})
    assert rec2["grid"] == saved["grid"] and rec2["stats"]["cut_m3"] != saved["stats"]["cut_m3"]


def test_speed_preview_and_full():
    # 50 ha square, wavy ground. Targets: preview (20 m) < 1 s, full 5 m < 10 s
    k = 707
    sq = [(400000, 6200000), (400000 + k, 6200000), (400000 + k, 6200000 + k), (400000, 6200000 + k)]
    rng = np.random.default_rng(3)
    e, n = 400000 + rng.uniform(-10, k + 10, 30000), 6200000 + rng.uniform(-10, k + 10, 30000)
    s = Surface(Points(e, n, wavy(e - 400000, n - 6200000, rng) + 0.02 * rng.standard_normal(len(e))))
    t = time.perf_counter()
    plane.solve(s, sq, {**LPS, "spacing": 20.0})
    assert time.perf_counter() - t < 1.0
    t = time.perf_counter()
    rec, g, d = plane.solve(s, sq, LPS)
    assert rec["stats"]["ha"] > 49 and time.perf_counter() - t < 10.0


def test_two_stage_equals_one_solve(monkeypatch):
    from grdx import lpgrid
    s = surf_of(wavy)
    st = {**LPS, "smooth": 0.1, "max_cut": 0.15, "max_fill": 0.15, "cross_min": -0.05, "cross_max": 0.05}
    two, g, d2 = plane.solve(s, SQ, st)
    assert two["rounds"] >= 2
    monkeypatch.setattr(lpgrid, "TWO_STAGE_MIN", 10**9)
    one, _, d1 = plane.solve(s, SQ, st)
    assert one["rounds"] == 1
    assert abs(two["stats"]["cut_m3"] - one["stats"]["cut_m3"]) <= 2      # same optimum (to rounding)
