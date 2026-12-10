"""Section workflow (step 7): locks, hinges, no-go / cut-only / borrow / fixed features, job totals.

A locked section keeps its design. A section solved next to it "hinges" on it: its cells along the shared
edge must sit within `hinge_tol` (default 2 cm) of the locked design there, so the two join with no step.
Features are drawn once for the whole job and apply to any section they touch:
  no-go     no cut (shallow topsoil, pipes): design ≥ natural
  cut-only  no fill: design ≤ natural
  borrow    dig up to `depth` (default 1 m, past the section's max cut), no fill. The m³ dug there is
            reported as borrow: it is dirt the rest of the section gets from inside its own outline
  fixed     a point, line or area held at natural, or at a typed height, within `fixed_tol` (2 cm)
Hinges and fixed features are rows on the cells' knot blend, tagged so "why not" can stretch them.
No-go, cut-only and borrow are per-cell cut/fill limits. Only Variable and Drain designs use them;
planes can't bend to fit, so a plane design just notes they were left out.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np

from .design import area_mask
from .surface import inside

TYPES = {"nogo": "No-go", "cutonly": "Cut only", "borrow": "Borrow", "fixed": "Fixed"}
HINGE_TOL = 0.02
FIXED_TOL = 0.02
BORROW_DEPTH = 1.0


def fingerprint(rec: dict | None) -> str | None:
    """Short id of a saved design, so a hinge can tell when its locked neighbour has changed."""
    if not rec:
        return None
    keep = {k: v for k, v in rec.items() if k not in ("stats", "solve_s", "build_s", "work", "stale", "blend")}
    return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:10]


def feature_mask(f: dict, e, n, spacing: float) -> np.ndarray:
    """Cells a feature covers. Areas: cell centres inside. Lines and points: cells within its half width
    (at least 0.75 of a cell, so a point always catches the cell it sits in)."""
    c = f["coords"]
    if f.get("shape", "area") == "area" and len(c) >= 3:
        return inside(c, e, n)
    r = max(0.75 * spacing, float(f.get("width") or 0) / 2)
    return area_mask({"line": c, "r": r}, e, n)


def cell_limits(g, work: dict | None, s: dict):
    """Per active cell: (rows, max cut, max fill, info).
    rows = [(cell index, lo, hi, tag)] on design height; max cut / max fill are arrays (inf = none) or the
    plain settings when no feature touches the section."""
    from .lpgrid import _num
    m = g.mask
    e, n, z = g.e[m], g.n[m], g.z[m]
    nc = len(z)
    mc0, mf0 = _num(s.get("max_cut")), _num(s.get("max_fill"))
    rows, info = [], {"hinge": [], "features": [], "borrow_cells": None, "inflow": None}
    if not work:
        return rows, mc0, mf0, info
    if work.get("inflow") is not None and s.get("method") == "drain":     # step 11: water from outside
        from .inflow import rows as inflow_rows
        fall = _num(s.get("drain_min"))
        r = inflow_rows(g, work["inflow"], 0.02 if fall is None else fall)
        if r is not None:
            idx, top, a = r
            rows.append((idx, np.full(len(idx), -np.inf), top, "inflow"))
            info["inflow"] = {"idx": idx, "m2": a, "ha": work["inflow"]["ha"]}
    tol = _num(s.get("hinge_tol"))
    tol = HINGE_TOL if tol is None else tol
    for h in work.get("hinge", []):
        near = inside(h["coords"], e, n) | area_mask({"line": h["coords"] + h["coords"][:1], "r": 0.75 * g.spacing}, e, n)
        if not near.any():
            continue
        idx = np.flatnonzero(near)
        t = h["sampler"](e[idx], n[idx])
        rows.append((idx, t - tol, t + tol, "hinge"))
        info["hinge"].append({"id": h["id"], "name": h["name"], "fp": h["fp"], "cells": len(idx), "idx": idx, "target": t})
    mc = np.full(nc, np.inf if mc0 is None else mc0)
    mf = np.full(nc, np.inf if mf0 is None else mf0)
    borrow = np.zeros(nc, dtype=bool)
    ftol = _num(s.get("fixed_tol"))
    ftol = FIXED_TOL if ftol is None else ftol
    touched = False
    for f in work.get("features", []):
        k = feature_mask(f, e, n, g.spacing)
        if not k.any():
            continue
        touched = True
        info["features"].append({"id": f["id"], "name": f["name"], "type": f["type"], "cells": int(k.sum())})
        if f["type"] == "nogo":
            mc[k] = 0.0
        elif f["type"] == "cutonly":
            mf[k] = 0.0
        elif f["type"] == "borrow":
            d = _num(f.get("depth"))
            mc[k], mf[k] = BORROW_DEPTH if d is None else d, 0.0
            borrow |= k
        elif f["type"] == "fixed":
            idx = np.flatnonzero(k)
            hz = _num(f.get("z"))
            t = z[idx] if hz is None else np.full(len(idx), hz)
            rows.append((idx, t - ftol, t + ftol, "fixed"))
    # a no-go inside a borrow: no-go wins (it was set to 0 after or before: take the tighter one)
    for f in work.get("features", []):
        if f["type"] in ("nogo", "cutonly"):
            k = feature_mask(f, e, n, g.spacing)
            (mc if f["type"] == "nogo" else mf)[k] = 0.0
    info["borrow_cells"] = borrow if borrow.any() else None
    if not touched:
        return rows, mc0, mf0, info
    return rows, mc, mf, info


def report(g, d, info: dict) -> dict:
    """What the hinges and features did, for the design record."""
    m = g.mask
    dz = (g.z - d)[m]
    a = g.spacing ** 2
    out = {"hinge": [], "features": info["features"]}
    for h in info["hinge"]:
        gap = np.abs(d[m][h["idx"]] - h["target"])
        out["hinge"].append({"id": h["id"], "name": h["name"], "fp": h["fp"], "cells": h["cells"],
                             "gap_max": round(float(gap.max()), 3)})
    b = info.get("borrow_cells")
    if b is not None:
        out["borrow_m3"] = round(float(np.maximum(dz[b], 0).sum() * a))
    return out


def totals(sections: list[dict], drains: list[dict] | None = None, blends: dict | None = None) -> dict:
    """Whole-paddock totals over every section with a design. Bank m³; the job is in balance when
    total cut = ratio × total fill (each section's own ratio, weighted by its fill).
    blends: {section id: blend stats}; each blend's dirt counts at its section's ratio, as in the report."""
    rows, ha, cut, fill, need, borrow, imp = [], 0.0, 0, 0, 0.0, 0, 0.0
    missing = []
    for s in sections:
        rec = s.get("design")
        if not rec:
            missing.append(s["name"])
            continue
        st = rec["stats"]
        r = float(rec.get("ratio") or 1.4)
        ha += st["ha"]
        cut += st["cut_m3"]
        fill += st["fill_m3"]
        need += r * st["fill_m3"]
        b = (blends or {}).get(s["id"])
        if b:
            cut += b["cut_m3"]
            fill += b["fill_m3"]
            need += r * b["fill_m3"]
        lo = s.get("overlap_lost")
        if lo and not rec.get("stale"):      # ground a later section covers: count it once
            ha -= lo["m2"] / 1e4
            cut -= lo["cut_m3"]
            fill -= lo["fill_m3"]
            need -= r * lo["fill_m3"]
        borrow += (rec.get("work") or {}).get("borrow_m3", 0)
        imp += float(rec.get("import_m3") or 0)
        rows.append({"id": s["id"], "name": s["name"], "ha": st["ha"], "cut_m3": st["cut_m3"], "fill_m3": st["fill_m3"],
                     "locked": bool(s.get("locked")), "stale": bool(rec.get("stale")),
                     "hinge_stale": bool(s.get("hinge_stale"))})
    short = need - cut                      # > 0: the fill needs more bank m³ than the cut gives
    if abs(short) < max(10.0, 0.005 * cut):  # rounding: call it in balance
        short = 0.0
    return {"sections": rows, "ha": round(ha, 2), "cut_m3": cut, "fill_m3": fill, "net_m3": cut - fill,
            "ratio": round(cut / fill, 3) if fill else None, "m3_ha": round(cut / ha) if ha else 0,
            "bring_in_m3": round(max(short, 0)), "take_away_m3": round(max(-short, 0)),
            "borrow_m3": borrow, "import_m3": round(imp), "no_design": missing,
            "locked": sum(r["locked"] for r in rows)}
