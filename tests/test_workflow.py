"""Step 7 tests: lock, hinge to a locked neighbour, no-go / cut-only / borrow / fixed, job totals."""
import numpy as np
import pytest

from grdx import design as plane
from grdx import channel, workflow, whynot
from grdx.readers import Points
from grdx.sections import Sections
from grdx.surface import Surface, inside, make_grid

A = [(400050, 6200050), (400200, 6200050), (400200, 6200350), (400050, 6200350)]     # west half
B = [(400200, 6200050), (400350, 6200050), (400350, 6200350), (400200, 6200350)]     # east half
LPS = {"method": "lp", "bearing": 0.0, "spacing": 5.0}


@pytest.fixture(scope="module")
def surf():
    rng = np.random.default_rng(3)
    e, n = 400000 + rng.uniform(0, 400, 4000), 6200000 + rng.uniform(0, 400, 4000)
    x, y = e - 400000, n - 6200000
    return Surface(Points(e, n, 100 - 0.002 * y + 0.15 * np.sin(x / 40) * np.cos(y / 55)))


def _cells(rec, g, d, poly):
    m = g.mask
    k = inside(poly, g.e[m], g.n[m])
    return (g.z - d)[m][k]


def test_lock_events(tmp_path, surf):
    S = Sections(tmp_path)
    a = S.add(A, "A")
    with pytest.raises(ValueError, match="saved design"):
        S.lock(a, True)
    rec, g, d = plane.solve(surf, A, LPS)
    S.set_design(a, rec, g, d)
    S.lock(a, True)
    assert S.all()[a]["locked"]
    for f in (lambda: S.edit(a, B), lambda: S.delete(a), lambda: S.set_design(a, rec, g, d)):
        with pytest.raises(ValueError, match="locked"):
            f()
    S.undo()                                     # the lock is an event: undo lifts it
    assert not S.all()[a].get("locked")
    S.redo()
    S.lock(a, False)
    assert not S.all()[a].get("locked")


def test_hinge_joins_with_no_step(surf):
    ra, ga, da = plane.solve(surf, A, {**LPS, "max_cut": 0.1})
    fp = workflow.fingerprint(ra)
    work = {"hinge": [{"id": "A", "name": "A", "fp": fp, "coords": [list(p) for p in A],
                       "sampler": channel.grid_sampler(ga, da)}], "features": []}
    rb, gb, db = plane.solve(surf, B, {**LPS, "_work": work})
    h = rb["work"]["hinge"][0]
    assert h["cells"] >= 55 and h["gap_max"] <= 0.02 + 1e-6
    # along the shared edge x = 400200 the two designs agree within the tolerance (+ blend between cells)
    n = np.linspace(6200060, 6200340, 50)
    za = channel.grid_sampler(ga, da)(np.full(50, 400201.0), n)
    zb = channel.grid_sampler(gb, db)(np.full(50, 400201.0), n)
    assert np.abs(za - zb).max() < 0.03
    free, _, _ = plane.solve(surf, B, LPS)
    assert free["stats"]["cut_m3"] <= rb["stats"]["cut_m3"] + 1          # the join can only cost dirt


def test_features(surf):
    nogo = [(400100, 6200150), (400160, 6200150), (400160, 6200210), (400100, 6200210)]
    cut = [(400060, 6200260), (400120, 6200260), (400120, 6200320), (400060, 6200320)]
    bor = [(400140, 6200060), (400190, 6200060), (400190, 6200110), (400140, 6200110)]
    F = [{"id": "F1", "name": "n", "type": "nogo", "coords": nogo},
         {"id": "F2", "name": "c", "type": "cutonly", "coords": cut},
         {"id": "F3", "name": "b", "type": "borrow", "coords": bor, "depth": 0.6},
         {"id": "F4", "name": "f", "type": "fixed", "shape": "line", "coords": [[400070, 6200120], [400070, 6200140]]}]
    rec, g, d = plane.solve(surf, A, {**LPS, "max_cut": 0.1, "knot": 10, "_work": {"hinge": [], "features": F}})
    dz = lambda p: _cells(rec, g, d, p)
    assert dz(nogo).max() <= 1e-6                       # no cut
    assert dz(cut).min() >= -1e-6                       # no fill
    assert dz(bor).min() >= -1e-6 and dz(bor).max() <= 0.6 + 1e-6
    m = g.mask
    k = workflow.feature_mask(F[3], g.e[m], g.n[m], 5.0)
    assert k.sum() >= 4 and np.abs((g.z - d)[m][k]).max() <= 0.02 + 1e-6
    assert [f["cells"] > 0 for f in rec["work"]["features"]] == [True] * 4
    assert "borrow_m3" in rec["work"]
    # a plane can't bend: it notes nothing in the solver, the app adds the note; the plain solve still works
    plane.solve(surf, A, {"method": "bestfit", "_work": {"hinge": [], "features": F}})


def test_whynot_offers_join_and_knots(surf):
    ra, ga, da = plane.solve(surf, A, {**LPS, "max_cut": 0.05})
    work = {"hinge": [{"id": "A", "name": "A", "fp": "x", "coords": [list(p) for p in A],
                       "sampler": channel.grid_sampler(ga, da)}], "features": []}
    s = {**LPS, "main_min": 0.5, "main_max": 0.5, "cross_min": 0, "cross_max": 0, "hinge_tol": 0.0, "_work": work}
    r = whynot.explain(surf, B, s)
    assert not r["fits"]
    keys = {f["key"] for f in r["fixes"]}
    assert "hinge" in keys
    f = next(f for f in r["fixes"] if f["key"] == "hinge")
    plane.solve(surf, B, {**s, **f["set"]})              # the fix works


def test_totals():
    secs = [{"id": "S1", "name": "a", "locked": True,
             "design": {"ratio": 1.4, "stats": {"ha": 10, "cut_m3": 1400, "fill_m3": 1000}}},
            {"id": "S2", "name": "b", "design": {"ratio": 1.4, "import_m3": 500, "work": {"borrow_m3": 200},
                                                 "stats": {"ha": 5, "cut_m3": 0, "fill_m3": 500}}},
            {"id": "S3", "name": "c"}]
    t = workflow.totals(secs)
    assert t["ha"] == 15 and t["cut_m3"] == 1400 and t["fill_m3"] == 1500
    assert t["bring_in_m3"] == 700 and t["take_away_m3"] == 0
    assert t["borrow_m3"] == 200 and t["import_m3"] == 500 and t["no_design"] == ["c"] and t["locked"] == 1


def test_features_in_log(tmp_path):
    S = Sections(tmp_path)
    f = S.add_feature({"type": "nogo", "coords": A})
    S.set_feature(f, {"name": "Pipe"})
    assert S.features()[f]["name"] == "Pipe" and not S.all()
    assert (tmp_path / "features.geojson").exists()
    S.delete_feature(f)
    assert not S.features()
    S.undo()
    assert S.features()[f]["name"] == "Pipe"
    with pytest.raises(ValueError):
        S.add_feature({"type": "pond", "coords": A})
