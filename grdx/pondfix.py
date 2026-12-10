"""Step 7a: fix a pond. Click the pond, click where it should drain to.

Suggest: first the cheap way. Can the water run out along a drain cut (least-cut path from the pond
floor to the exit, best-fit invert, no deeper than `drain_max`)? If not, grow a section out from the
pond along that path (and round its rim), 20 m more each ring, solving each on the 20 m preview grid, until the design
fits your mode and limits. Fit to my limits: skip the drain, grow the section, or say it can't be done
(the why-not fixes for the biggest section tried).

On design (step 9d): the pond and the path are found on the finished ground (`ground`), the drain is
fitted on the design, and a grown section keeps out of the designed sections (`avoid`) so designs never
overlap. A pond inside a designed section can only take a drain; otherwise re-design that section.

Nothing here is saved. The app turns an accepted answer into one event (a drain, or a section + design).
"""
from __future__ import annotations

import time

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import dijkstra

from . import channel
from .lpgrid import NoAnswer
from .surface import Surface, inside, make_grid, on_survey
from .water import Water

FINE = 5.0               # grid for finding the pond and the path, m
PREVIEW = 20.0           # grid the section grows on (and is previewed on), m
MARGIN = 200.0           # how far round the pond and the exit we look, m
LIMITS = {"drain_max": 0.5, "drain_min": 0.05, "max_cut": None, "max_fill": None,
          "main_min": 0.05, "main_max": None, "main_pct": None, "grow_max": 200.0}
MORE = 3                 # on accept, rings the full 5 m solve may add past the preview
PASS = ("import_m3", "knot", "smooth", "cross_min", "cross_max", "min_z", "max_z")   # handed to the solver as is
END_TOL = 0.05           # a drain must come out within 5 cm of the ground at the exit
WET = 0.02               # pond depth that counts, m
DIG = 20.0               # path cost: each m of ground above the pond floor costs this × length
RISE = 0.10              # a grown section takes in ground up to this far above the pond level per ring, m
SMOOTH = 10.0            # round off stair-steps and notches narrower than this, m
CORNERS = 10             # aim for no more corners than this on a grown section
TOL_MAX = 15.0           # ...but never let the edge stray more than this from the ground it follows, m


def _num(v):
    return None if v in (None, "") else float(v)


def _window(surf: Surface, pts, spacing: float, margin: float = MARGIN, ground=None, drains=None):
    p = np.asarray(pts, float)
    lo, hi = p.min(0) - margin, p.max(0) + margin
    box = [[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]]
    g = make_grid(surf, box, spacing=spacing, bearing=0.0)
    if ground is not None:                  # the finished ground: designs and drains in
        z = ground(g.e[g.mask], g.n[g.mask])
        g.z[g.mask] = np.where(np.isfinite(z), z, g.z[g.mask])   # off the survey: keep the nearest point's height
        channel.carve(g, drains)            # drains narrower than a cell still let the water out
    h = spacing / 2                         # a cell counts only if all four corners are surveyed ground
    g.survey = g.mask.copy()
    for de, dn in ((-h, -h), (h, -h), (h, h), (-h, h)):
        g.survey &= on_survey(surf, g.e + de, g.n + dn)
    return g


def find_pond(g, e: float, n: float) -> dict:
    """The pond at (or within 30 m of) the click, on the window's ground (natural or finished)."""
    w = Water(g.z, g.mask, g.spacing, min_depth=WET)
    lab, ponds = w.ponds()
    d = np.hypot(g.e - e, g.n - n)
    near = np.where(lab > 0, d, np.inf)
    c = int(np.argmin(near))
    if not np.isfinite(near.flat[c]) or near.flat[c] > 30:
        raise ValueError("No pond there. Click inside a blue pond (turn on Ponding to see them).")
    p = dict(ponds[int(lab.flat[c]) - 1])
    p["mask"] = lab == lab.flat[c]
    i, j = p["deepest"]
    p["e"], p["n"], p["floor"] = float(g.e[i, j]), float(g.n[i, j]), float(g.z[i, j])
    return p


