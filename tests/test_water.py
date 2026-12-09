"""Step 3: water on natural, checked against shapes with known answers."""
import numpy as np

from grdx.water import Water

S = 5.0


def bowl(n=81, a=0.001):
    r = (np.arange(n) - n // 2) * S
    X, Y = np.meshgrid(r, r)
    return X, Y, a * (X ** 2 + Y ** 2), a, r[-1]


def no_loops(w):
    seen = 0
    for c in np.flatnonzero(w.mask.ravel()):
        steps = 0
        while w.down[c] >= 0:
            c = w.down[c]
            steps += 1
            assert steps < w.down.size
        seen += 1
    return seen


def test_bowl_one_pond_with_known_volume():
    X, Y, z, a, R = bowl()
    w = Water(z, np.ones(z.shape, bool), S, min_depth=0.0001)
    lab, ponds = w.ponds()
    assert len(ponds) == 1
    p = ponds[0]
    exact = a * np.pi * R ** 4 / 2              # fill to the rim's low point (mid-side), radius R
    assert abs(p["volume_m3"] - exact) / exact < 0.02
    assert abs(p["max_depth"] - a * R ** 2) < 1e-9
    assert abs(p["level"] - a * R ** 2) < 1e-9
    i, j = p["spill"]
    assert min(i, j) == 0 or max(i, j) == z.shape[0] - 1   # spills over an edge
    assert no_loops(w) == z.size
    assert w.acc.ravel()[w.down == -1].sum() == z.size   # every drop leaves over the edge


def test_notch_sets_the_spill_point():
    X, Y, z, a, R = bowl()
    z[40, 0:11] = 25.0                           # a gully cut through the west wall, floor at 25 m
    w = Water(z, np.ones(z.shape, bool), S)
    _, ponds = w.ponds()
    assert ponds[0]["spill"][0] == 40 and ponds[0]["spill"][1] <= 10
    assert abs(ponds[0]["level"] - 25.0) < 1e-9


def test_plane_has_no_ponds_and_flow_goes_downhill():
    n = 60
    Y, X = np.mgrid[0:n, 0:n] * S
    z = 100 - 0.002 * X - 0.0005 * Y            # falls east (and a bit south)
    w = Water(z, np.ones(z.shape, bool), S)
    assert w.ponds()[1] == []
    assert np.all(w.depth == 0)
    assert w.acc[:, -1].sum() == n * n - 0 or w.acc[:, -1].sum() > 0.9 * n * n   # most water leaves east
    assert w.lines(min_m2=10 * S * S)


def test_mask_edge_is_the_outlet():
    X, Y, z, a, R = bowl()
    m = (X ** 2 + Y ** 2) <= (R * 0.5) ** 2     # a round section on a dome: sheds to its edge, no pond
    w = Water(np.where(m, -z, np.nan), m, S)
    assert w.ponds()[1] == []
    assert no_loops(w) == m.sum()
    assert np.isnan(w.filled[~m]).all()
