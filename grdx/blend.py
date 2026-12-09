"""Edge blend (plan 2, step 10): outside a section's outline the design eases back to natural.

At each point on the outline the design sits a step Δ off natural. Outside, the ground keeps that
step and lets it go in a straight line to nothing over the band:
    design = natural + Δ · (1 − d / W)      d = metres from the outline
W is the blend distance, made wider where Δ is big, so the blend never leans more than `max_pct`
away from natural (W ≥ |Δ| / max grade), up to 5 × the distance.
Inside any designed section the blend stops: that section's own design (or the hinge) wins.
Where two sections' bands overlap, their offsets are averaged by weight (no seam).

Settings live in the design record as rec["blend"] = {"dist": m, "max_pct": %}. Off when missing
(designs made before step 10) or dist 0.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.spatial import cKDTree

from .surface import inside

DEFAULT = {"dist": 20.0, "max_pct": 1.0}
WIDEN = 5.0            # a band never grows past 5 × the blend distance


def settings(rec: dict | None) -> dict | None:
    """The record's blend, cleaned, or None when it's off."""
    b = (rec or {}).get("blend")
    if not b:
        return None
    dist = float(b.get("dist") or 0)
    if dist <= 0:
        return None
    mp = b.get("max_pct")
    return {"dist": dist, "max_pct": float(mp) if mp not in (None, "") and float(mp) > 0 else None}


def clean(b) -> dict:
    """What gets saved: {"dist", "max_pct"} with sane numbers (dist 0 = off)."""
    b = b or {}
    dist = max(0.0, min(500.0, float(b.get("dist") or 0)))
    mp = b.get("max_pct")
    mp = None if mp in (None, "") or float(mp) <= 0 else round(float(mp), 3)
    return {"dist": round(dist, 2), "max_pct": mp}


def ring_points(coords, step: float = 0.5):
    """Points every `step` m along the closed outline."""
    r = np.asarray(coords, float)
    if (r[0] != r[-1]).any():
        r = np.vstack([r, r[:1]])
    e, n = [], []
    for (x1, y1), (x2, y2) in zip(r[:-1], r[1:]):
        k = max(1, int(math.ceil(math.hypot(x2 - x1, y2 - y1) / step)))
        t = np.arange(k) / k
        e.append(x1 + t * (x2 - x1))
        n.append(y1 + t * (y2 - y1))
    return np.concatenate(e), np.concatenate(n)


class Field:
    """One section's blend: outline samples, the step Δ there (design − natural) and the band width."""

    def __init__(self, coords, design, natural, b: dict, step: float = 0.5):
        from scipy.ndimage import maximum_filter1d
        self.coords, self.b = coords, b
        e, n = ring_points(coords, step)
        c = np.asarray(coords, float).mean(axis=0)
        self.delta = design(e, n) - natural(e, n)
        W = np.full(e.shape, b["dist"])
        if b.get("max_pct"):          # widen where the step is big; spread along the edge so W doesn't jump
            big = np.abs(self.delta) / (b["max_pct"] / 100)
            W = np.maximum(W, maximum_filter1d(big, max(1, int(b["dist"] / step)), mode="wrap"))
        self.W = np.minimum(W, WIDEN * b["dist"])
        self.wmax = float(self.W.max())
        self.e0, self.n0 = float(c[0]), float(c[1])
        self.kd = cKDTree(np.column_stack([e - self.e0, n - self.n0]))
        self.max_step = float(np.abs(self.delta).max()) if len(e) else 0.0
        # steepest lean back to natural, straight out from the edge (what max_pct limits)
        self.lean_max = float((np.abs(self.delta) / self.W).max() * 100) if len(e) else 0.0

    def weight(self, e, n):
        """(w, w·Δ) at points outside the section: w = 1 at the outline, 0 at the band's outer edge."""
        e, n = np.asarray(e, float).ravel(), np.asarray(n, float).ravel()
        d, i = self.kd.query(np.column_stack([e - self.e0, n - self.n0]), distance_upper_bound=self.wmax)
        ok = np.isfinite(d)
        w = np.zeros(e.shape)
        off = np.zeros(e.shape)
        w[ok] = np.clip(1 - d[ok] / self.W[i[ok]], 0, 1)
        off[ok] = w[ok] * self.delta[i[ok]]
        return w, off