def flow_path(g, start: tuple[int, int], end: tuple[int, int], floor: float) -> np.ndarray:
    """Least-dig path (8 ways) from the pond floor to the exit: ground above the floor costs DIG × length.
    Only surveyed ground. Returns [[E, N], ...] from pond to exit."""
    nv, nu = g.mask.shape
    over = np.maximum(g.z - floor, 0) * DIG + 1
    ok = getattr(g, "survey", g.mask).copy()
    ok[start] = ok[end] = True              # the pond floor and the exit cell always count
    over = np.where(ok, over, np.inf).ravel()
    idx = np.arange(nv * nu).reshape(nv, nu)
    r, c, w = [], [], []
    for di, dj in ((0, 1), (1, 0), (1, 1), (1, -1)):
        a = idx[max(0, -di):nv - max(0, di), max(0, -dj):nu - max(0, dj)]
        b = idx[max(0, di):nv - max(0, -di) or None, max(0, dj):nu - max(0, -dj) or None]
        a, b = a.ravel(), b.ravel()
        cost = (over[a] + over[b]) / 2 * g.spacing * np.hypot(di, dj)
        ok = np.isfinite(cost)
        r += [a[ok], b[ok]]
        c += [b[ok], a[ok]]
        w += [cost[ok], cost[ok]]
    G = sparse.csr_array((np.concatenate(w), (np.concatenate(r), np.concatenate(c))), shape=(nv * nu,) * 2)
    s, t = start[0] * nu + start[1], end[0] * nu + end[1]
    dist, pred = dijkstra(G, indices=s, return_predecessors=True)
    if not np.isfinite(dist[t]):
        raise ValueError("No way from the pond to that exit on surveyed ground")
    path = [t]
    while path[-1] != s:
        path.append(int(pred[path[-1]]))
    path = path[::-1]
    return np.column_stack([g.e.ravel()[path], g.n.ravel()[path]])


def simplify(p: np.ndarray, tol: float) -> np.ndarray:
    """Ramer–Douglas–Peucker."""
    if len(p) < 3:
        return p
    a, b = p[0], p[-1]
    ab = b - a
    L = np.hypot(*ab)
    d = (np.abs(ab[0] * (p[:, 1] - a[1]) - ab[1] * (p[:, 0] - a[0])) / L) if L else np.hypot(*(p - a).T)
    k = int(np.argmax(d))
    if d[k] <= tol:
        return np.vstack([a, b])
    return np.vstack([simplify(p[:k + 1], tol)[:-1], simplify(p[k:], tol)])


# ---------- The cheap way: a drain cut ----------

def try_drain(path: np.ndarray, pond: dict, lim: dict, base, name: str, into_drain: bool = False,
              on: str = "natural") -> dict:
    """Best-fit drain from the pond floor along the path. ok = no deeper than drain_max and it comes out
    at the ground at the exit (or the exit is on a drain)."""
    rec = channel.new(path.round(3).tolist(), name)
    rec["on"] = on
    rec["profile"].update(inlet_z=round(pond["floor"], 3), min_depth=0.0, min_grade=float(lim["drain_min"]))
    rec["source"] = "pond fix"
    try:
        ch, z = channel.best_fit(rec, base)
    except ValueError as e:
        return {"ok": False, "why": str(e)}
    rec["invert"] = {"ch": ch.round(3).tolist(), "z": z.round(4).tolist()}
    xs = channel.sections(rec, base)
    rep = channel.report(rec, xs)
    end = float(xs["ground"][-1] - xs["invert"][-1])
    why = []
    if rep["depth_max"] > float(lim["drain_max"]) + 1e-6:
        why.append(f"it would be {rep['depth_max']:.2f} m deep (your drain limit is {float(lim['drain_max']):.2f} m)")
    if end > END_TOL and not into_drain:
        why.append(f"it ends {end:.2f} m below the ground at the exit, so the water has nowhere to go")
    return {"ok": not why, "rec": rec, "xs": xs, "report": rep,
            "why": "A drain cut won't do: " + " and ".join(why) + "." if why else ""}


# ---------- The section way: grow a polygon ----------

