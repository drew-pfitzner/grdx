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
from .water import DI, DIST, DJ, Water, _direction, _flood, edge_cells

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
    """Cells where water may leave: each exit cell, plus the edge cells within half the exit's width.
    A drawn drain used as the exit lets water out only where its line runs (see `line`)."""
    out = np.zeros(g.mask.shape, dtype=bool)
    pts = [x for x in exits if not x.get("sink")]
    if pts:
        out.flat[exit_cells(g, pts)] = True
    edge = edge_cells(g.mask)
    for x in pts:
        w = float(x.get("width") or WIDTH_M)
        out |= edge & (np.hypot(g.e - x["e"], g.n - x["n"]) <= w / 2)
    out.flat[line(g, exits)[0]] = True
    return out


def line(g: Grid, exits: list[dict], ks: float = 20.0):
    """A drawn drain as the exit (step 12a): the section cells its line crosses, and the least height the
    field may take on each one (drain floor + the drain's min depth, nan if the drain has no floor yet).
    The exit points (every half knot, see channel.as_exits) are joined again every half cell. A point past
    the outline (the drain leaving the section, or running just outside it) counts on its nearest edge cell.
    Returns (flat cell indices, least heights)."""
    pts = [x for x in exits if x.get("sink")]
    if not pts:
        return np.zeros(0, dtype=np.int64), np.zeros(0)
    E, N, F = [], [], []
    for a, b in zip(pts, pts[1:] + [None]):
        fa = float(a["floor"]) + float(a.get("depth") or 0) if a.get("floor") is not None else np.nan
        E.append(a["e"]), N.append(a["n"]), F.append(fa)
        if b is None or b.get("drain") != a.get("drain"):
            continue
        L = float(np.hypot(b["e"] - a["e"], b["n"] - a["n"]))
        if L > 0.75 * ks:                                # a gap: the drain left the section and came back
            continue
        fb = float(b["floor"]) + float(b.get("depth") or 0) if b.get("floor") is not None else np.nan
        t = np.arange(1, int(L / (g.spacing / 2))) * (g.spacing / 2) / max(L, 1e-9)
        E += list(a["e"] + t * (b["e"] - a["e"]))
        N += list(a["n"] + t * (b["n"] - a["n"]))
        F += list(fa + t * (fb - fa))
    from scipy.spatial import cKDTree
    ii, jj = np.nonzero(g.mask)
    dist, k = cKDTree(np.column_stack([g.e[ii, jj], g.n[ii, jj]])).query(np.column_stack([E, N]))
    c = ii[k] * g.nu + jj[k]
    edge = edge_cells(g.mask).ravel()
    keep = (dist <= 0.75 * g.spacing) | (edge[c] & (dist <= ks / 2))
    c, F = c[keep], np.asarray(F)[keep]
    if not len(c):
        return np.zeros(0, dtype=np.int64), np.zeros(0)
    cells = np.unique(c)
    least = np.full(len(cells), -np.inf)
    np.maximum.at(least, np.searchsorted(cells, c), np.where(np.isnan(F), -np.inf, F))
    return cells, np.where(np.isfinite(least), least, np.nan)


