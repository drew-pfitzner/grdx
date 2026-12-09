"""Step 4 tests: set-slope and best-fit planes, cut/fill balance at a ratio, design events."""
import time

import numpy as np
import pytest

from grdx import design as plane
from grdx import project
from grdx.readers import Points
from grdx.sections import Sections
from grdx.surface import Surface

SQ = [(400050, 6200050), (400350, 6200050), (400350, 6200350), (400050, 6200350)]
need = pytest.mark.skipif(not project.SURVEY_DIR.exists(), reason="WPN survey folder not on this machine")


def surf_of(fn, k=4000, seed=1):
    rng = np.random.default_rng(seed)
    e, n = 400000 + rng.uniform(0, 400, k), 6200000 + rng.uniform(0, 400, k)
    return Surface(Points(e, n, fn(e - 400000, n - 6200000, rng)))


def test_bestfit_on_a_plane_moves_no_dirt():
    # falls 0.15 % to the north-east (45°) and nothing else
    s = surf_of(lambda x, y, r: 100 - 0.0015 * (x + y) / np.sqrt(2))
    rec, g, d = plane.solve(s, SQ, {"method": "bestfit"})
    assert abs(rec["bearing"] - 45) < 0.05
    assert abs(rec["main_pct"] - 0.15) < 1e-4 and abs(rec["cross_pct"]) < 1e-4
    assert rec["stats"]["cut_m3"] + rec["stats"]["fill_m3"] < 1


def test_cross_slope_sign():
    # bearing 0 (north); falls 0.2 % to the east = to the right when facing downhill
    s = surf_of(lambda x, y, r: 100 - 0.001 * y - 0.002 * x)
    rec, *_ = plane.solve(s, SQ, {"method": "bestfit", "bearing": 0})
    assert abs(rec["main_pct"] - 0.1) < 1e-4 and abs(rec["cross_pct"] - 0.2) < 1e-4


@pytest.mark.parametrize("ratio", [1.0, 1.4, 2.0])
def test_balance_hits_the_ratio(ratio):
    s = surf_of(lambda x, y, r: 100 - 0.001 * y + 0.15 * np.sin(x / 40) + r.normal(0, 0.03, len(x)))
    rec, g, d = plane.solve(s, SQ, {"method": "plane", "main_pct": 0.05, "cross_pct": 0.02, "bearing": 10, "ratio": ratio})
    st = rec["stats"]
    assert abs(st["cut_m3"] / st["fill_m3"] - ratio) < 0.002
    # the saved record rebuilds the same heights
    assert np.allclose(plane.heights(rec, g.e[g.mask], g.n[g.mask]), d[g.mask], atol=1e-4)


def test_design_events_and_stale(tmp_path):
    s = surf_of(lambda x, y, r: 100 - 0.001 * y)
    secs = Sections(tmp_path)
    sid = secs.add(SQ, "A")
    rec, g, d = plane.solve(s, SQ, {"method": "bestfit"})
    secs.set_design(sid, rec, g, d)
    assert secs.all()[sid]["design"]["h"] == rec["h"] and (tmp_path / "results" / f"{sid}.npz").exists()
    secs.edit(sid, SQ[:3])
    dz = secs.all()[sid]["design"]
    assert dz["stale"] and rec.get("stale") is None          # replay never changes the logged record
    rec2, *_ = plane.solve(s, SQ[:3], dz)                     # re-solve keeps the auto bearing
    assert rec2["auto_bearing"]


@need
def test_wpn_fields_speed():
    from grdx.readers import read_ezigrade
    pts = project.load_points(project.PROJECTS / "WPN")
    s = Surface(pts)
    f = read_ezigrade(project.SURVEY_DIR / "test design export.ezigrade").fields
    for k, poly in f.items():
        t = time.perf_counter()
        rec, *_ = plane.solve(s, poly, {"method": "bestfit"})
        assert time.perf_counter() - t < 1.0
        assert abs(rec["stats"]["ratio"] - 1.4) < 0.01


def test_balance_weights_and_import():
    """Step 16: each cell can count w times (its blend share), and an import moves the balance."""
    import numpy as np
    from grdx.design import balance
    r = np.linspace(-1, 1, 201)
    h = balance(r, 1.3)
    cut, fill = np.maximum(r - h, 0).sum(), np.maximum(h - r, 0).sum()
    assert abs(cut - 1.3 * fill) < 1e-4
    w = np.where(np.arange(201) < 20, 4.0, 1.0)            # the low cells carry a blend
    h = balance(r, 1.3, imp=5.0, w=w)
    cut, fill = (w * np.maximum(r - h, 0)).sum(), (w * np.maximum(h - r, 0)).sum()
    assert abs(cut - 1.3 * fill + 5.0) < 1e-4
    assert balance(r, 1.3, imp=1e4) > r.max()             # a huge import lifts it above the ground
