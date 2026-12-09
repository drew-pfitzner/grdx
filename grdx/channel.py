"""Drains (step 6c): a drawn line with a profile (invert) and a cross section, cut into the surface.

(Module is "channel" because drain.py is the step-6 drain-to-exit design. In the app both say "drain".)

A drain record (lives in the event log, like a section):
  path     [[E, N], …]  inlet first, outlet last. Left/right = facing downstream.
  profile  {inlet_z, outlet_z (None = free), min_grade, max_grade (%), min_depth (m),
            smooth (% change of grade per 100 m, None = off), step (m between stations),
            pins [[chainage, z], …] (profile points dragged by hand: held in the best fit)}
  shapes   [{ch, type v|trap|box, base, bl, br (batter 1:x each side), edge field|width, width,
             bank_l / bank_r {on, h, top, batter, gap}}, …]  sorted by chainage; numbers blend
            linearly between them, the type and edge come from the one at or before.
  on       "design" (cut into the section design where there is one, natural elsewhere) or "natural"
  spoil    "banks" or "balance" (spare spoil counted in the section balance)
  invert   {"ch": […], "z": […]}  the solved invert, kept so the drain stays put if the ground changes.

Ground is a function base(e, n) → heights (the app builds it from natural + section designs).
Volumes come from true cross sections every station (0.25 m across), by average end area.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from scipy.optimize import linprog
from scipy import sparse

PROFILE = {"inlet_z": None, "outlet_z": None, "min_grade": 0.05, "max_grade": None, "min_depth": 0.3,
           "max_depth": None, "smooth": None, "step": 2.0, "pins": []}
BANK = {"on": False, "h": 0.4, "top": 1.0, "batter": 3.0, "gap": 1.0}
SHAPE = {"ch": 0.0, "type": "trap", "base": 1.0, "bl": 3.0, "br": 3.0, "edge": "field", "width": 12.0,
         "bank_l": BANK, "bank_r": BANK}
NUM = ("base", "bl", "br", "width")
BANK_NUM = ("h", "top", "batter", "gap")
REACH = 40.0          # how far across (each side) a cross section looks, m
DO = 0.25             # cross-section sample spacing, m
FILL_COST = 20.0      # best fit: an invert above ground costs this × base area per m (it's a bank, not a drain)


def _num(v, d=None):
    return d if v in (None, "") else float(v)


def clean_path(path) -> list[list[float]]:
    c = [[round(float(e), 3), round(float(n), 3)] for e, n in path]
    c = [p for i, p in enumerate(c) if i == 0 or p != c[i - 1]]
    if len(c) < 2:
        raise ValueError("A drain needs at least 2 points")
    return c


def new(path, name: str) -> dict:
    return {"name": name, "path": clean_path(path), "profile": dict(PROFILE), "shapes": [dict(SHAPE)],
            "on": "design", "spoil": "banks"}


# ---------- Geometry ----------

def chainage(path) -> np.ndarray:
    p = np.asarray(path, dtype=float)
    return np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]


def stations(path, step: float = 2.0):
    """Chainage every `step` m plus every bend. Returns (ch, E, N, unit-left normal (2, n))."""
    p = np.asarray(path, dtype=float)
    cv = chainage(p)
    L = cv[-1]
    if L <= 0:
        raise ValueError("The drain has no length")
    n = max(int(np.ceil(L / max(step, 0.25))), 1)
    ch = np.unique(np.r_[np.linspace(0, L, n + 1), cv])
    e, nn = np.interp(ch, cv, p[:, 0]), np.interp(ch, cv, p[:, 1])
    seg = np.diff(p, axis=0)
    seg = seg / np.maximum(np.hypot(*seg.T), 1e-9)[:, None]
    k = np.clip(np.searchsorted(cv, ch, side="right") - 1, 0, len(seg) - 1)
    t = seg[k].copy()
    bend = np.isin(ch, cv[1:-1])                      # at a bend: halfway between the two legs
    kb = np.searchsorted(cv, ch[bend]) - 1
    t[bend] = seg[kb] + seg[kb + 1]
    t /= np.maximum(np.hypot(*t.T), 1e-9)[:, None]
    left = np.array([-t[:, 1], t[:, 0]])               # 90° anticlockwise from downstream
    return ch, e, nn, left


def locate(path, e, n):
    """Nearest point on the drain for each (e, n): (chainage, signed offset, + = left)."""
    p = np.asarray(path, dtype=float)
    cv = chainage(p)
    e, n = np.asarray(e, dtype=float), np.asarray(n, dtype=float)
    best_d = np.full(e.shape, np.inf)
    ch, off = np.zeros(e.shape), np.zeros(e.shape)
    for k, ((x1, y1), (x2, y2)) in enumerate(zip(p[:-1], p[1:])):
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = np.clip(((e - x1) * dx + (n - y1) * dy) / L2, 0, 1) if L2 else np.zeros(e.shape)
        px, py = x1 + t * dx, y1 + t * dy
        d = np.hypot(e - px, n - py)
        side = np.sign(dx * (n - y1) - dy * (e - x1))  # + = left of travel
        w = d < best_d
        best_d[w], ch[w], off[w] = d[w], cv[k] + t[w] * np.sqrt(L2), (side * d)[w]
    return ch, off


def shape_at(shapes: list[dict], ch: np.ndarray) -> dict:
    """Shape numbers at each chainage (arrays): blended between keyframes; type/edge from the one before."""
    sh = sorted(({**SHAPE, **s, "bank_l": {**BANK, **(s.get("bank_l") or {})},
                  "bank_r": {**BANK, **(s.get("bank_r") or {})}} for s in shapes), key=lambda s: float(s["ch"]))
    kc = np.array([float(s["ch"]) for s in sh])
    ch = np.asarray(ch, dtype=float)
    out = {k: np.interp(ch, kc, [float(s[k]) for s in sh]) for k in NUM}
    k = np.clip(np.searchsorted(kc, ch, side="right") - 1, 0, len(sh) - 1)
    out["type"] = np.array([sh[i]["type"] for i in k])
    out["edge"] = np.array([sh[i]["edge"] for i in k])
    for side in ("bank_l", "bank_r"):
        out[side] = {b: np.interp(ch, kc, [float(s[side][b]) for s in sh]) for b in BANK_NUM}
        out[side]["on"] = np.array([bool(sh[i][side]["on"]) for i in k])
    box = out["type"] == "box"
    v = out["type"] == "v"
    out["bl"] = np.where(box, 0.0, out["bl"])
    out["br"] = np.where(box, 0.0, out["br"])
    out["base"] = np.where(v, 0.0, out["base"])
    return out


def channel_z(off, inv, base, bl, br, edge_w):
    """Drain surface at offset `off` (no ground yet): +inf where the drain doesn't reach."""
    a = np.abs(off) - base / 2
    m = np.where(off > 0, bl, br)
    z = np.where(a <= 0, inv, np.where(m > 0, inv + np.maximum(a, 0) / np.where(m > 0, m, 1), np.inf))
    return np.where(np.isfinite(edge_w) & (np.abs(off) > edge_w / 2), np.inf, z)


