"""Natural surface (TIN) and the section grid.

TIN: scipy Delaunay on the survey points, linear inside each triangle. Outside the survey hull the
grid takes the nearest survey point's height, and those cells are flagged (`edge`).
Grid: regular cells (default 5 m) turned to follow the section's main-slope bearing, like
EziGrade's #Grid1 (origin, bearing, spacing). u runs down the main slope, v runs across it.
Bearing is degrees clockwise from grid north, pointing DOWNHILL.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import Delaunay, cKDTree

from .readers import Points


class Surface:
    def __init__(self, pts: Points):
        self.e0, self.n0 = float(pts.e.min()), float(pts.n.min())   # local origin keeps floats exact
        xy = np.column_stack([pts.e - self.e0, pts.n - self.n0])
        self.tri = Delaunay(xy)
        self.xy, self.z = xy, np.asarray(pts.z, dtype=float)
        self._f = LinearNDInterpolator(self.tri, self.z)
        self._kd = cKDTree(xy)

    def nearest(self, e, n) -> np.ndarray:
        _, i = self._kd.query(np.column_stack([np.ravel(e) - self.e0, np.ravel(n) - self.n0]))
        return self.z[i].reshape(np.shape(e))

    def height(self, e, n) -> np.ndarray:
        return self._f(np.asarray(e) - self.e0, np.asarray(n) - self.n0)


def on_survey(surf: Surface, e, n, reach: float = 30.0) -> np.ndarray:
    """True where the ground was surveyed: inside the triangles and within `reach` m of a point
    (the outer triangles bridge empty notches; those don't count)."""
    e, n = np.asarray(e, float), np.asarray(n, float)
    ok = np.isfinite(surf.height(e, n))
    d, _ = surf._kd.query(np.column_stack([e.ravel() - surf.e0, n.ravel() - surf.n0]))
    return ok & (d.reshape(e.shape) <= reach)


def inside(poly, e, n) -> np.ndarray:
    """Even-odd point-in-polygon, vectorised over the points."""
    p = np.asarray(poly, dtype=float)
    e, n = np.asarray(e, dtype=float), np.asarray(n, dtype=float)
    res = np.zeros(e.shape, dtype=bool)
    for (x1, y1), (x2, y2) in zip(p, np.roll(p, -1, axis=0)):
        if y1 == y2:
            continue
        cross = ((y1 > n) != (y2 > n)) & (e < x1 + (n - y1) * (x2 - x1) / (y2 - y1))
        res ^= cross
    return res


def plane_fit(surf: Surface, poly) -> dict:
    """Least-squares plane through the survey points inside the polygon: downhill bearing and fall."""
    p = np.asarray(poly, dtype=float)
    e, n = surf.xy[:, 0] + surf.e0, surf.xy[:, 1] + surf.n0
    m = inside(p, e, n)
    if m.sum() < 3:                         # too few survey points: sample the TIN on a 10 m grid instead
        ge, gn = np.meshgrid(np.arange(p[:, 0].min(), p[:, 0].max(), 10), np.arange(p[:, 1].min(), p[:, 1].max(), 10))
        ge, gn = ge.ravel(), gn.ravel()
        k = inside(p, ge, gn)
        ex, nx, zx = ge[k], gn[k], surf.height(ge[k], gn[k])
        ok = ~np.isnan(zx)
        ex, nx, zx = ex[ok], nx[ok], zx[ok]
    else:
        ex, nx, zx = e[m], n[m], surf.z[m]
    if len(zx) < 3:
        return {"bearing": 0.0, "fall_pct": 0.0, "points": int(len(zx))}
    ce, cn = ex.mean(), nx.mean()
    A = np.column_stack([ex - ce, nx - cn, np.ones_like(ex)])
    (a, b, _), *_ = np.linalg.lstsq(A, zx, rcond=None)
    bearing = float(np.degrees(np.arctan2(-a, -b)) % 360)   # downhill: against the gradient
    return {"bearing": round(bearing, 2), "fall_pct": round(float(np.hypot(a, b)) * 100, 4),
            "points": int(len(zx))}


@dataclass
class Grid:
    origin: tuple[float, float]    # E, N of cell (0, 0) centre
    bearing: float                 # degrees, u axis (downhill)
    spacing: float
    nu: int
    nv: int
    e: np.ndarray                  # (nv, nu) cell-centre eastings
    n: np.ndarray
    z: np.ndarray                  # natural height, NaN outside the section
    mask: np.ndarray               # cell centre inside the section
    edge: np.ndarray               # inside the section but outside the survey: height from nearest point

    @property
    def cells(self) -> int:
        return int(self.mask.sum())

    @property
    def area_m2(self) -> float:
        return self.cells * self.spacing ** 2


def make_grid(surf: Surface, poly, spacing: float = 5.0, bearing: float | None = None) -> Grid:
    p = np.asarray(poly, dtype=float)
    if bearing is None:
        bearing = plane_fit(surf, p)["bearing"]
    t = np.radians(bearing)
    du = np.array([np.sin(t), np.cos(t)])          # downhill, (E, N)
    dv = np.array([np.cos(t), -np.sin(t)])         # 90° clockwise from u
    c = p.mean(axis=0)
    u, v = (p - c) @ du, (p - c) @ dv
    u0 = np.floor(u.min() / spacing) * spacing + spacing / 2
    v0 = np.floor(v.min() / spacing) * spacing + spacing / 2
    nu = int(np.ceil((u.max() - u0) / spacing)) + 1
    nv = int(np.ceil((v.max() - v0) / spacing)) + 1
    U, V = np.meshgrid(u0 + spacing * np.arange(nu), v0 + spacing * np.arange(nv))
    E, N = c[0] + U * du[0] + V * dv[0], c[1] + U * du[1] + V * dv[1]
    mask = inside(p, E, N)
    z = np.full(E.shape, np.nan)
    z[mask] = surf.height(E[mask], N[mask])
    edge = mask & np.isnan(z)
    if edge.any():
        z[edge] = surf.nearest(E[edge], N[edge])
    origin = (float(E[0, 0]), float(N[0, 0]))
    return Grid(origin, float(bearing), float(spacing), nu, nv, E, N, z, mask, edge)


def survey_grid(surf: Surface, spacing: float = 5.0, reach: float = 30.0) -> Grid:
    """A north-up grid over the whole survey. Cells more than `reach` m from any survey point are
    left out, so the convex hull's empty corners don't count as land."""
    from scipy.spatial import ConvexHull
    hull = surf.xy[ConvexHull(surf.xy).vertices] + [surf.e0, surf.n0]
    g = make_grid(surf, hull, spacing=spacing, bearing=0.0)
    d, _ = surf._kd.query(np.column_stack([g.e[g.mask] - surf.e0, g.n[g.mask] - surf.n0]))
    far = np.zeros(g.mask.shape, bool)
    far[g.mask] = d > reach
    g.mask &= ~far
    g.z[far] = np.nan
    g.edge &= g.mask
    return g


def relief(surf: Surface, spacing: float | None = None, reach: float = 30.0, max_cells: int = 1_500_000,
           azimuth: float = 315.0, altitude: float = 45.0) -> dict:
    """A north-up raster over the whole survey for the map's Surface view: height from the
    triangles, plus a hill-shade. Row 0 is south, column 0 is west; x, y are relative to the
    survey's south-west corner (the same frame the dots use). Cells more than `reach` m from a
    survey point are NaN. Shade is 1.0 on flat ground, < 1 facing away from the light (north-west),
    > 1 facing it. The height is stretched so the steeper 10% of the paddock reads clearly."""
    w, h = surf.xy.max(axis=0)
    if spacing is None:
        spacing = max(1.0, float(np.ceil(np.sqrt(w * h / max_cells))))
    x = np.arange(0.0, w + spacing, spacing)
    y = np.arange(0.0, h + spacing, spacing)
    X, Y = np.meshgrid(x, y)
    d, idx = surf._kd.query(np.column_stack([X.ravel(), Y.ravel()]), distance_upper_bound=reach)
    near = np.isfinite(d).reshape(X.shape)
    z = np.full(X.shape, np.nan)
    z[near] = surf._f(X[near], Y[near])
    gap = near & np.isnan(z)                       # within reach of a point but outside the triangles
    z[gap] = surf.z[idx.reshape(X.shape)[gap]]
    gy, gx = np.gradient(z, spacing)               # rise per metre, north and east
    slope = np.hypot(gx, gy)
    s90 = np.nanpercentile(slope, 90) if np.isfinite(slope).any() else 0.0
    k = np.tan(np.radians(30)) / s90 if s90 > 0 else 1.0
    a, b = np.radians(azimuth), np.radians(altitude)
    lx, ly, lz = np.sin(a) * np.cos(b), np.cos(a) * np.cos(b), np.sin(b)
    shade = (-k * gx * lx - k * gy * ly + lz) / np.sqrt(1 + (k * gx) ** 2 + (k * gy) ** 2) / lz
    shade = np.where(np.isfinite(shade), np.clip(shade, 0, 2.5), 1.0)
    return {"spacing": float(spacing), "nu": len(x), "nv": len(y), "z": z, "shade": shade,
            "exaggeration": round(float(k), 1)}
