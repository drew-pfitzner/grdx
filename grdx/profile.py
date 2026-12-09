"""Profile tool (draw a line, see natural vs design) and the satellite frame.

The map is drawn in MGA metres. Web map tiles are in Web Mercator. Over one farm the step from
one to the other is near enough an affine map (checked: residual is reported), so the browser can
draw tiles with one canvas transform each and no projection code.
"""
from __future__ import annotations

import numpy as np

from .export import mga_to_ll

R = 6378137.0                         # Web Mercator sphere


def line_stations(path, step: float | None = None, max_n: int = 1500):
    """Points along a drawn line: chainage, e, n, and the chainage of each clicked point."""
    p = np.asarray(path, float)
    seg = np.hypot(*np.diff(p, axis=0).T)
    knots = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(knots[-1])
    if total <= 0:
        raise ValueError("Draw a line with some length")
    step = step or max(0.5, total / max_n)
    ch = np.unique(np.concatenate([np.arange(0.0, total, step), knots]))
    return ch, np.interp(ch, knots, p[:, 0]), np.interp(ch, knots, p[:, 1]), knots


def profile(path, natural, design, step: float | None = None) -> dict:
    """natural / design: f(e, n) → heights. Returns lists for the chart plus a few totals."""
    ch, e, n, knots = line_stations(path, step)
    zn, zd = np.asarray(natural(e, n), float), np.asarray(design(e, n), float)
    d = zd - zn
    ds = np.gradient(ch) if len(ch) > 1 else np.ones(1)
    grade = lambda z: float((z[0] - z[-1]) / ch[-1] * 100)
    r = lambda a, k=3: [round(float(v), k) for v in a]
    return {"ch": r(ch, 2), "e": r(e, 2), "n": r(n, 2), "nat": r(zn), "des": r(zd), "knots": r(knots, 2),
            "length": round(float(ch[-1]), 1),
            "fall_nat_pct": round(grade(zn), 3), "fall_des_pct": round(grade(zd), 3),
            "max_cut": round(float(max(0.0, -d.min())), 3), "max_fill": round(float(max(0.0, d.max())), 3),
            "cut_m2": round(float(np.sum(np.clip(-d, 0, None) * ds)), 1),     # area on the long section
            "fill_m2": round(float(np.sum(np.clip(d, 0, None) * ds)), 1),
            "changed": bool(np.abs(d).max() > 1e-4)}


def merc(lon, lat):
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    return R * np.radians(lon), R * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def sat_frame(e_min, n_min, e_max, n_max, origin, pad: float = 1000.0, zone: int = 55) -> dict:
    """Affine map from Web Mercator (X, Y) to the map's local metres (x = E - origin E, y = N - origin N).

    Fitted on a 9×9 grid over the job plus `pad`. ref is subtracted from X, Y first so the
    numbers stay small. resid_m = worst misfit on the grid (should be well under a metre).
    """
    E, N = np.meshgrid(np.linspace(e_min - pad, e_max + pad, 9), np.linspace(n_min - pad, n_max + pad, 9))
    E, N = E.ravel(), N.ravel()
    lon, lat = mga_to_ll(E, N, zone)
    X, Y = merc(lon, lat)
    ref = [float(X.mean()), float(Y.mean())]
    A = np.column_stack([X - ref[0], Y - ref[1], np.ones_like(X)])
    x, y = E - origin[0], N - origin[1]
    cx, *_ = np.linalg.lstsq(A, x, rcond=None)
    cy, *_ = np.linalg.lstsq(A, y, rcond=None)
    resid = float(np.max(np.hypot(A @ cx - x, A @ cy - y)))
    lon0, lat0 = mga_to_ll((e_min + e_max) / 2, (n_min + n_max) / 2, zone)
    return {"ref": ref, "ax": [float(v) for v in cx], "ay": [float(v) for v in cy], "resid_m": round(resid, 3),
            "lat": float(lat0), "lon": float(lon0)}