def outline(mask: np.ndarray, g, tol: float | None = None) -> list[list[float]]:
    """Outer edge of the cells in mask (biggest 4-way piece, holes filled), as an [E, N] ring,
    straightened to within `tol` m (default half a cell)."""
    lab, k = ndimage.label(mask)
    if k == 0:
        raise ValueError("Empty area")
    big = 1 + int(np.argmax(ndimage.sum(mask, lab, range(1, k + 1))))
    m = ndimage.binary_fill_holes(lab == big)
    nv, nu = m.shape
    pad = np.pad(m, 1)
    # directed edges with the inside on the left, in corner coords (row, col) of the padded grid
    nxt = {}
    for i, j in zip(*np.nonzero(pad)):
        if not pad[i - 1, j]:
            nxt.setdefault((i, j + 1), []).append((i, j))          # top edge, going "left" (col −)
        if not pad[i + 1, j]:
            nxt.setdefault((i + 1, j), []).append((i + 1, j + 1))
        if not pad[i, j - 1]:
            nxt.setdefault((i, j), []).append((i + 1, j))
        if not pad[i, j + 1]:
            nxt.setdefault((i + 1, j + 1), []).append((i, j + 1))
    start = min(nxt)
    ring, cur, prev = [start], start, None
    while True:
        opts = nxt[cur]
        if len(opts) > 1 and prev is not None:                     # a pinch: turn the same way every time
            din = (cur[0] - prev[0], cur[1] - prev[1])
            opts = sorted(opts, key=lambda q: din[0] * (q[1] - cur[1]) - din[1] * (q[0] - cur[0]))
        q = opts.pop(0)
        prev, cur = cur, q
        if cur == start:
            break
        ring.append(cur)
    r = np.array(ring, float) - 1.5                                # corner (i, j) → cell index i − 0.5
    # cell index → E, N (the grid is affine)
    e0, n0 = g.e[0, 0], g.n[0, 0]
    die, din_ = (g.e[1, 0] - e0, g.n[1, 0] - n0) if nv > 1 else (0.0, g.spacing)
    dje, djn = (g.e[0, 1] - e0, g.n[0, 1] - n0) if nu > 1 else (g.spacing, 0.0)
    en = np.column_stack([e0 + r[:, 0] * die + r[:, 1] * dje, n0 + r[:, 0] * din_ + r[:, 1] * djn])
    en = simplify(np.vstack([en, en[:1]]), g.spacing / 2 if tol is None else tol)[:-1]
    return en.round(3).tolist()


def with_corner(ring: list, p) -> list:
    """The ring with p as a corner, put in the edge it is nearest (so straightening never cuts the exit off)."""
    c = np.asarray(ring, float)
    a, b = c, np.roll(c, -1, axis=0)
    ab = b - a
    t = np.clip(((p[0] - a[:, 0]) * ab[:, 0] + (p[1] - a[:, 1]) * ab[:, 1]) / np.maximum((ab ** 2).sum(1), 1e-12), 0, 1)
    d = np.hypot(a[:, 0] + t * ab[:, 0] - p[0], a[:, 1] + t * ab[:, 1] - p[1])
    k = int(np.argmin(d))
    if min(np.hypot(*(c[k] - p)), np.hypot(*(c[(k + 1) % len(c)] - p))) < FINE:
        return ring                         # a corner is already there
    return ring[:k + 1] + [[round(float(p[0]), 3), round(float(p[1]), 3)]] + ring[k + 1:]


def _disk(r_cells: int) -> np.ndarray:
    k = np.arange(-r_cells, r_cells + 1)
    return np.hypot(*np.meshgrid(k, k)) <= r_cells + 1e-9


def tidy(area: np.ndarray, g, keep=None, corners: int = CORNERS) -> list[list[float]]:
    """A section edge that follows `area` with few corners: round off the stair-steps and notches,
    then straighten as far as it takes (up to TOL_MAX m off) to get down to `corners` corners."""
    r = max(1, int(round(SMOOTH / g.spacing)))
    pad = np.pad(area, r + 1)
    sm = ndimage.binary_opening(ndimage.binary_closing(pad, _disk(r)), _disk(r))[r + 1:-r - 1, r + 1:-r - 1]
    sm = sm & (area if keep is None else keep)                 # filling a notch never goes off the allowed ground
    if not sm.any():
        sm = area
    tol, best = g.spacing, None
    while tol <= TOL_MAX + 1e-9:
        best = outline(sm, g, tol)
        if len(best) <= corners:
            break
        tol += g.spacing / 2
    return best


def _bearing(a, b) -> float:
    return float(np.degrees(np.arctan2(b[0] - a[0], b[1] - a[1])) % 360)


