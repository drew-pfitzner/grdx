"""Plan 5 C1: contour lines from a height grid (marching squares), for the KML export.

The map draws its own contours in the page (same method, ui/app.html `ctLevel`) so a new step is instant;
this is the Python twin for files. Grid: Z[row, col], row 0 = south, x = x0 + col·sp, y = y0 + row·sp.
"""
from __future__ import annotations

import numpy as np

# For each of the 16 corner cases, the cell edges the line joins (edge 0 = south, 1 = east, 2 = north, 3 = west).
# Corners: bit 1 = SW, 2 = SE, 4 = NE, 8 = NW (set when above the level).
_CASES = {1: [(3, 0)], 2: [(0, 1)], 3: [(3, 1)], 4: [(1, 2)], 5: [(3, 0), (1, 2)], 6: [(0, 2)], 7: [(3, 2)],
          8: [(2, 3)], 9: [(2, 0)], 10: [(0, 1), (2, 3)], 11: [(2, 1)], 12: [(1, 3)], 13: [(1, 0)], 14: [(0, 3)]}


def segments(Z: np.ndarray, x0: float, y0: float, sp: float, level: float) -> np.ndarray:
    """(k, 4) array of x1, y1, x2, y2 where the surface crosses `level`. NaN cells are skipped."""
    a, b, c, d = Z[:-1, :-1], Z[:-1, 1:], Z[1:, 1:], Z[1:, :-1]          # SW, SE, NE, NW
    ok = np.isfinite(a) & np.isfinite(b) & np.isfinite(c) & np.isfinite(d)
    code = ((a > level) * 1 + (b > level) * 2 + (c > level) * 4 + (d > level) * 8) * ok
    r, q = np.nonzero((code > 0) & (code < 15))
    if not r.size:
        return np.zeros((0, 4))
    za, zb, zc, zd = a[r, q], b[r, q], c[r, q], d[r, q]
    t = lambda p, s: np.clip((level - p) / np.where(s - p == 0, 1e-12, s - p), 0, 1)
    X, Y = x0 + q * sp, y0 + r * sp
    edge = [(X + t(za, zb) * sp, Y), (X + sp, Y + t(zb, zc) * sp), (X + t(zd, zc) * sp, Y + sp), (X, Y + t(za, zd) * sp)]
    out = []
    cc = code[r, q]
    for k, pairs in _CASES.items():
        m = cc == k
        if not m.any():
            continue
        for e1, e2 in pairs:
            out.append(np.column_stack([edge[e1][0][m], edge[e1][1][m], edge[e2][0][m], edge[e2][1][m]]))
    if not out:
        return np.zeros((0, 4))
    seg = np.vstack(out)
    return seg[np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1]) > 1e-9]    # a level right on a corner


def lines(seg: np.ndarray, nd: int = 3) -> list[np.ndarray]:
    """Join segments that share an end into polylines (each an (n, 2) array)."""
    if not len(seg):
        return []
    key = lambda x, y: (round(float(x), nd), round(float(y), nd))
    ends: dict = {}
    for i, (x1, y1, x2, y2) in enumerate(seg):
        ends.setdefault(key(x1, y1), []).append((i, 0))
        ends.setdefault(key(x2, y2), []).append((i, 1))
    used = np.zeros(len(seg), bool)
    out = []

    def walk(i, end):
        pts = []
        while True:
            used[i] = True
            x, y = seg[i, 2 * end], seg[i, 2 * end + 1]
            pts.append((x, y))
            nxt = [(j, e) for j, e in ends.get(key(x, y), []) if not used[j]]
            if not nxt:
                return pts
            i, e = nxt[0]
            end = 1 - e
    for i in range(len(seg)):
        if used[i]:
            continue
        fwd = walk(i, 1)
        used[i] = False
        back = walk(i, 0)
        out.append(np.array(back[::-1] + fwd))
    return out


def levels(zmin: float, zmax: float, step: float) -> np.ndarray:
    lo = np.ceil(zmin / step) * step
    return np.round(np.arange(lo, zmax + step / 2, step), 6)