def floor_lp(g: Grid, fs: dict, exits: list[dict], ks: float, B) -> dict:
    """The drain floor as LP columns (step 12b). fs = channel.floor_spec. Columns after the K0 in B: the
    floor f at each of the N stations, then t, its cut area (m²). Rows (each over K0 + 2N columns):
      floor grade:   min/max fall station to station, inlet to outlet; held heights (outlet, inlet, pins)
      depth:         min ≤ ground − f ≤ max at each station, where ground is the section's own design on
                     a station inside it (drain cut into Design), else the finished ground round it
      cut area:      t ≥ tangents to A(d) = base·d + batter·d² (convex), so Σ length·t ≈ the drain's m³
      the line:      every cell on the drain line sits ≥ the floor there + min depth
    Returns {"N", "rows": [(R, lo, hi, (tag lo, tag hi))], "cost" (2N, m³ per column unit), "lo", "hi", fs}."""
    from scipy.spatial import cKDTree
    from .channel import locate
    ch, gz, N = fs["ch"], fs["ground"], len(fs["ch"])
    K0, nb = B.shape[1], B.shape[0]
    W = K0 + 2 * N
    flat = np.flatnonzero(g.mask.ravel())
    pad = lambda M: sparse.hstack([M, sparse.csr_array((M.shape[0], W - M.shape[1]))]).tocsr()
    col = lambda r, c, v, nr: sparse.csr_array((v, (r, c)), shape=(nr, W))
    rows = []
    mind, maxd = fs["min_depth"], fs["max_depth"]
    # floor grade, inlet → outlet
    if N > 1:
        dch, i = np.diff(ch), np.arange(N - 1)
        gmin, gmax = fs["min_grade"], fs["max_grade"]
        R = col(np.r_[i, i], np.r_[K0 + i, K0 + i + 1], np.r_[np.ones(N - 1), -np.ones(N - 1)], N - 1)
        rows.append((R, np.full(N - 1, -np.inf) if gmin is None else gmin / 100 * dch,
                     np.full(N - 1, np.inf) if gmax is None else gmax / 100 * dch, ("drain_grade", "drain_grade")))
    if fs["fix"]:
        k = np.array(sorted(fs["fix"]))
        v = np.array([fs["fix"][i] for i in k])
        rows.append((col(np.arange(len(k)), K0 + k, np.ones(len(k)), len(k)), v, v, ("drain_fix", "drain_fix")))
    # ground at each station: a design cell inside the section, or a number outside it
    ii, jj = np.nonzero(g.mask)
    dist, k = cKDTree(np.column_stack([g.e[ii, jj], g.n[ii, jj]])).query(np.column_stack([fs["e"], fs["n"]]))
    inside = (dist <= 0.75 * g.spacing) if fs.get("on", "design") == "design" else np.zeros(N, dtype=bool)
    G = sparse.csr_array((N, K0))
    if inside.any():
        sel = sparse.csr_array((np.ones(int(inside.sum())), (np.flatnonzero(inside), k[inside])), shape=(N, nb))
        G = (sel @ B).tocsr()
    gc = np.where(inside, 0.0, gz)                           # the constant part of the ground
    st = np.arange(N)
    D = (pad(G) - col(st, K0 + st, np.ones(N), N)).tocsr()   # D·x + gc = depth
    rows.append((D, mind - gc, np.full(N, np.inf) if maxd is None else maxd - gc, ("drain_depth", "drain_depth")))
    # cut area tangents: t − A'(dk)·depth ≥ A(dk) − A'(dk)·dk
    top = maxd if maxd is not None else max(float(gz.max() - gz.min()) + mind + 2.0, 3.0)
    T = col(st, K0 + N + st, np.ones(N), N)
    for dk in np.linspace(0, top, 10):
        a, da = fs["b"] * dk + fs["m"] * dk * dk, fs["b"] + 2 * fs["m"] * dk
        rows.append(((T - sparse.diags_array(da) @ D).tocsr(), a - da * dk + da * gc, np.full(N, np.inf), (None, None)))
    # the line: field ≥ floor (interpolated by chainage) + min depth
    lc = line(g, exits, ks)[0]
    if len(lc):
        c, _ = locate(fs["path"], g.e.ravel()[lc], g.n.ravel()[lc])
        i = np.clip(np.searchsorted(ch, c, side="right") - 1, 0, max(N - 2, 0))
        t = np.clip((c - ch[i]) / np.maximum(ch[np.minimum(i + 1, N - 1)] - ch[i], 1e-9), 0, 1) if N > 1 else np.zeros(len(c))
        r = np.arange(len(lc))
        F = col(np.r_[r, r], np.r_[K0 + i, K0 + np.minimum(i + 1, N - 1)], np.r_[-(1 - t), -t], len(lc))
        rows.append(((pad(B[np.searchsorted(flat, lc)]) + F).tocsr(), np.full(len(lc), mind),
                     np.full(len(lc), np.inf), ("floor", None)))
    cost = np.r_[np.zeros(N), fs["w"] * float(fs.get("cost", 1.0))]
    lo = np.r_[np.full(N, -np.inf), np.zeros(N)]
    hi = np.full(2 * N, np.inf)
    return {"N": N, "rows": rows, "cost": cost, "lo": lo, "hi": hi, "fs": fs, "G": G, "gc": gc}