def offset(fields: list[Field], e, n, own: Field | None = None):
    """Blend offset (m, design − natural) at points that sit outside every designed section.
    own: also return this field's share (for its volumes), else just the total."""
    e, n = np.asarray(e, float).ravel(), np.asarray(n, float).ravel()
    num, den = np.zeros(e.shape), np.zeros(e.shape)
    mine = None
    for f in fields:
        w, off = f.weight(e, n)
        num += w * off
        den += w
        if f is own:
            mine = (w, off)
    tot = np.divide(num, den, out=np.zeros(e.shape), where=den > 0)
    if own is None:
        return tot
    w, off = mine
    return tot, np.divide(w * off, den, out=np.zeros(e.shape), where=den > 0)


def band(g, f: Field, fields: list[Field], designed: list, on_survey) -> dict:
    """The band of one section on its own grid lattice (same bearing, spacing and origin as g),
    out past the outline by the widest band. Leaves out cells inside any designed section and
    cells off the survey. Returns cell centres, its share of the offset, and the stats."""
    sp, t = g.spacing, np.radians(g.bearing)
    du = np.array([math.sin(t), math.cos(t)])
    dv = np.array([math.cos(t), -math.sin(t)])
    p = int(math.ceil(f.wmax / sp)) + 1
    J, I = np.meshgrid(np.arange(-p, g.nu + p), np.arange(-p, g.nv + p))
    E = g.e[0, 0] + J * sp * du[0] + I * sp * dv[0]
    N = g.n[0, 0] + J * sp * du[1] + I * sp * dv[1]
    # cells within reach of the outline, outside every designed section, on the survey
    d, _ = f.kd.query(np.column_stack([E.ravel() - f.e0, N.ravel() - f.n0]), distance_upper_bound=f.wmax)
    cand = np.isfinite(d).reshape(E.shape)
    ce, cn = E[cand], N[cand]
    keep = ~inside(f.coords, ce, cn)
    for poly in designed:
        if keep.any():
            keep[keep] &= ~inside(poly, ce[keep], cn[keep])
    keep[keep] &= on_survey(ce[keep], cn[keep])
    m = np.zeros(E.shape, bool)
    m.ravel()[np.flatnonzero(cand.ravel())[keep]] = True
    tot, share = offset(fields, E[m], N[m], own=f)
    live = np.abs(tot) > 1e-6
    # grade of the blend (design − natural) between neighbouring band cells, as %
    full = np.full(E.shape, np.nan)
    full[m] = tot
    gu = np.diff(full, axis=1)[:-1, :] / sp
    gv = np.diff(full, axis=0)[:, :-1] / sp
    gr = np.hypot(gu, gv) * 100
    gr = gr[np.isfinite(gr)]
    a = sp * sp
    dz = -share                                       # + = cut, like the section
    cut, fill = float(np.maximum(dz, 0).sum() * a), float(np.maximum(-dz, 0).sum() * a)
    st = {"dist": f.b["dist"], "max_pct": f.b.get("max_pct"), "width_max": round(f.wmax, 1),
          "ha": round(float(live.sum()) * a / 1e4, 2), "cut_m3": round(cut), "fill_m3": round(fill),
          "net_m3": round(cut - fill), "edge_step_max": round(f.max_step, 3),
          "lean_max": round(f.lean_max, 3),
          "grade_max": round(float(gr.max()), 3) if gr.size else 0.0,
          "grade_p99": round(float(np.percentile(gr, 99)), 3) if gr.size else 0.0}
    return {"e": E[m][live], "n": N[m][live], "dz": dz[live], "tot": tot[live], "stats": st}


def edge_share(g, coords, natural, b: dict, others: list[Field], designed: list, on_survey, like: Field | None = None):
    """Plan 3, step 16: how many band cells each section cell carries, so the balance can count the blend.
    The band's dirt is w × Δ, Δ = the step at the nearest point on the outline, which is about the
    nearest section cell's cut (+) or fill (−). So a cell's share = Σ w (own part, after overlaps) of the
    band cells that lean on it, in cells. like: take the band widths from this field (the real Δ widens
    the band where the step is big); without it the band is `dist` wide all round.
    Returns one number per section cell (g.mask order)."""
    f = Field(coords, lambda e, n: natural(e, n) + 1.0, natural, {"dist": b["dist"], "max_pct": None})
    if like is not None:
        f.W, f.wmax = like.W, like.wmax
    bd = band(g, f, list(others) + [f], designed, on_survey)
    m = g.mask
    out = np.zeros(int(m.sum()))
    if not len(bd["e"]):
        return out
    _, ring = f.kd.query(np.column_stack([bd["e"] - f.e0, bd["n"] - f.n0]))
    re, rn = ring_points(coords, 0.5)
    _, cell = cKDTree(np.column_stack([g.e[m], g.n[m]])).query(np.column_stack([re, rn]))
    np.add.at(out, cell[ring], -bd["dz"])           # dz = −share, share = own w (Δ = 1)
    return out
