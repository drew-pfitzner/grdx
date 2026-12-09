"""Drain-to-exit ("all-way") design (step 6). No set bearing: every cell must fall to an exit.

Exits
  4a "where it wants to go": found on the natural surface, where the big flow lines leave the section.
  4b "divert": you place them. Each one can hold a height: {"z": 101.2} or {"below": 0.15} (natural − m).

How (on the knot lattice of lpgrid, so it stays small):
  1. Flow tree: priority-flood the knot heights from the exit knots only, then each knot drains to its
     steepest lower neighbour (4 ways: see DI4). Every knot gets one downstream knot, and the tree ends at an exit.
  2. LP rows: knot ≥ downstream knot + min fall × knot spacing. Solve (the quick stage-1 grid).
     An exit is the knot square holding the exit point; its corners past the edge are the tree's roots,
     so the water leaves through the edge of the squares round them (a gap one to two knots wide).
  3. Re-route the tree on the result and solve again. Keep the cheapest; stop when the tree stops changing
     (3 rounds at most). Then one full solve with the best tree.
A bilinear blend has no hollow inside a knot square, and every knot has a lower neighbour on a straight
edge, so the surface can't pond by construction. `check` still tests it on the real 5 m grid.
"""
from __future__ import annotations

import heapq

import numpy as np
from scipy import ndimage, sparse

from .surface import Grid
from .water import Water, _direction, _flood, edge_cells

# The knot tree uses the 4 straight neighbours only: a bilinear blend is a straight line along a knot
# edge but curved along a diagonal, so a knot draining only diagonally could still sit in a hollow.
DI4, DJ4 = np.array([-1, 0, 0, 1], dtype=np.int64), np.array([0, -1, 1, 0], dtype=np.int64)
DIST4 = np.ones(4)

ROUNDS = 3
STUCK_M = 0.005          # a cell that holds more than 5 mm of water doesn't drain
WIDTH_M = 20.0           # an exit is a gap this wide in the edge (default); set "width" on an exit to change it


def natural_exits(g: Grid, min_share: float = 0.05, most: int = 4, gap_m: float = 60.0) -> list[dict]:
    """Where water already leaves the section on the natural surface: edge cells that let out at least
    `min_share` of the section's area (biggest first, at most `most`, at least `gap_m` apart)."""
    w = Water(g.z, g.mask, g.spacing)
    out = edge_cells(g.mask) & (w.down.reshape(g.mask.shape) < 0)
    acc = np.where(out, w.acc, 0)
    cells = g.mask.sum()
    exits = []
    for c in np.argsort(-acc.ravel()):
        if acc.flat[c] < max(min_share * cells, 1) or len(exits) >= most:
            break
        i, j = divmod(int(c), g.nu)
        e, n = float(g.e[i, j]), float(g.n[i, j])
        if any(np.hypot(e - x["e"], n - x["n"]) < gap_m for x in exits):
            continue
        exits.append({"e": round(e, 2), "n": round(n, 2), "auto": True,
                      "share": round(float(acc.flat[c] / cells), 3)})
    if not exits:                                   # nothing big leaves (a closed bowl): use the lowest edge cell
        c = np.argmin(np.where(edge_cells(g.mask), g.z, np.inf))
        i, j = divmod(int(c), g.nu)
        exits.append({"e": round(float(g.e[i, j]), 2), "n": round(float(g.n[i, j]), 2), "auto": True, "share": 0.0})
    return exits


def exit_cells(g: Grid, exits: list[dict]) -> list[int]:
    """Flat index of the section cell nearest each exit."""
    ii, jj = np.nonzero(g.mask)
    out = []
    for x in exits:
        k = int(np.argmin(np.hypot(g.e[ii, jj] - x["e"], g.n[ii, jj] - x["n"])))
        out.append(int(ii[k] * g.nu + jj[k]))
    return out


