"""Plan 5 F3: will the design still drain when it is built a little off?

A machine builds to about ± 2 cm (RTK plus blade). Two checks on a section's design grid:
- risky flats: ground where the design falls less than the tolerance over 20 m, so a build error that
  size can stop the water there;
- ponds that could form: water run on the design plus a fixed pattern of ± tolerance bumps (one bump
  every 20 m, smooth between, seeded so the check gives the same answer every time).
A warning only: it does not change the solve.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage

from .water import Water

REACH = 20.0          # m: the fall is judged over this distance
BUMP = 20.0           # m: one bump this far apart


def _fill_out(z: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """z with the cells outside the mask given their nearest inside value (so edges have a slope)."""
    if mask.all():
        return z
    idx = ndimage.distance_transform_edt(~mask, return_distances=False, return_indices=True)
    return z[tuple(idx)]


def bumps(shape, spacing: float, tol: float, seed: int = 0) -> np.ndarray:
    """± tol on a lattice BUMP m apart, bilinear between: a smooth, repeatable build error."""
    k = max(1, int(round(BUMP / spacing)))
    rng = np.random.default_rng(seed)
    coarse = rng.uniform(-tol, tol, (shape[0] // k + 2, shape[1] // k + 2))
    i, j = np.mgrid[0:shape[0], 0:shape[1]] / k
    return ndimage.map_coordinates(coarse, [i, j], order=1, mode="nearest")


def check(z_design: np.ndarray, mask: np.ndarray, spacing: float, tol: float, seed: int = 0) -> dict:
    """tol in m. Returns the risky-flat and could-pond cells (bool grids) and their areas."""
    d = _fill_out(np.where(mask, z_design, np.nan), mask)
    gi, gj = np.gradient(d, spacing)
    slope = np.hypot(gi, gj)                              # m per m, steepest fall at each cell
    risky = mask & (slope * REACH < tol)
    w = Water(d + bumps(d.shape, spacing, tol, seed), mask, spacing, min_depth=max(0.005, tol / 2))
    lab, ponds = w.ponds(min_volume=1.0)
    pond = lab > 0
    a = spacing * spacing
    return {"risky": risky, "pond": pond, "risky_ha": float(risky.sum() * a / 1e4),
            "pond_ha": float(pond.sum() * a / 1e4), "ponds": len(ponds),
            "pond_m3": float(sum(p["volume_m3"] for p in ponds)),
            "ha": float(mask.sum() * a / 1e4)}
