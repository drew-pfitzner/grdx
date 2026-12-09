"""Step 11: water from outside runs into a Drain-to-exit section and on to an exit."""
import numpy as np

from grdx import design as plane, inflow
from grdx.surface import make_grid
from test_lp import SQ, surf_of, wavy

DR = {"method": "drain", "spacing": 5.0}


def test_takes_water_from_uphill():
    s = surf_of(wavy)                                   # falls north: water comes in on the south edge
    nat = lambda e, n: s.height(e, n)
    a = inflow.arrivals(s, SQ, lambda e, n: np.where(np.isnan(nat(e, n)), s.nearest(e, n), nat(e, n)))
    assert a["ha"] > 0.5 and (a["n"] < 6200300).all()           # none on the low (north) side
    rec, g, d = plane.solve(s, SQ, {**DR, "_work": {"hinge": [], "features": [], "inflow": a}})
    inf = rec["inflow"]
    assert inf["ha"] > 0.5 and inf["stuck_ha"] == 0 and abs(sum(t["ha"] for t in inf["to"]) - inf["ha"]) < 0.02
    assert rec["drains"]["ok"]
    idx, top, _ = inflow.rows(g, a, 0.02)
    assert (d[g.mask][idx] <= top + 1e-3).all()          # the edge sits low enough to let it in
    off, _, _ = plane.solve(s, SQ, {**DR, "inflow": False, "_work": {"hinge": [], "features": []}})
    assert off["inflow"] == {"off": True}
