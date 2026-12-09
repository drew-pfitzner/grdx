"""Water from neighbours (step 11): what runs into a Drain-to-exit section from outside.

Outside = the finished ground without this section: natural, the other designed sections (locked or
not, as they stand now) with their edge blends, and the drains cut in. Water is run over the whole
survey with this section cut out as a hole. Where it reaches the hole's rim and has nowhere lower to go
outside, it arrives at the section: an entry, with its height and the area that drains to it.

The design takes it in: the section's edge cell nearest each entry sits at or below the entry height
(less the min fall over the gap). These are rows on the cell blend, tagged "inflow" so "why not" can
say when the section can't take it. The flow tree then carries it to an exit like any other water.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from .surface import inside, survey_grid
from .water import Water, edge_cells

MIN_CELLS = 2            # an entry drains at least this many outside cells (one cell on its own is a drop)


def arrivals(surf, coords, ground, spacing: float = 5.0) -> dict:
    """Entries along the outline of `coords` on the ground `ground(E, N)` (this section left out).
    Returns {"e", "n", "z", "m2"} arrays (one per entry) and "ha" (all water that arrives)."""
    G = survey_grid(surf, spacing)
    z = np.full(G.mask.shape, np.nan)
    z[G.mask] = ground(G.e[G.mask], G.n[G.mask])
    sec = G.mask & inside(coords, G.e, G.n)
    out = G.mask & ~sec & np.isfinite(z)
    w = Water(z, out, spacing)
    rim = ndimage.binary_dilation(sec, structure=np.ones((3, 3))) & out
    stays = rim & ~edge_cells(G.mask)                          # beside the section, not at the survey's edge
    k = stays & (w.down.reshape(z.shape) < 0) & (w.acc >= MIN_CELLS)
    m2 = w.acc[k] * spacing ** 2
    return {"e": G.e[k], "n": G.n[k], "z": w.filled[k], "m2": m2, "ha": round(float(m2.sum()) / 1e4, 2)}


def rows(g, entries: dict, fall_pct: float):
    """(active-cell index, top height, m² per cell) for the edge cells that take each entry. Several
    entries on one cell: the lowest height holds, their areas add."""
    m = g.mask
    if entries is None or not len(entries["e"]):
        return None
    edge = edge_cells(m)[m]
    ce, cn = g.e[m], g.n[m]
    eidx = np.flatnonzero(edge)
    dist, k = cKDTree(np.column_stack([ce[eidx], cn[eidx]])).query(np.column_stack([entries["e"], entries["n"]]))
    near = dist <= 2.5 * g.spacing                              # the outline lies between grids: allow a little
    if not near.any():
        return None
    idx = eidx[k[near]]
    top = entries["z"][near] - float(fall_pct) / 100 * dist[near]
    u, inv = np.unique(idx, return_inverse=True)
    hi = np.full(len(u), np.inf)
    np.minimum.at(hi, inv, top)
    a = np.zeros(len(u))
    np.add.at(a, inv, entries["m2"][near])
    return u, hi, a


def report(g, d, exits: list[dict], ks: float, info: dict) -> dict:
    """Where the water from outside goes on the design: the ha it takes in, and which exit gets it."""
    from .drain import STUCK_M, outlets_ks
    m = g.mask
    out = outlets_ks(g, exits, ks)
    w = Water(d, m, g.spacing, outlets=out)
    flat = np.flatnonzero(m.ravel())[info["idx"]]
    end = flat.copy()
    for _ in range(m.size):
        nxt = w.down[end]
        go = nxt >= 0
        if not go.any():
            break
        end[go] = nxt[go]
    ok = out.ravel()[end] & (w.depth.ravel()[flat] <= STUCK_M)
    ee, en = g.e.ravel()[end], g.n.ravel()[end]
    xe, xn = np.array([x["e"] for x in exits]), np.array([x["n"] for x in exits])
    to = np.argmin(np.hypot(ee[:, None] - xe[None, :], en[:, None] - xn[None, :]), axis=1)
    ha = info["m2"] / 1e4
    per = [{"exit": int(i) + 1, "ha": round(float(ha[ok & (to == i)].sum()), 2)} for i in range(len(exits))]
    return {"ha": round(float(ha.sum()), 2), "entries": int(len(flat)), "to": [p for p in per if p["ha"] > 0],
            "stuck_ha": round(float(ha[~ok].sum()), 2), "outside_ha": info.get("ha")}
