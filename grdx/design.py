"""Plane designs (step 4): set-slope plane and best-fit plane, balanced to a cut/fill ratio.

A plane is   design(E, N) = h − main·u − cross·v
  u = metres downhill along `bearing` from the reference point, v = metres to the right of that.
  main, cross are grades as fractions (0.1 % = 0.001). Positive main falls along the bearing;
  positive cross falls to the right when you face downhill.
  h is the design height at the reference point, chosen so that  cut = ratio × fill
  (EziGrade's balance row: cut·48 ≥ fill·67.2, i.e. ratio 1.4).

So a saved design is just a few numbers (reference E/N, h, bearing, grades). Heights anywhere can be
recomputed from them exactly, and results/<id>.npz holds the solved grid as a plain snapshot.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

from .surface import Grid, Surface, inside, make_grid, plane_fit

DEFAULTS = {"method": "bestfit", "main_pct": 0.1, "cross_pct": 0.0, "bearing": None, "ratio": 1.4, "spacing": 5.0}
# Variable slope (step 5). Grades in %, smoothing in % change of grade per 100 m, cut/fill/heights in m,
# import in m³ (bank; negative = export). None = no limit.
# Defaults copy EziGrade's .lpx: only a 0.02 % min main fall. Everything else starts off.
LP_DEFAULTS = {"main_min": 0.02, "main_max": None, "cross_min": None, "cross_max": None, "smooth": None,
               "max_cut": None, "max_fill": None, "min_z": None, "max_z": None, "import_m3": 0.0, "knot": 20.0,
               "drain_min": 0.02, "exits": None}
# Drain to exit (step 6): drain_min = min fall (%) along the flow path; exits None = found on natural (4a),
# else a list of {"e", "n", "z" or "below"} you placed (4b). main/cross max still hold, both ways.
STORE: Path | None = None        # history/grids/ of the open project: where variable-slope heights are kept


def _uv(g: Grid, ref, bearing):
    t = np.radians(bearing)
    de, dn = g.e - ref[0], g.n - ref[1]
    return de * np.sin(t) + dn * np.cos(t), de * np.cos(t) - dn * np.sin(t)


def balance(r: np.ndarray, ratio: float, imp: float = 0.0, w=None) -> float:
    """r = natural − plane-without-h at each cell. Returns h with Σcut − ratio·Σfill = −imp (equal cells;
    imp in cell units, + = bring in). imp 0 is the plain cut = ratio × fill. w: each cell counts w times
    (1 + its share of the edge blend, step 16)."""
    if ratio <= 0:
        raise ValueError("Cut/fill ratio must be above 0")
    w = 1.0 if w is None else w
    f = lambda h: (w * np.maximum(r - h, 0)).sum() - ratio * (w * np.maximum(h - r, 0)).sum() + imp
    lo, hi = r.min() - 1.0, r.max() + 1.0
    while f(lo) < 0:                     # a big import or export can push h past the ground
        lo -= 2 * (hi - lo)
    while f(hi) > 0:
        hi += 2 * (hi - lo)
    return brentq(f, lo, hi, xtol=1e-7)   # f falls as h rises: one root


def best_grades(g: Grid, ref, bearing) -> tuple[float, float]:
    """Least-squares main and cross grade (fractions) of the natural grid, in the bearing's frame."""
    m = g.mask
    u, v = _uv(g, ref, bearing)
    A = np.column_stack([np.ones(m.sum()), u[m], v[m]])
    (_, bu, bv), *_ = np.linalg.lstsq(A, g.z[m], rcond=None)
    return float(-bu), float(-bv)


def solve(surf: Surface, coords, settings: dict | None = None) -> tuple[dict, Grid, np.ndarray]:
    """Returns (record, grid, design heights). The record is what goes in the event log."""
    s = {**DEFAULTS, **(settings or {})}
    auto = bool(s.get("auto_bearing")) or s["bearing"] in (None, "")   # no bearing set: follow the natural fall
    bearing = s["bearing"]
    if auto:
        bearing = plane_fit(surf, coords)["bearing"]
    bearing = float(bearing) % 360
    spacing, ratio = float(s["spacing"]), float(s["ratio"])
    g = make_grid(surf, coords, spacing=spacing, bearing=bearing)
    m = g.mask
    if m.sum() < 3:
        raise ValueError("The section is too small for this grid")
    ref = (round(float(g.e[m].mean()), 3), round(float(g.n[m].mean()), 3))
    if s["method"] in ("lp", "drain"):
        from .lpgrid import solve_grid
        return solve_grid(g, ref, s, bearing, auto)
    if s["method"] == "bestfit":
        main, cross = best_grades(g, ref, bearing)
    elif s["method"] == "plane":
        main, cross = float(s["main_pct"]) / 100, float(s["cross_pct"]) / 100
    else:
        raise ValueError(f"Unknown method {s['method']}")
    u, v = _uv(g, ref, bearing)
    tilt = -main * u - cross * v
    bw = s.get("_blend_w")
    h = balance((g.z - tilt)[m], ratio, float(s.get("_blend_m3") or 0) / spacing ** 2,
                None if bw is None else 1.0 + np.asarray(bw, float))
    design = np.where(m, h + tilt, np.nan)
    rec = {"method": s["method"], "bearing": round(bearing, 3), "auto_bearing": auto, "main_pct": round(main * 100, 5),
           "cross_pct": round(cross * 100, 5), "ratio": ratio, "spacing": spacing,
           "ref": list(ref), "h": round(h, 5), "stats": stats(g, design, ratio)}
    return rec, g, design