def outlets(g: Grid, exits: list[dict]) -> np.ndarray:
    """Cells where water may leave: each exit cell, plus the edge cells within half the exit's width."""
    out = np.zeros(g.mask.shape, dtype=bool)
    out.flat[exit_cells(g, exits)] = True
    edge = edge_cells(g.mask)
    for x in exits:
        w = float(x.get("width") or WIDTH_M)
        out |= edge & (np.hypot(g.e - x["e"], g.n - x["n"]) <= w / 2)
    return out


def _edges_ok(g: Grid, kshape, r: int):
    """(horizontal, vertical): True where the straight line from knot (a, b) to (a, b+1) / (a+1, b)
    stays inside the outline. A path along knots on the edge can dip out of the field between them."""
    pad = np.pad(g.mask, ((0, kshape[0] * r + 1), (0, kshape[1] * r + 1)), constant_values=False)
    A, Bk = np.meshgrid(np.arange(kshape[0]), np.arange(kshape[1]), indexing="ij")
    h, v = np.ones(kshape, dtype=bool), np.ones(kshape, dtype=bool)
    for t in range(r + 1):
        h &= pad[A * r, Bk * r + t]
        v &= pad[A * r + t, Bk * r]
    return h, v


def _tree(qgrid: np.ndarray, inner: np.ndarray, seeds: np.ndarray, eh: np.ndarray, ev: np.ndarray) -> np.ndarray:
    """Downstream flat knot index for every inside knot (−1 = exit, cut off, or past the edge).
    Priority-flood from the exits over inside knots, 4 ways, moving only along knot edges that stay in
    the field (eh/ev; a move to or from an exit knot is always allowed). Then each knot drains to its
    lowest allowed neighbour if that is lower, else back along the flood. Knots past the edge are held
    by `_fringe_rows`. Plain Python: there are only a few thousand knots."""
    flow = inner | seeds
    nv, nu = flow.shape
    q = np.where(flow, qgrid, np.inf)

    def nbrs(a, b):
        for da, db in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            x, y = a + da, b + db
            if 0 <= x < nv and 0 <= y < nu and flow[x, y]:
                ok = seeds[a, b] or seeds[x, y] or (eh[a, min(b, y)] if da == 0 else ev[min(a, x), b])
                if ok:
                    yield x, y
    filled = q.copy()
    parent = np.full(flow.size, -1)
    done = ~flow.copy()
    heap = []
    for a, b in zip(*np.nonzero(seeds & flow)):
        done[a, b] = True
        heap.append((q[a, b], a * nu + b))
    heapq.heapify(heap)
    while heap:
        h, c = heapq.heappop(heap)
        a, b = divmod(c, nu)
        for x, y in nbrs(a, b):
            if done[x, y]:
                continue
            done[x, y] = True
            filled[x, y] = max(filled[x, y], h)
            parent[x * nu + y] = c
            heapq.heappush(heap, (filled[x, y], x * nu + y))
    down = np.full(flow.size, -1)
    for a, b in zip(*np.nonzero(flow & done & ~seeds)):
        best, bc = 0.0, -1
        for x, y in nbrs(a, b):
            if done[x, y] and filled[a, b] - filled[x, y] > best:
                best, bc = filled[a, b] - filled[x, y], x * nu + y
        down[a * nu + b] = bc if bc >= 0 else parent[a * nu + b]
    return down