def settings_for(mode: str, lim: dict, pond: dict, to: tuple[float, float], spacing: float) -> dict:
    brg = _bearing((pond["e"], pond["n"]), to)
    if mode == "plane":                                            # no grade typed: best fit along the bearing
        if _num(lim.get("main_pct")) is None:
            return {"method": "bestfit", "bearing": round(brg, 2), "spacing": spacing}
        return {"method": "plane", "bearing": round(brg, 2), "main_pct": float(lim["main_pct"]),
                "cross_pct": 0.0, "spacing": spacing}
    s = {"method": "lp" if mode == "variable" else "drain", "bearing": round(brg, 2), "spacing": spacing,
         "max_cut": _num(lim.get("max_cut")), "max_fill": _num(lim.get("max_fill")), "knot": 20.0}
    for k in PASS:                                                 # anything a why-not fix set
        if _num(lim.get(k)) is not None:
            s[k] = float(lim[k])
    if mode == "variable":
        s.update(main_min=_num(lim.get("main_min")), main_max=_num(lim.get("main_max")))
    else:
        s.update(drain_min=float(lim["drain_min"]), main_max=_num(lim.get("main_max")),
                 exits=[{"e": round(to[0], 2), "n": round(to[1], 2), "below": 0.0}])
    return s


def drains_to(rec, g, d, pond_en, to, lim) -> str:
    """'' when the design takes the pond's water to the exit; else why not."""
    st = rec["stats"]
    if rec["method"] in ("plane", "bestfit"):                      # planes don't hold limits: check them
        for k in ("max_cut", "max_fill"):
            if _num(lim.get(k)) is not None and st[k] > float(lim[k]) + 1e-3:
                return f"{k.replace('_', ' ')} {st[k]:.2f} m is over your {float(lim[k]):.2f} m"
    if rec["method"] == "drain":
        return "" if rec["drains"]["ok"] else f"{rec['drains']['stuck_m2']:,} m² doesn't drain to the exit"
    w = Water(d, g.mask, g.spacing, min_depth=WET)
    _, ponds = w.ponds()
    if ponds:
        return f"it still holds {round(sum(p['volume_m3'] for p in ponds)):,} m³ of water"
    ii, jj = np.nonzero(g.mask)
    k = int(np.argmin(np.hypot(g.e[ii, jj] - pond_en[0], g.n[ii, jj] - pond_en[1])))
    c, nu = int(ii[k] * g.nu + jj[k]), g.nu
    for _ in range(g.z.size):
        if w.down[c] < 0:
            break
        c = int(w.down[c])
    i, j = divmod(c, nu)
    miss = float(np.hypot(g.e[i, j] - to[0], g.n[i, j] - to[1]))
    return "" if miss <= 2 * g.spacing + 10 else f"the water leaves {miss:.0f} m from the exit"


def _avoided(e, n, avoid) -> np.ndarray:
    out = np.zeros(np.shape(e), bool)
    for _, poly in avoid or ():
        out |= inside(poly, e, n)
    return out