def _bank(o_out, gt, h, top, bm):
    """Bank height at distance o_out outward from its inner toe (toe ground gt)."""
    run = h * bm
    drop = np.maximum(0, np.maximum(run - o_out, o_out - run - top))
    return np.where((o_out >= 0) & (h > 0), gt + h - drop / np.maximum(bm, 1e-6), -np.inf)


# ---------- Cross sections ----------

def sections(rec: dict, base, inv: np.ndarray | None = None, ch=None) -> dict:
    """Every station: ground, invert, cut/fill area, top edges and bank toes. inv None = the saved invert."""
    prof = {**PROFILE, **rec.get("profile", {})}
    ch_, e, n, left = stations(rec["path"], float(prof["step"]))
    if inv is None:
        sv = rec.get("invert") or {}
        if not sv.get("ch"):
            raise ValueError("No invert yet: run best fit")
        inv = np.interp(ch_, sv["ch"], sv["z"])
    sh = shape_at(rec["shapes"], ch_)
    o = np.arange(-REACH, REACH + DO / 2, DO)
    E = e[:, None] + o[None, :] * left[0][:, None]
    N = n[:, None] + o[None, :] * left[1][:, None]
    G = base(E.ravel(), N.ravel()).reshape(E.shape)
    G = np.where(np.isnan(G), np.nanmin(G) if np.isfinite(G).any() else 0, G)
    O = np.broadcast_to(o, G.shape)
    ew = np.where(sh["edge"] == "width", sh["width"], np.inf)[:, None]
    zc = channel_z(O, inv[:, None], sh["base"][:, None], sh["bl"][:, None], sh["br"][:, None], ew)
    D = np.minimum(G, zc)
    ground = G[:, len(o) // 2]
    # top edge each side: where the drain stops cutting, walking out from the centre
    cutting = zc < G
    mid = len(o) // 2
    lt, rt = np.zeros(len(ch_)), np.zeros(len(ch_))
    for i in range(len(ch_)):
        r = np.flatnonzero(~cutting[i, mid:])
        lt[i] = o[mid + r[0]] - DO / 2 if len(r) else o[-1]   # halfway to the last cutting sample
        r = np.flatnonzero(~cutting[i, :mid + 1][::-1])
        rt[i] = -o[mid - r[0]] - DO / 2 if len(r) else -o[0]
    toes = {}
    for side, sgn, edge in (("bank_l", 1, lt), ("bank_r", -1, rt)):
        b = sh[side]
        toe = edge + b["gap"]
        gt = np.array([np.interp(sgn * t, o, G[i]) for i, t in enumerate(toe)])
        on = b["on"]
        zb = _bank(sgn * O - toe[:, None], gt[:, None], np.where(on, b["h"], 0)[:, None],
                   b["top"][:, None], b["batter"][:, None])
        D = np.maximum(D, np.where(sgn * O > 0, zb, -np.inf))
        toes[side] = (toe, gt, on)
    cut_a = np.maximum(G - D, 0).sum(axis=1) * DO
    fill_a = np.maximum(D - G, 0).sum(axis=1) * DO
    return {"ch": ch_, "e": e, "n": n, "ground": ground, "invert": inv, "cut_a": cut_a, "fill_a": fill_a,
            "lt": lt, "rt": rt, "toes": toes, "shape": sh, "o": o, "G": G, "D": D}


def _trap(y, x):
    return float(np.sum((y[1:] + y[:-1]) / 2 * np.diff(x))) if len(x) > 1 else 0.0


def report(rec: dict, xs: dict, ratio: float = 1.4) -> dict:
    """Cut/fill for the drain alone, length, depth range, spoil."""
    cut, fill = _trap(xs["cut_a"], xs["ch"]), _trap(xs["fill_a"], xs["ch"])
    depth = xs["ground"] - xs["invert"]
    gr = -np.diff(xs["invert"]) / np.maximum(np.diff(xs["ch"]), 1e-9) * 100
    spare = cut - ratio * fill
    return {"length_m": round(float(xs["ch"][-1]), 1), "cut_m3": round(cut), "fill_m3": round(fill),
            "net_m3": round(cut - fill), "spare_m3": round(spare),
            "depth_min": round(float(depth.min()), 3), "depth_max": round(float(depth.max()), 3),
            "grade_min": round(float(gr.min()), 4) if len(gr) else 0, "grade_max": round(float(gr.max()), 4) if len(gr) else 0,
            "fall_m": round(float(xs["invert"][0] - xs["invert"][-1]), 3),
            "top_max": round(float((xs["lt"] + xs["rt"]).max()), 2), "spoil": rec.get("spoil", "banks")}


# ---------- Best-fit invert ----------

def best_fit(rec: dict, base) -> tuple[np.ndarray, np.ndarray]:
    """The cheapest invert (least cut, by cross-section area) within the profile limits.
    LP on the stations: z_i, plus t_i ≥ cut area as tangents to the (convex) area-vs-depth curve."""
    prof = {**PROFILE, **rec.get("profile", {})}
    ch, e, n, _ = stations(rec["path"], float(prof["step"]))
    g = base(e, n)
    if np.isnan(g).all():
        raise ValueError("The drain is off the survey")
    g = np.where(np.isnan(g), np.nanmean(g), g)
    sh = shape_at(rec["shapes"], ch)
    b, m = sh["base"], (sh["bl"] + sh["br"]) / 2
    N = len(ch)
    w = np.gradient(ch) if N > 1 else np.ones(1)             # length each station stands for
    dch = np.diff(ch)
    mind = _num(prof["min_depth"], 0.0)
    dmax = max(float(g.max() - g.min()) + mind + 2.0, 3.0)
    ks = np.linspace(0, dmax, 12)
    rows, lo, hi = [], [], []

    def row(cols, vals, l, h):
        rows.append((cols, vals))
        lo.append(l)
        hi.append(h)

    # t_i ≥ A(dk) + A'(dk)(d − dk), d = g − z  →  t + A'(dk)·z ≥ A(dk) − A'(dk)dk + A'(dk)g
    for i in range(N):
        for dk in ks:
            A, dA = b[i] * dk + m[i] * dk * dk, b[i] + 2 * m[i] * dk
            row([N + i, i], [1.0, dA], A - dA * dk + dA * g[i], np.inf)
        # above ground: a fill, costed heavy so best fit avoids it
        row([N + i, i], [1.0, -FILL_COST * max(b[i], 1.0)], -FILL_COST * max(b[i], 1.0) * g[i], np.inf)
    gmin, gmax = _num(prof["min_grade"]), _num(prof["max_grade"])
    for i in range(N - 1):                                   # z_i − z_{i+1} between min and max fall
        row([i, i + 1], [1.0, -1.0], -np.inf if gmin is None else gmin / 100 * dch[i],
            np.inf if gmax is None else gmax / 100 * dch[i])
    sm = _num(prof["smooth"])
    if sm is not None:
        for i in range(N - 2):                               # change of grade ≤ sm %/100 m
            a, c = dch[i], dch[i + 1]
            lim = sm / 100 * (a + c) / 2 / 100
            row([i, i + 1, i + 2], [1 / a, -1 / a - 1 / c, 1 / c], -lim, lim)
    maxd = _num(prof.get("max_depth"))
    bounds = [(None if maxd is None else float(gi) - maxd, float(gi) - mind if mind else None) for gi in g] + [(0, None)] * N
    fix = {}
    if _num(prof["inlet_z"]) is not None:
        fix[0] = float(prof["inlet_z"])
    if _num(prof["outlet_z"]) is not None:
        fix[N - 1] = float(prof["outlet_z"])
    for c, z in prof.get("pins") or []:
        fix[int(np.argmin(np.abs(ch - float(c))))] = float(z)
    for i, z in fix.items():
        bounds[i] = (z, z)
    r_, c_, v_ = [], [], []
    for k, (cols, vals) in enumerate(rows):
        r_ += [k] * len(cols)
        c_ += cols
        v_ += vals
    A = sparse.csr_array((v_, (r_, c_)), shape=(len(rows), 2 * N))
    lo, hi = np.array(lo), np.array(hi)
    # linprog wants A_ub x ≤ b_ub: split the two-sided rows
    up, dn = np.isfinite(hi), np.isfinite(lo)
    A_ub = sparse.vstack([A[up], -A[dn]]).tocsr()
    b_ub = np.r_[hi[up], -lo[dn]]
    cost = np.r_[np.zeros(N), w]
    res = linprog(cost, A_ub=A_ub, b_ub=b_ub, bounds=bounds, method="highs")
    if res.status != 0:
        raise ValueError(why_not(prof, ch, g, fix))
    return ch, res.x[:N]


def floor_spec(rec: dict, base, step: float) -> dict:
    """A drain's floor as LP columns in a section's Drain to exit solve (step 12b): its stations (every
    `step` m and each bend, the whole drain, inlet to outlet), the ground there (`base`, the finished
    ground without the section being solved), the shape (base width, mean batter) for the cut area,
    the length each station stands for, and the profile limits: min/max grade, min/max depth and the
    held heights (inlet, outlet, pins)."""
    prof = {**PROFILE, **rec.get("profile", {})}
    ch, e, n, _ = stations(rec["path"], max(float(prof["step"]), step))
    g = base(e, n)
    if np.isnan(g).all():
        raise ValueError("The drain is off the survey")
    ok = ~np.isnan(g)
    g = np.where(ok, g, np.interp(ch, ch[ok], g[ok]))         # off the survey: the nearest height along it
    sh = shape_at(rec["shapes"], ch)
    fix = {}
    if _num(prof["inlet_z"]) is not None:
        fix[0] = float(prof["inlet_z"])
    if _num(prof["outlet_z"]) is not None:
        fix[len(ch) - 1] = float(prof["outlet_z"])
    for c, z in prof.get("pins") or []:
        fix[int(np.argmin(np.abs(ch - float(c))))] = float(z)
    return {"id": rec.get("id"), "name": rec.get("name"), "path": rec["path"], "on": rec.get("on", "design"),
            "ch": ch, "e": e, "n": n, "ground": g, "b": np.asarray(sh["base"], float),
            "m": (np.asarray(sh["bl"], float) + np.asarray(sh["br"], float)) / 2,
            "w": np.gradient(ch) if len(ch) > 1 else np.ones(1),
            "min_grade": _num(prof["min_grade"]), "max_grade": _num(prof["max_grade"]),
            "min_depth": _num(prof["min_depth"], 0.0), "max_depth": _num(prof.get("max_depth")), "fix": fix}


def why_not(prof, ch, g, fix) -> str:
    """Plain reason a profile has no answer (the common ones)."""
    gmin, gmax = _num(prof["min_grade"]), _num(prof["max_grade"])
    mind = _num(prof["min_depth"], 0.0)
    pts = sorted(fix.items())
    for (i, a), (j, b) in zip(pts[:-1], pts[1:]):
        d = float(ch[j] - ch[i])
        need = (a - b) / d * 100 if d else 0
        if gmin is not None and need < gmin - 1e-9:
            return (f"No invert fits: from ch {ch[i]:.0f} to {ch[j]:.0f} m the held heights fall {need:.3f} %, "
                    f"under the {gmin} % min grade. Lower the outlet, raise the inlet, or drop the min grade.")
        if gmax is not None and need > gmax + 1e-9:
            return (f"No invert fits: from ch {ch[i]:.0f} to {ch[j]:.0f} m the held heights fall {need:.3f} %, "
                    f"over the {gmax} % max grade.")
    for i, z in pts:
        if mind and z > g[i] - mind + 1e-9:
            return (f"No invert fits: the height held at ch {ch[i]:.0f} m ({z:.3f}) is less than "
                    f"{mind} m below ground ({g[i]:.3f}).")
    if gmin is not None and fix:
        return (f"No invert fits: with a {gmin} % min grade and {mind} m min depth the drain can't stay "
                f"under the ground and meet the held heights. Try a lower min grade or smoothing.")
    if _num(prof.get("max_depth")) is not None:
        return (f"No invert fits: to keep a {gmin} % min grade the drain would have to go deeper than its "
                f"{_num(prof['max_depth'])} m max depth. Allow it deeper, or drop the min grade.")
    return "No invert fits these limits. Loosen the smoothing or the grades."


# ---------- Merge into a surface ----------

def burn(rec: dict, xs: dict, e, n, z) -> np.ndarray:
    """Heights z at points (e, n) with the drain cut in and banks built. Points the drain doesn't reach
    are unchanged. Uses each point's own height as ground, so it works on any grid (design or natural)."""
    e, n, z = np.asarray(e, float), np.asarray(n, float), np.asarray(z, float)
    ch, off = locate(rec["path"], e, n)
    L = xs["ch"][-1]
    near = (np.abs(off) <= REACH) & (ch > 0) & (ch < L) | (np.abs(off) <= REACH / 4)
    out = z.copy()
    if not near.any():
        return out
    c, o, g = ch[near], off[near], z[near]
    sh = shape_at(rec["shapes"], c)
    inv = np.interp(c, xs["ch"], xs["invert"])
    ew = np.where(sh["edge"] == "width", sh["width"], np.inf)
    d = np.minimum(g, channel_z(o, inv, sh["base"], sh["bl"], sh["br"], ew))
    for side, sgn in (("bank_l", 1), ("bank_r", -1)):
        toe, gt, _ = xs["toes"][side]
        b = sh[side]
        on = b["on"]
        zb = _bank(sgn * o - np.interp(c, xs["ch"], toe), np.interp(c, xs["ch"], gt),
                   np.where(on, b["h"], 0), b["top"], b["batter"])
        d = np.maximum(d, np.where(sgn * o > 0, zb, -np.inf))
    out[near] = d
    return out


def outline(rec: dict, xs: dict) -> dict:
    """Map rings: the cut (between top edges) and each bank on, from inner toe to outer toe."""
    prof = {**PROFILE, **rec.get("profile", {})}
    _, e, n, left = stations(rec["path"], float(prof["step"]))

    def side(off):
        return np.column_stack([e + off * left[0], n + off * left[1]])

    out = {"cut": np.vstack([side(xs["lt"]), side(-xs["rt"])[::-1]]).round(2).tolist(), "banks": []}
    sh = xs["shape"]
    for key, sgn in (("bank_l", 1), ("bank_r", -1)):
        toe, _, on = xs["toes"][key]
        if not on.any():
            continue
        b = sh[key]
        far = toe + 2 * b["h"] * b["batter"] + b["top"]
        out["banks"].append(np.vstack([side(sgn * toe), side(sgn * far)[::-1]]).round(2).tolist())
    return out


def write_csv(xs: dict, path: Path) -> Path:
    """Chainage table: one row per station."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ch, inv = xs["ch"], xs["invert"]
    gr = np.r_[-np.diff(inv) / np.maximum(np.diff(ch), 1e-9) * 100, np.nan]
    cum = np.r_[0, np.cumsum((xs["cut_a"][1:] + xs["cut_a"][:-1]) / 2 * np.diff(ch))]
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["chainage_m", "E", "N", "ground", "invert", "depth_m", "grade_pct", "top_width_m",
                    "cut_m2", "fill_m2", "cut_m3_to_here"])
        for i in range(len(ch)):
            w.writerow([f"{ch[i]:.2f}", f"{xs['e'][i]:.3f}", f"{xs['n'][i]:.3f}", f"{xs['ground'][i]:.3f}",
                        f"{inv[i]:.3f}", f"{xs['ground'][i] - inv[i]:.3f}",
                        "" if np.isnan(gr[i]) else f"{gr[i]:.4f}", f"{xs['lt'][i] + xs['rt'][i]:.2f}",
                        f"{xs['cut_a'][i]:.3f}", f"{xs['fill_a'][i]:.3f}", f"{cum[i]:.1f}"])
    tmp.replace(path)
    return path


def as_exits(rec: dict, coords, ks: float = 20.0) -> list[dict]:
    """A drain used as a section's exit line: an exit every half knot step where the drain is in (or
    within half a knot of) the section. The section then falls into the drain (step 6 sinks). Step 12a:
    each point also carries the drain's saved floor there and its min depth, so the field next to the
    drain sits at least that far above the floor (see drain.line)."""
    from .surface import inside
    p = np.asarray(rec["path"], float)
    cv = chainage(p)
    ch = np.arange(0, cv[-1] + 1e-9, ks / 2)
    e, n = np.interp(ch, cv, p[:, 0]), np.interp(ch, cv, p[:, 1])
    poly = np.asarray(coords, float)
    ins = inside(poly, e, n)
    # distance to the outline
    d = np.full(len(e), np.inf)
    for (x1, y1), (x2, y2) in zip(poly, np.roll(poly, -1, axis=0)):
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = np.clip(((e - x1) * dx + (n - y1) * dy) / L2, 0, 1) if L2 else 0
        d = np.minimum(d, np.hypot(e - x1 - t * dx, n - y1 - t * dy))
    keep = ins | (d <= ks / 2)
    if not keep.any():
        raise ValueError(f"Drain {rec['name']} doesn't touch this section")
    out = [{"e": round(float(a), 2), "n": round(float(b), 2), "drain": rec.get("id"), "sink": True} for a, b in zip(e[keep], n[keep])]
    inv = rec.get("invert") or {}
    if inv.get("ch") and not inv.get("stale"):
        fl = np.interp(ch[keep], inv["ch"], inv["z"])
        dep = _num({**PROFILE, **rec.get("profile", {})}["min_depth"], 0.0)
        for x, f in zip(out, fl):
            x["floor"], x["depth"] = round(float(f), 3), dep
    return out


def grid_sampler(g, d):
    """Bilinear heights from a section grid (turned to its bearing). Cells outside the outline take the
    nearest inside cell, so points just inside the edge still get a height."""
    from scipy import ndimage
    m = g.mask & np.isfinite(d)
    _, (ii, jj) = ndimage.distance_transform_edt(~m, return_indices=True)
    full = d[ii, jj]
    t = np.radians(g.bearing)
    E0, N0 = g.e[0, 0], g.n[0, 0]

    def f(e, n):
        de, dn = np.asarray(e, float) - E0, np.asarray(n, float) - N0
        j = (de * np.sin(t) + dn * np.cos(t)) / g.spacing
        i = (de * np.cos(t) - dn * np.sin(t)) / g.spacing
        return ndimage.map_coordinates(full, [i.ravel(), j.ravel()], order=1, mode="nearest").reshape(np.shape(e))
    return f


def carve(g, drs) -> None:
    """Cut each drain's floor into a water grid, in place (step 9d). A drain is often narrower than a
    grid cell, so sampling the ground can step right over it; this lowers every cell the drain line
    crosses (sampled every half cell) to the drain's invert there, so water on the grid finds it.
    drs: [(rec, xs)] as the app keeps them."""
    if not drs or not g.mask.any():
        return
    from scipy.spatial import cKDTree
    ii, jj = np.nonzero(g.mask)
    tree = cKDTree(np.column_stack([g.e[ii, jj], g.n[ii, jj]]))
    for _, xs in drs:
        ch = np.asarray(xs["ch"], float)
        c = np.append(np.arange(0.0, ch[-1], g.spacing / 2), ch[-1])
        e, n, inv = (np.interp(c, ch, np.asarray(xs[k], float)) for k in ("e", "n", "invert"))
        d, k = tree.query(np.column_stack([e, n]))
        ok = d <= g.spacing * 0.75
        np.minimum.at(g.z, (ii[k[ok]], jj[k[ok]]), inv[ok])