def floor_report(fl: dict, q: np.ndarray) -> dict:
    """What the solve made of the drain floor (12b): the floor at each station (to save on the drain),
    and its depth and cut there, from the LP's own ground (the design inside the section)."""
    fs, K0 = fl["fs"], fl["K0"]
    f = q[K0:K0 + fl["N"]]
    ground = fl["gc"] + fl["G"] @ q[:K0]
    dep = ground - f
    area = fs["b"] * np.maximum(dep, 0) + fs["m"] * np.maximum(dep, 0) ** 2
    gr = -np.diff(f) / np.maximum(np.diff(fs["ch"]), 1e-9) * 100 if len(f) > 1 else np.zeros(1)
    return {"id": fs["id"], "name": fs.get("name"), "ch": np.round(fs["ch"], 3).tolist(), "z": np.round(f, 4).tolist(),
            "cut_m3": round(float((fs["w"] * area).sum())), "depth_min": round(float(dep.min()), 3),
            "depth_max": round(float(dep.max()), 3), "grade_min": round(float(gr.min()), 4),
            "fall_m": round(float(f[0] - f[-1]), 3)}


def _sinkq(g: Grid, exits: list[dict], ks: float):
    return drain_squares(g, exits, ks) if any(x.get("sink") for x in exits) else None