def grow(surf: Surface, pond: dict, g5, path: np.ndarray, to, mode: str, lim: dict, work=None,
         spacing: float = PREVIEW, ring0: float = PREVIEW, ring_max: float | None = None, avoid=None,
         ground=None, drains=None) -> dict:
    """Grow a section out from the pond along the path, a 20 m ring at a time, until a design solved on
    `spacing` fits. Rings start at ring0 (the accept step starts where the preview fitted)."""
    from .design import solve
    # the shape is worked out on the 5 m grid (round, follows the ground); only the solve is on `spacing`
    g = _window(surf, [path.min(0), path.max(0)], FINE, margin=float(lim["grow_max"]) + 2 * PREVIEW,
                ground=ground, drains=drains)
    A = np.linalg.inv([[g.e[1, 0] - g.e[0, 0], g.e[0, 1] - g.e[0, 0]],
                       [g.n[1, 0] - g.n[0, 0], g.n[0, 1] - g.n[0, 0]]])   # E, N → cell (i, j)

    def ci(e, n):
        ij = np.rint(A @ np.vstack([np.ravel(e) - g.e[0, 0], np.ravel(n) - g.n[0, 0]])).astype(int)
        return np.clip(ij[0], 0, g.e.shape[0] - 1), np.clip(ij[1], 0, g.e.shape[1] - 1)

    seed = np.zeros(g.mask.shape, bool)     # the pond and the path
    seed[ci(g5.e[pond["mask"]], g5.n[pond["mask"]])] = True
    for (x1, y1), (x2, y2) in zip(path[:-1], path[1:]):
        k = max(2, int(np.hypot(x2 - x1, y2 - y1) / (FINE / 2)))
        seed[ci(np.linspace(x1, x2, k), np.linspace(y1, y2, k))] = True
    d = ndimage.distance_transform_edt(~seed) * FINE
    wet = np.zeros(g.mask.shape, bool)
    wet[ci(g5.e[pond["mask"]], g5.n[pond["mask"]])] = True
    dp = ndimage.distance_transform_edt(~wet) * FINE    # from the pond alone
    tail = path[-1] - path[max(0, len(path) - 4)]
    ahead = ((g.e - to[0]) * tail[0] + (g.n - to[1]) * tail[1]) > 0   # past the exit: out (exit on the edge)
    over = np.zeros(g.mask.shape, bool)     # a cell touching a designed section (any corner) is out,
    h = FINE / 2                            # and so is a band round it the straightening could cut across
    for de, dn in ((-h, -h), (h, -h), (h, h), (-h, h)) if avoid else ():
        over |= _avoided(g.e + de, g.n + dn, avoid)
    if over.any():
        over = ndimage.distance_transform_edt(~over) * FINE <= TOL_MAX
    keep = g.survey & ~ahead & ~over        # never past the survey, never over a design
    z = np.where(g.mask, g.z, np.inf)
    level = float(pond.get("level", pond["floor"]))

    def ring(r):
        """Everything within r of the pond and path, plus the rim round the pond (ground from its level
        up to RISE a ring above it, within 2r of the pond) so the edge follows the lay of the land, not a
        box. Ground below the level (falling away past the spill) isn't rim: it would widen the exit."""
        low = (z >= level - WET) & (z <= level + RISE * r / PREVIEW) & (dp <= 2 * r) & keep
        lab, _ = ndimage.label(low | seed)
        low &= np.isin(lab, np.unique(lab[seed]))
        a = ((d <= r) | low) & keep
        lab, k = ndimage.label(a)
        if k > 1:                           # the piece with the pond in it
            a = lab == np.bincount(lab[seed & a]).argmax() if (seed & a).any() else a
        return a

    st = settings_for(mode, lim, pond, to, spacing)
    if work:
        st["_work"] = work
    tried = []
    r, rmax = PREVIEW, float(lim["grow_max"] if ring_max is None else ring_max)
    while r < ring0 - 1e-6:
        r += PREVIEW
    while True:
        area = ring(r)
        coords = with_corner(tidy(area, g, keep), to)
        try:
            rec, gg, dd = solve(surf, coords, st)
            why = drains_to(rec, gg, dd, (pond["e"], pond["n"]), to, lim)
        except NoAnswer as e:
            rec, why = None, "no design fits: " + str(e).split(".")[0].lower()
        except ValueError as e:
            rec, why = None, str(e)
        tried.append({"ring_m": r, "ha": round(float(area.sum()) * FINE ** 2 / 1e4, 2), "why": why})
        if rec is not None and not why:
            out = {k: v for k, v in st.items() if k != "_work"}
            return {"fits": True, "coords": coords, "settings": out, "stats": rec["stats"], "tried": tried,
                    "ring_m": r, "rec": rec, "grid": gg, "design": dd}
        if r >= rmax:
            break
        r += PREVIEW
    return {"fits": False, "coords": coords, "settings": {k: v for k, v in st.items() if k != "_work"},
            "tried": tried, "_st": st}