def heights(rec: dict, e, n) -> np.ndarray:
    """Design height anywhere, from a saved record."""
    t = np.radians(rec["bearing"])
    de, dn = np.asarray(e) - rec["ref"][0], np.asarray(n) - rec["ref"][1]
    u, v = de * np.sin(t) + dn * np.cos(t), de * np.cos(t) - dn * np.sin(t)
    return rec["h"] - rec["main_pct"] / 100 * u - rec["cross_pct"] / 100 * v


def stats(g: Grid, design: np.ndarray, ratio: float) -> dict:
    m = g.mask
    dz = (g.z - design)[m]                     # + = cut, − = fill
    a = g.spacing ** 2
    cut, fill = float(np.maximum(dz, 0).sum() * a), float(np.maximum(-dz, 0).sum() * a)
    ha = m.sum() * a / 1e4
    return {"ha": round(ha, 3), "cells": int(m.sum()), "edge_cells": int(g.edge.sum()),
            "cut_m3": round(cut), "fill_m3": round(fill), "net_m3": round(cut - fill),
            "ratio": round(cut / fill, 3) if fill > 0 else None, "target_ratio": ratio,
            "m3_ha": round(cut / ha) if ha else 0,
            "max_cut": round(float(max(dz.max(), 0)), 3), "max_fill": round(float(max(-dz.min(), 0)), 3),
            "cut_ha": round(float((dz > 0).sum() * a / 1e4), 2)}


# ---------- Reset to natural (step 4b) ----------
# A reset area is {"poly": [[E, N], …]} (drawn) or {"line": [[E, N], …], "r": metres} (brushed).
# Inside it the design equals natural. Areas live in the design record, so a fresh solve clears them.

def area_mask(area: dict, e, n) -> np.ndarray:
    e, n = np.asarray(e, dtype=float), np.asarray(n, dtype=float)
    if "poly" in area:
        return inside(area["poly"], e, n)
    p, r = np.asarray(area["line"], dtype=float), float(area["r"])
    if len(p) == 1:
        p = np.vstack([p, p])
    out = np.zeros(e.shape, dtype=bool)
    for (x1, y1), (x2, y2) in zip(p[:-1], p[1:]):
        dx, dy = x2 - x1, y2 - y1
        L = dx * dx + dy * dy
        t = np.clip(((e - x1) * dx + (n - y1) * dy) / L, 0, 1) if L else 0.0
        out |= np.hypot(e - (x1 + t * dx), n - (y1 + t * dy)) <= r
    return out


def rebuild(surf: Surface, coords, rec: dict) -> tuple[Grid, np.ndarray]:
    """Grid + design heights from a saved record, reset areas included. No solve."""
    g = make_grid(surf, coords, spacing=float(rec["spacing"]), bearing=float(rec["bearing"]))
    d = load_grid(rec, g) if rec["method"] in ("lp", "drain") else heights(rec, g.e, g.n)
    for a in rec.get("resets", []):
        k = area_mask(a, g.e, g.n)
        d = np.where(k, g.z, d)
    return g, np.where(g.mask, d, np.nan)


def with_reset(surf: Surface, coords, rec: dict, area: dict) -> tuple[dict, Grid, np.ndarray]:
    """The record with one more reset area, and its new stats."""
    new = {**rec, "resets": [*rec.get("resets", []), area]}
    new.pop("stale", None)
    g, d = rebuild(surf, coords, new)
    if not (area_mask(area, g.e, g.n) & g.mask).any():
        raise ValueError("That area doesn't touch the section")
    new["stats"] = stats(g, d, float(rec["ratio"]))
    return new, g, d


# ---------- Variable-slope heights (step 5) ----------
# An LP design is not a formula, so its heights are kept as a plain .npy file in history/grids/,
# named by its content (so it's never overwritten). The event's record holds the file name.

def save_grid(rec: dict, design: np.ndarray, store: Path | None = None) -> dict:
    store = Path(store or STORE)
    store.mkdir(parents=True, exist_ok=True)
    a = np.ascontiguousarray(design, dtype=np.float64)
    name = hashlib.sha1(a.tobytes() + str(a.shape).encode()).hexdigest()[:16] + ".npy"
    if not (store / name).exists():
        tmp = store / f"{name}.tmp"
        with open(tmp, "wb") as f:
            np.save(f, a)
        tmp.replace(store / name)
    rec["grid"] = name
    return rec


def load_grid(rec: dict, g: Grid, store: Path | None = None) -> np.ndarray:
    a = np.load(Path(store or STORE) / rec["grid"])
    if a.shape != g.z.shape:
        raise ValueError("The saved heights don't fit this section's grid (outline changed?)")
    return a
