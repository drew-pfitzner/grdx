"""Step 6: exit points + drain-to-exit (4a natural exits, 4b divert)."""
import time

import numpy as np
import pytest

from grdx import design as plane
from grdx import drain
from grdx.lpgrid import NoAnswer
from grdx.readers import Points
from grdx.sections import Sections
from grdx.surface import Surface
from grdx.water import Water
from test_lp import SQ, surf_of, wavy

DR = {"method": "drain", "spacing": 5.0}


def no_ponds(g, d):
    return Water(d, g.mask, g.spacing).ponds()[1] == []


def test_outlets_only_where_asked():
    # a plane falling east: with the only outlet at the high west edge, everything fills up to it
    x = np.arange(20) * 5.0
    z = np.tile(10 - 0.01 * x, (10, 1))
    m = np.ones_like(z, dtype=bool)
    out = np.zeros_like(m)
    out[5, 0] = True
    w = Water(z, m, 5.0, outlets=out)
    assert not w.cut_off.any() and np.allclose(w.filled, z[5, 0]) and w.down[5 * 20] == -1


def test_natural_exits_drain_everything():
    s = surf_of(wavy)                      # falls north
    rec, g, d = plane.solve(s, SQ, DR)
    assert rec["exits"] and all(x["auto"] for x in rec["exits"])
    assert max(rec["exits"], key=lambda x: x["share"])["n"] > 6200300        # the main exit is on the low (north) side
    assert rec["drains"]["ok"] and rec["drains"]["stuck_cells"] == 0 and no_ponds(g, d)


def test_divert_uphill_costs_more_and_still_drains():
    s = surf_of(wavy)
    a, _, _ = plane.solve(s, SQ, DR)
    for corner in ((400050, 6200050), (400200, 6200050), (400350, 6200350)):
        rec, g, d = plane.solve(s, SQ, {**DR, "exits": [{"e": corner[0], "n": corner[1]}]})
        assert rec["drains"]["ok"], (corner, rec["drains"])
        assert no_ponds(g, d)
    assert rec["stats"]["cut_m3"] > a["stats"]["cut_m3"]


def test_bowl_gets_drained():
    rng = np.random.default_rng(2)
    e, n = 400000 + rng.uniform(0, 400, 5000), 6200000 + rng.uniform(0, 400, 5000)
    z = 100 + 1e-5 * ((e - 400200) ** 2 + (n - 6200200) ** 2)              # a 0.2 m deep bowl
    s = Surface(Points(e, n, z))
    g0 = plane.make_grid(s, SQ, 5.0)
    assert Water(g0.z, g0.mask, 5.0).ponds()[1]
    rec, g, d = plane.solve(s, SQ, DR)
    assert rec["drains"]["ok"] and no_ponds(g, d)


def test_exit_height_is_held():
    s = surf_of(wavy)
    ex = {"e": 400200, "n": 6200350, "below": 0.2}
    rec, g, d = plane.solve(s, SQ, {**DR, "exits": [ex]})
    c = drain.exit_cells(g, [ex])[0]
    assert abs((g.z.flat[c] - d.flat[c]) - 0.2) < 1e-4
    rec, g, d = plane.solve(s, SQ, {**DR, "exits": [{**ex, "below": None, "z": 99.0}]})
    assert abs(d.flat[c] - 99.0) < 1e-4 and rec["drains"]["ok"]


def test_divert_that_cant_be_done_says_so():
    s = surf_of(wavy)
    with pytest.raises(NoAnswer):
        plane.solve(s, SQ, {**DR, "exits": [{"e": 400050, "n": 6200050}], "max_cut": 0.01, "max_fill": 0.01})


def test_drain_design_survives_replay(tmp_path):
    S, s = Sections(tmp_path), surf_of(wavy)
    a = S.add(SQ, "A")
    rec, g, d = plane.solve(s, SQ, {**DR, "exits": [{"e": 400350, "n": 6200350}]})
    S.set_design(a, rec, g, d)
    assert "every cell drains" in S.log.events()[-1]["label"]
    saved = S.all()[a]["design"]
    assert "stuck" not in saved["drains"]                       # the cell list stays out of the log
    g2, d2 = plane.rebuild(s, SQ, saved)
    assert np.allclose(d2[g2.mask], d[g.mask])


def test_speed_50ha_divert():
    k = 707
    sq = [(400000, 6200000), (400000 + k, 6200000), (400000 + k, 6200000 + k), (400000, 6200000 + k)]
    rng = np.random.default_rng(3)
    e, n = 400000 + rng.uniform(-10, k + 10, 30000), 6200000 + rng.uniform(-10, k + 10, 30000)
    s = Surface(Points(e, n, wavy(e - 400000, n - 6200000, rng) + 0.02 * rng.standard_normal(len(e))))
    st = {**DR, "exits": [{"e": 400000, "n": 6200000}]}           # the high corner: the hardest case
    t = time.perf_counter()
    plane.solve(s, sq, {**st, "spacing": 20.0})
    assert time.perf_counter() - t < 1.0
    t = time.perf_counter()
    rec, g, d = plane.solve(s, sq, st)
    assert rec["drains"]["ok"] and time.perf_counter() - t < 10.0