def fix(surf: Surface, pond_en, to, way: str = "suggest", mode: str = "variable", limits: dict | None = None,
        base=None, work=None, into_drain: bool = False, ground=None, avoid=None, drains=None) -> dict:
    """The whole pond fix. Returns a preview (nothing saved):
    {"pond", "path", "fits", "how": "drain" | "section", "drain": {...} | "section": {...}, "tried", "whynot"?}"""
    t0 = time.perf_counter()
    lim = {**LIMITS, **{k: v for k, v in (limits or {}).items() if v not in (None, "") or k in LIMITS}}
    for k in ("drain_max", "drain_min", "main_pct", "grow_max"):
        if lim.get(k) in (None, ""):
            lim[k] = LIMITS[k]
    if mode not in ("plane", "variable", "drain"):
        raise ValueError(f"Unknown mode {mode}")
    to = (float(to[0]), float(to[1]))
    on = "natural" if ground is None else "design"
    g5 = _window(surf, [pond_en, to], FINE, ground=ground, drains=drains)
    pond = find_pond(g5, float(pond_en[0]), float(pond_en[1]))
    if pond["mask"].flat[int(np.argmin(np.hypot(g5.e - to[0], g5.n - to[1])))]:
        raise ValueError("The exit is inside the pond. Click outside it, where the water should go.")
    if not on_survey(surf, np.array([to[0]]), np.array([to[1]]))[0]:
        raise ValueError("The exit is off the survey. Click on surveyed ground.")
    ii, jj = np.nonzero(g5.survey)
    k = int(np.argmin(np.hypot(g5.e[ii, jj] - to[0], g5.n[ii, jj] - to[1])))
    path = flow_path(g5, pond["deepest"], (int(ii[k]), int(jj[k])), pond["floor"])
    path = simplify(path, FINE / 2)
    path[-1] = to
    if len(path) > 2 and np.hypot(*(path[-2] - path[-1])) < FINE:   # no stub leg at the exit
        path = np.delete(path, -2, axis=0)
    base = base or ground or (lambda e, n: surf.height(e, n))
    pub = {k: pond[k] for k in ("id", "area_m2", "volume_m3", "max_depth", "level", "e", "n", "floor")}
    out = {"pond": pub, "path": path.round(2).tolist(), "way": way, "mode": mode, "limits": lim, "on": on}
    if way == "suggest":
        dr = try_drain(path, pond, lim, base, "Pond drain", into_drain, on)
        out["drain_try"] = dr.get("why", "")
        if dr["ok"]:
            out.update(fits=True, how="drain", drain=dr, seconds=round(time.perf_counter() - t0, 2))
            return out
    held = _avoided(g5.e[pond["mask"]], g5.n[pond["mask"]], avoid)
    if held.mean() > 0.5:                   # the pond is in a designed section: a new section can't go there
        k = [nm for nm, poly in avoid if inside(poly, g5.e[pond["mask"]], g5.n[pond["mask"]]).mean() > 0.25]
        raise ValueError(f"This pond is inside {', '.join(k) or 'a designed section'}, so a new section can't "
                         f"go over it. " + (out.get("drain_try") + " " if out.get("drain_try") else "")
                         + "Use Suggest for a drain, or re-design that section (Drain to exit, with an exit here).")
    sec = grow(surf, pond, g5, path, to, mode, lim, work, avoid=avoid, ground=ground, drains=drains)
    out.update(fits=sec["fits"], how="section", section=sec, tried=sec["tried"])
    if not sec["fits"] and mode != "plane":
        from .whynot import explain
        out["whynot"] = explain(surf, sec["coords"], sec["_st"])
    sec.pop("_st", None)
    out["seconds"] = round(time.perf_counter() - t0, 2)
    return out


def solve_full(surf: Surface, prev: dict, work=None, ground=None, avoid=None, drains=None) -> dict:
    """Accept a section preview: solve at 5 m from the ring that fitted on 20 m. If the 5 m design
    doesn't fit, grow up to MORE rings more (each a full solve). Returns grow()'s answer at 5 m."""
    sec, lim = prev["section"], prev["limits"]
    to = tuple(prev["path"][-1])
    g5 = _window(surf, [(prev["pond"]["e"], prev["pond"]["n"]), to], FINE, ground=ground, drains=drains)
    pond = find_pond(g5, prev["pond"]["e"], prev["pond"]["n"])
    r0 = sec.get("ring_m", PREVIEW)
    out = grow(surf, pond, g5, np.asarray(prev["path"], float), to, prev["mode"], lim, work,
               spacing=FINE, ring0=r0, ring_max=r0 + MORE * PREVIEW, avoid=avoid, ground=ground, drains=drains)
    if not out["fits"] and prev["mode"] != "plane":
        from .whynot import explain
        out["whynot"] = explain(surf, out["coords"], out["_st"])
    out.pop("_st", None)
    return out