def _fringe_rows(g: Grid, kmask, flow, r: int):
    """(a, b) knot flat-index pairs: knot a must sit above knot b. In every knot square the section
    touches, each corner past the edge sits above a neighbouring corner of the same square that is
    nearer the inside (fewer knot steps from an inside knot). So no square has its low corner outside
    the outline, where water would pool against the edge. Steps always go inward, so it can't loop."""
    L = np.where(flow, 0, -1)                                      # knot steps to the inside
    front, k = flow.copy(), 0
    while True:
        k += 1
        nxt = ndimage.binary_dilation(front, structure=ndimage.generate_binary_structure(2, 1)) & kmask & (L < 0)
        if not nxt.any():
            break
        L[nxt], front = k, nxt
    ii, jj = np.nonzero(g.mask)
    sq = np.unique(np.column_stack([ii // r, jj // r]), axis=0)
    nj, pairs = kmask.shape[1], set()
    for a, b in sq:
        corners = [(a + da, b + db) for da in (0, 1) for db in (0, 1)
                   if a + da < kmask.shape[0] and b + db < nj and kmask[a + da, b + db]]
        for (ca, cb) in corners:
            if L[ca, cb] <= 0:
                continue
            nb = [(L[x, y], x, y) for x, y in corners if abs(x - ca) + abs(y - cb) == 1 and 0 <= L[x, y] < L[ca, cb]]
            if nb:
                _, x, y = min(nb)
                pairs.add((ca * nj + cb, x * nj + y))
    return sorted(pairs)


def _reaches(down: np.ndarray, seeds: np.ndarray) -> np.ndarray:
    """True where following `down` ends at an exit."""
    end = np.arange(len(down))
    for _ in range(len(down)):
        nxt = down[end]
        go = nxt >= 0
        if not go.any():
            break
        end[go] = nxt[go]
    return seeds.ravel()[end]


def _squares(g: Grid, ks: float, cells: list[int]) -> list[tuple[int, int]]:
    """Knot (a, b) at the top-left of the knot square that holds each exit cell."""
    r = int(round(ks / g.spacing))
    return [(c // g.nu // r, c % g.nu // r) for c in cells]


def _roots(g: Grid, kix, ks: float, cells: list[int], sinks=None):
    """The tree's roots. An exit is the knot square that holds the exit cell; its corners outside the
    outline are the roots, so the water leaves through the edge of the squares round them (one to two knots wide).
    If none of its corners is outside, all four are (a sink). An exit marked sink (a drawn drain used as the
    exit line, step 6c) is always its own square. Returns (kmask, kflat, inner, roots, r)."""
    kmask = kix >= 0
    r = int(round(ks / g.spacing))                           # cells per knot step: knot (a, b) sits on cell (a·r, b·r)
    inner = np.zeros(kmask.shape, dtype=bool)
    A_, B_ = np.nonzero(kmask)
    ok = (A_ * r < g.nv) & (B_ * r < g.nu)
    inner[A_[ok], B_[ok]] = g.mask[A_[ok] * r, B_[ok] * r]
    on_edge = np.zeros(kmask.shape, dtype=bool)
    on_edge[inner] = edge_cells(g.mask)[np.nonzero(inner)[0] * r, np.nonzero(inner)[1] * r]
    roots = np.zeros(kmask.shape, dtype=bool)
    sinks = sinks or [False] * len(cells)
    for (a, b), sink in zip(_squares(g, ks, cells), sinks):
        if sink:
            sq = np.zeros(kmask.shape, dtype=bool)
            sq[a:a + 2, b:b + 2] = True
            roots |= sq & kmask
            continue
        for k in range(4):              # the square itself, then one ring out at a time, till a knot past the edge
            sq = np.zeros(kmask.shape, dtype=bool)
            sq[max(a - k, 0):a + 2 + k, max(b - k, 0):b + 2 + k] = True
            sq &= kmask
            out = sq & (~inner | on_edge)          # past the edge, or a knot sitting right on it
            if out.any():
                roots |= out
                break
        else:
            roots |= sq                 # deep inside (an exit in the middle): a sink
    return kmask, np.flatnonzero(kmask.ravel()), inner, roots, r


def outlets_ks(g: Grid, exits: list[dict], ks: float) -> np.ndarray:
    """Edge cells in any knot square with an exit corner (a root): where the water leaves."""
    from .lpgrid import _knots
    _, kix = _knots(g, ks)
    cells = exit_cells(g, exits)
    _, _, _, roots, r = _roots(g, kix, ks, cells, [bool(x.get("sink")) for x in exits])
    ii, jj = np.nonzero(g.mask)
    a, b = ii // r, jj // r
    near = np.zeros(len(ii), dtype=bool)
    # a cell on a knot line belongs to the squares on both sides of it
    for da in (-1, 0, 1):
        for db in (-1, 0, 1):
            k = ((da >= 0) | (ii % r == 0)) & ((db >= 0) | (jj % r == 0))
            x, y = np.clip(a + da, 0, roots.shape[0] - 1), np.clip(b + db, 0, roots.shape[1] - 1)
            near |= k & roots[x, y]
    out = np.zeros(g.mask.shape, dtype=bool)
    out[ii[near], jj[near]] = True
    out &= edge_cells(g.mask)
    for (a, b), x in zip(_squares(g, ks, cells), exits):     # a sink square: the drain takes the water
        if x.get("sink"):
            out[a * r:(a + 1) * r + 1, b * r:(b + 1) * r + 1] = True
    return (out & g.mask) | outlets(g, exits)


def route(g: Grid, s: dict, B, kix, ks: float, z: np.ndarray, knot_rows, solve, info: dict | None = None):
    """Pick the exits, find the flow tree in rounds, and return the knot rows with the tree rows added,
    plus what to keep in the record. `solve(rows, coarse)` → (q, solves)."""
    A, lo, hi = knot_rows
    K = B.shape[1]
    exits = [dict(x) for x in (s.get("exits") or [])] or natural_exits(g)
    cells = exit_cells(g, exits)
    flat = np.flatnonzero(g.mask.ravel())
    pos = np.searchsorted(flat, cells)                       # row of B for each exit cell
    # exit heights held: B[c]·q = h
    hold = [(p, x.get("z") if x.get("z") not in (None, "") else
             (float(g.z.flat[c]) - float(x["below"]) if x.get("below") not in (None, "") else None))
            for p, c, x in zip(pos, cells, exits)]
    hold = [(p, float(h)) for p, h in hold if h is not None]
    fall = float(s.get("drain_min") if s.get("drain_min") not in (None, "") else 0.02) / 100
    if info is not None:
        info["n_hold"] = len(hold)                           # rows after the base ones: holds, then the tree
    if hold:
        A = sparse.vstack([A, B[[p for p, _ in hold]]]).tocsr()
        lo = np.concatenate([lo, [h for _, h in hold]])
        hi = np.concatenate([hi, [h for _, h in hold]])
    kmask, kflat, inner, seeds, rk = _roots(g, kix, ks, cells, [bool(x.get("sink")) for x in exits])
    knot_of = np.full(kmask.size, -1)
    knot_of[kflat] = np.arange(K)
    fr = np.array(_fringe_rows(g, kmask, inner | seeds, rk), dtype=np.int64).reshape(-1, 2)
    fa, fb = knot_of[fr[:, 0]], knot_of[fr[:, 1]]
    eh, ev = _edges_ok(g, kmask.shape, rk)
    # natural knot heights: weighted mean of the cells each knot carries
    wsum = B.T @ np.ones(len(z))
    q = (B.T @ z) / np.maximum(wsum, 1e-9)

    def kgrid(v):
        out = np.full(kmask.size, np.inf)
        out[kflat] = v
        return out.reshape(kmask.shape)

    best, prev, solves, cut_off = None, None, 0, 0
    for r in range(ROUNDS):
        down = _tree(kgrid(q), inner, seeds, eh, ev)
        d = down[kflat]                                      # downstream flat index per knot
        has = d >= 0
        cut_off = int((~_reaches(down, seeds)[kflat] & inner.ravel()[kflat]).sum())   # inside knots with no way to an exit
        a, b = np.flatnonzero(has), knot_of[d[has]]
        key = tuple(b.tolist())
        if key == prev:
            break
        prev = key
        a, b = np.r_[a, fa], np.r_[b, fb]                    # + the fixed rows for knots past the edge
        dist = np.full(len(a), ks)
        T = sparse.csr_array((np.r_[np.ones(len(a)), -np.ones(len(a))],
                              (np.r_[np.arange(len(a)), np.arange(len(a))], np.r_[a, b])), shape=(len(a), K))
        rows = (sparse.vstack([A, T]).tocsr(), np.concatenate([lo, fall * dist]),
                np.concatenate([hi, np.full(len(a), np.inf)]))
        try:
            qn, k = solve(rows, True)
        except Exception as e:                               # a re-routed tree with no answer: keep the best so far
            if best is None or type(e).__name__ != "NoAnswer":
                raise
            break
        solves += k
        cost = float(np.abs(z - B @ qn).sum())
        if best is None or cost < best[0] - 1e-6:
            best = (cost, rows)
        q = qn
    return (*best[1], {"exits": exits, "rounds": solves, "knots_cut_off": max(cut_off, 0)})


def check(g: Grid, d: np.ndarray, exits: list[dict], ks: float = 20.0, cells: bool = False) -> dict:
    """Does every cell of the design drain to an exit? Water may leave only at the exit cells.
    Also the plain ponding check (water may leave anywhere on the edge, as on natural)."""
    out = outlets_ks(g, exits, ks)
    w = Water(d, g.mask, g.spacing, outlets=out)
    stuck = g.mask & ((w.depth > STUCK_M) | w.cut_off)
    # plain ponding: water may leave anywhere on the edge, or into a drawn drain used as the exit (6c)
    sink = out & ~edge_cells(g.mask) if any(x.get("sink") for x in exits) else None
    _, ponds = Water(d, g.mask, g.spacing, outlets=None if sink is None else edge_cells(g.mask) | sink).ponds()
    a = g.spacing ** 2
    r = {"ok": not stuck.any(), "stuck_cells": int(stuck.sum()), "stuck_m2": round(float(stuck.sum() * a)),
         "ponds": len(ponds), "pond_m3": round(sum(p["volume_m3"] for p in ponds), 1)}
    if cells:                   # for the map only; not kept in the event log
        r["stuck"] = np.flatnonzero(stuck.ravel()).tolist()
    return r


def repair_rows(g: Grid, d: np.ndarray, exits: list[dict], B, kix, ks: float, fall: float):
    """Extra rows for one more solve when some cells can't reach an exit. Where the outline cuts a knot
    square so that none of its corners is inside (narrow waists, sharp corners), the knot tree can't
    hold the cells, so those cells get their own flow tree (4 ways, on the design just made):
    each sits above its downstream cell by the min fall. Returns (rows, lo, hi) or None."""
    kmask, kflat, inner, roots, r = _roots(g, kix, ks, exit_cells(g, exits), [bool(x.get("sink")) for x in exits])
    flow = inner | roots
    ii, jj = np.nonzero(g.mask)
    a, b = ii // r, jj // r
    any_in = np.zeros(len(ii), dtype=bool)
    for da in (0, 1):
        for db in (0, 1):
            x, y = np.minimum(a + da, flow.shape[0] - 1), np.minimum(b + db, flow.shape[1] - 1)
            any_in |= flow[x, y]
    risky = np.zeros(g.mask.shape, dtype=bool)
    risky[ii[~any_in], jj[~any_in]] = True
    if not risky.any():
        return None
    out = outlets_ks(g, exits, ks)
    zz = np.where(g.mask, d, np.inf).astype(np.float64)
    filled, _, parent = _flood(zz, g.mask, out & g.mask, DI4, DJ4)
    down = _direction(np.where(g.mask, filled, np.inf), g.mask, parent, DI4, DJ4, DIST4)
    down[(out & g.mask).ravel()] = -1
    flat = np.flatnonzero(g.mask.ravel())
    row_of = np.full(g.mask.size, -1)
    row_of[flat] = np.arange(len(flat))
    c = np.flatnonzero(risky.ravel())
    c = c[down[c] >= 0]
    if not len(c):
        return None
    R = (B[row_of[c]] - B[row_of[down[c]]]).tocsr()
    return R, np.full(len(c), fall * g.spacing), np.full(len(c), np.inf)