def drain_squares(g: Grid, exits: list[dict], ks: float) -> np.ndarray:
    """(a, b) of every knot square a drawn drain's line runs through (12a)."""
    r = int(round(ks / g.spacing))
    ii, jj = np.divmod(line(g, exits, ks)[0], g.nu)
    return np.unique(np.column_stack([ii // r, jj // r]), axis=0).reshape(-1, 2)


def _band(g: Grid, exits: list[dict], ks: float):
    """Cells by a drawn drain (12a), as flat grid indices: (interior, knot, side). A bilinear knot square
    can't make a V, so with the drain through the middle of a square one side would fall away from it.
    In every square the drain line runs through, the cells strictly inside (interior) and the cells on
    its corner knots (knot) get a height of their own. The cells on the knot lines between (side) still
    blend from the knots, so the band joins the rest of the field without a step."""
    r = int(round(ks / g.spacing))
    none = np.zeros(0, dtype=np.int64)
    sq = drain_squares(g, exits, ks) if r >= 2 else np.zeros((0, 2), dtype=np.int64)
    if not len(sq):
        return none, none, none
    KV, KU = (g.nv - 1) // r + 2, (g.nu - 1) // r + 2
    S = np.zeros((KV, KU), dtype=bool)
    S[sq[:, 0], sq[:, 1]] = True
    ii, jj = np.nonzero(g.mask)
    a, b = ii // r, jj // r
    on_i, on_j = ii % r == 0, jj % r == 0
    touch = np.zeros(len(ii), dtype=bool)                  # in a drain square, its edges included
    for da in (-1, 0):
        for db in (-1, 0):
            k = ((da == 0) | on_i) & ((db == 0) | on_j)
            touch |= k & S[np.clip(a + da, 0, KV - 1), np.clip(b + db, 0, KU - 1)]
    flat = ii * g.nu + jj
    inner = S[a, b] & ~on_i & ~on_j
    return flat[inner], flat[touch & on_i & on_j], flat[touch & (on_i ^ on_j)]


def free_cells(g: Grid, exits: list[dict], ks: float) -> np.ndarray:
    """Flat grid indices of the cells that get their own height next to a drawn drain (see `_band`), and
    the cells on the drain line itself (a line cell on a knot line would otherwise blend from the very
    knots that have to sit above it)."""
    inner, knot, _ = _band(g, exits, ks)
    if not len(inner):
        return inner
    return np.unique(np.r_[inner, knot, line(g, exits, ks)[0]])


def band_rows(g: Grid, exits: list[dict], ks: float, B, fall: float, gmax: float | None, kix=None):
    """Rows for the cells by a drawn drain (12a), each falling by `fall` per m (4 ways):
      interior cells: down a tree (found on natural, 8 ways) through the interior to the drain line;
      side cells (on a knot line): into the interior cell beside them (the lower on natural);
      knot cells: across into the interior cell beside them (diagonal; the water runs 8 ways), and the
      knot itself (which the field outside the band blends from) sits on or above its cell, so the
      field round a drain square can't dip into a hollow at its corner.
    So water anywhere in the band reaches the drain, and no knot line has to bend. A free cell also keeps
    within the max grade `gmax` (per m, None = no limit) of each neighbour. Returns [(rows, lo, hi, tag)]."""
    inner, knot, side = _band(g, exits, ks)
    if not len(inner):
        return []
    lc = line(g, exits, ks)[0]
    flat = np.flatnonzero(g.mask.ravel())
    row_of = np.full(g.mask.size, -1)
    row_of[flat] = np.arange(len(flat))
    seeds = np.zeros(g.mask.size, dtype=bool)
    seeds[lc] = True
    sub = np.zeros(g.mask.size, dtype=bool)
    sub[inner] = True
    sub = (sub | seeds).reshape(g.mask.shape) & g.mask
    zz = np.where(sub, g.z, np.inf).astype(np.float64)
    filled, _, parent = _flood(zz, sub, seeds.reshape(g.mask.shape) & sub, DI, DJ)     # 8 ways: cells are free here
    down = _direction(np.where(sub, filled, np.inf), sub, parent, DI, DJ, DIST)
    down[seeds] = -1
    c = inner[~seeds[inner]]
    c = c[down[c] >= 0]
    pa, pb = [c], [down[c]]

    def step_to(cells, into, ways=((0, 1), (1, 0), (0, -1), (-1, 0))):
        """Each cell → the neighbour in `into` with the lowest natural height."""
        ci, cj = np.divmod(cells, g.nu)
        best, bz = np.full(len(cells), -1), np.full(len(cells), np.inf)
        for di, dj in ways:
            x, y = ci + di, cj + dj
            ok = (x >= 0) & (x < g.nv) & (y >= 0) & (y < g.nu)
            nb = np.where(ok, x * g.nu + y, 0)
            ok &= into[nb]
            zn = np.where(ok, g.z.ravel()[nb], np.inf)
            w = zn < bz
            best[w], bz[w] = nb[w], zn[w]
        k = best >= 0
        return cells[k], best[k]
    into = np.zeros(g.mask.size, dtype=bool)
    into[inner], into[lc] = True, True
    sd = side[~seeds[side]]
    a, b = step_to(sd, into)
    pa.append(a), pb.append(b)
    a, b = step_to(knot[~seeds[knot]], into, ((1, 1), (1, -1), (-1, 1), (-1, -1), (0, 1), (1, 0), (0, -1), (-1, 0)))
    pa.append(a), pb.append(b)
    pa, pb = np.concatenate(pa), np.concatenate(pb)
    out = []
    if len(pa):
        (ai, aj), (bi, bj) = np.divmod(pa, g.nu), np.divmod(pb, g.nu)
        out.append(((B[row_of[pa]] - B[row_of[pb]]).tocsr(), fall * g.spacing * np.hypot(ai - bi, aj - bj),
                    np.full(len(pa), np.inf), "drain_min"))
    if kix is not None and len(knot):
        r = int(round(ks / g.spacing))
        ki, kj = np.divmod(knot, g.nu)
        col = kix[ki // r, kj // r]
        ok = col >= 0
        if ok.any():
            n_ok = int(ok.sum())
            Q = sparse.csr_array((np.ones(n_ok), (np.arange(n_ok), col[ok])), shape=(n_ok, B.shape[1]))
            out.append(((Q - B[row_of[knot[ok]]]).tocsr(), np.zeros(n_ok), np.full(n_ok, np.inf), "drain_min"))
    free = np.unique(np.r_[inner, knot, lc])
    if gmax is not None and len(free):
        fi, fj = np.divmod(free, g.nu)
        pa, pb = [], []
        for di, dj in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            x, y = fi + di, fj + dj
            ok = (x >= 0) & (x < g.nv) & (y >= 0) & (y < g.nu)
            nb = np.where(ok, x * g.nu + y, 0)
            ok &= g.mask.ravel()[nb]
            ok &= ~np.isin(nb, free) | (nb > free)        # each free–free pair once
            pa.append(free[ok]), pb.append(nb[ok])
        pa, pb = np.concatenate(pa), np.concatenate(pb)
        if len(pa):
            v = gmax * g.spacing
            out.append(((B[row_of[pa]] - B[row_of[pb]]).tocsr(), np.full(len(pa), -v), np.full(len(pa), v), "main_max"))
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


def _roots(g: Grid, kix, ks: float, cells: list[int], sinks=None, sinkq=None):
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
    for a, b in (sinkq if sinkq is not None else []):      # every square the drain line runs through (12a)
        roots[a:a + 2, b:b + 2] |= kmask[a:a + 2, b:b + 2]
    for (a, b), sink in zip(_squares(g, ks, cells), sinks):
        if sink:
            if sinkq is None:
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
    _, _, _, roots, r = _roots(g, kix, ks, cells, [bool(x.get("sink")) for x in exits], _sinkq(g, exits, ks))
    ii, jj = np.nonzero(g.mask)
    a, b = a_, b_ = ii // r, jj // r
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
    # a drawn drain (sink) takes the water only on its line, not over its whole knot square: a square's
    # low corner can sit away from the drain (step 12a)
    sink = np.zeros(roots.shape, dtype=bool)
    for a, b in (_sinkq(g, exits, ks) if any(x.get("sink") for x in exits) else []):
        sink[a:a + 2, b:b + 2] = True
    near_sink = np.zeros(len(ii), dtype=bool)
    for da in (-1, 0, 1):
        for db in (-1, 0, 1):
            k = ((da >= 0) | (ii % r == 0)) & ((db >= 0) | (jj % r == 0))
            x, y = np.clip(a_ + da, 0, sink.shape[0] - 1), np.clip(b_ + db, 0, sink.shape[1] - 1)
            near_sink |= k & sink[x, y]
    out[ii[near_sink], jj[near_sink]] = False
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
    # a drawn drain as the exit (12a): the field on its line sits at least its min depth above its floor
    lc, lf = line(g, exits, ks)
    ok = ~np.isnan(lf)
    lpos, lf = np.searchsorted(flat, lc[ok]), lf[ok]
    if info is not None:
        info["n_hold"] = len(hold)                           # rows after the base ones: holds, floors, then the tree
        info["n_floor"] = len(lpos)
    if hold:
        A = sparse.vstack([A, B[[p for p, _ in hold]]]).tocsr()
        lo = np.concatenate([lo, [h for _, h in hold]])
        hi = np.concatenate([hi, [h for _, h in hold]])
    if len(lpos):
        A = sparse.vstack([A, B[lpos]]).tocsr()
        lo, hi = np.concatenate([lo, lf]), np.concatenate([hi, np.full(len(lf), np.inf)])
    kmask, kflat, inner, seeds, rk = _roots(g, kix, ks, cells, [bool(x.get("sink")) for x in exits], _sinkq(g, exits, ks))
    knot_of = np.full(kmask.size, -1)
    knot_of[kflat] = np.arange(len(kflat))                  # knot columns first; then any free cells (12a)
    fr = np.array(_fringe_rows(g, kmask, inner | seeds, rk), dtype=np.int64).reshape(-1, 2)
    fa, fb = knot_of[fr[:, 0]], knot_of[fr[:, 1]]
    eh, ev = _edges_ok(g, kmask.shape, rk)
    # natural knot heights: weighted mean of the cells each knot carries
    wsum = B.T @ np.ones(len(z))
    q = np.where(wsum > 1e-9, (B.T @ z) / np.maximum(wsum, 1e-9), float(z.mean()))

    def kgrid(v):
        out = np.full(kmask.size, np.inf)
        out[kflat] = v[:len(kflat)]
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
    sink = None
    if any(x.get("sink") for x in exits):
        sink = np.zeros(g.mask.shape, dtype=bool)
        sink.flat[line(g, exits, ks)[0]] = True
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
    kmask, kflat, inner, roots, r = _roots(g, kix, ks, exit_cells(g, exits), [bool(x.get("sink")) for x in exits], _sinkq(g, exits, ks))
    flow = inner | roots
    ii, jj = np.nonzero(g.mask)
    a, b = ii // r, jj // r
    any_in = np.zeros(len(ii), dtype=bool)
    for da in (0, 1):
        for db in (0, 1):
            x, y = np.minimum(a + da, flow.shape[0] - 1), np.minimum(b + db, flow.shape[1] - 1)
            any_in |= flow[x, y]
    # and every cell in a square with a drain corner: the knot tree ends at those corners, but the water
    # has to reach the drain line itself, which can run anywhere through the square (12a)
    sink = np.zeros(flow.shape, dtype=bool)
    for sa, sb in (_sinkq(g, exits, ks) if any(x.get("sink") for x in exits) else []):
        sink[sa:sa + 2, sb:sb + 2] = True
    by_drain = np.zeros(len(ii), dtype=bool)
    for da in (0, 1):
        for db in (0, 1):
            x, y = np.minimum(a + da, flow.shape[0] - 1), np.minimum(b + db, flow.shape[1] - 1)
            by_drain |= sink[x, y]
    risky = np.zeros(g.mask.shape, dtype=bool)
    risky[ii[~any_in | by_drain], jj[~any_in | by_drain]] = True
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
