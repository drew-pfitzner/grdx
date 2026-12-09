"""Water on a grid: priority-flood fill, flow direction, accumulation, ponds.

Works on any `Grid` (a section, or the whole survey). Cells outside `mask` are "off the map":
water that reaches the edge of the mask leaves there.

- fill:  priority-flood (Barnes 2014). Seeds are the mask's edge cells; each hollow is raised to
         its spill level. Pop order is a topological order (downstream first).
- flow:  D8 steepest descent on the filled surface. On flats (filled hollows, level ground) a cell
         flows to the cell the flood reached it from, so water always finds the spill. No loops.
- acc:   cells draining through each cell (itself included), in m² when × cell area.
- ponds: connected cells where filled − natural ≥ min_depth, with area, volume, max depth and the
         spill point (where the water leaves when it is full).
"""
from __future__ import annotations

import heapq

import numpy as np
from numba import njit
from scipy import ndimage

DI = np.array([-1, -1, -1, 0, 0, 1, 1, 1], dtype=np.int64)
DJ = np.array([-1, 0, 1, -1, 1, -1, 0, 1], dtype=np.int64)
DIST = np.sqrt(DI.astype(float) ** 2 + DJ.astype(float) ** 2)


@njit(cache=True)
def _flood(z, mask, seeds, di, dj):
    """Return filled heights, pop order (flat index) and parent (flat index, −1 = seed).
    Seeds are where water leaves: the mask's edge, or only the exits (drain-to-exit, step 6)."""
    ni, nj = z.shape
    filled = z.copy()
    parent = np.full(ni * nj, -1, dtype=np.int64)
    order = np.empty(ni * nj, dtype=np.int64)
    done = ~mask.copy()
    heap = [(0.0, np.int64(0), np.int64(0))]       # (height, tie-break counter, flat index)
    heap.pop()
    cnt = 0
    for i in range(ni):
        for j in range(nj):
            if mask[i, j] and seeds[i, j]:
                done[i, j] = True
                heapq.heappush(heap, (z[i, j], np.int64(cnt), np.int64(i * nj + j)))
                cnt += 1
    n = 0
    while len(heap) > 0:
        h, _, c = heapq.heappop(heap)
        order[n] = c
        n += 1
        i, j = c // nj, c % nj
        for k in range(len(di)):
            a, b = i + di[k], j + dj[k]
            if a < 0 or b < 0 or a >= ni or b >= nj or done[a, b]:
                continue
            done[a, b] = True
            if filled[a, b] < h:
                filled[a, b] = h
            parent[a * nj + b] = c
            heapq.heappush(heap, (filled[a, b], np.int64(cnt), np.int64(a * nj + b)))
            cnt += 1
    return filled, order[:n], parent


@njit(cache=True)
def _direction(filled, mask, parent, di, dj, dist):
    """Downstream flat index per cell (−1 = leaves the map here)."""
    ni, nj = filled.shape
    down = np.full(ni * nj, -1, dtype=np.int64)
    for i in range(ni):
        for j in range(nj):
            if not mask[i, j]:
                continue
            best, bk = 0.0, -1
            for k in range(len(di)):
                a, b = i + di[k], j + dj[k]
                if a < 0 or b < 0 or a >= ni or b >= nj or not mask[a, b]:
                    continue
                s = (filled[i, j] - filled[a, b]) / dist[k]
                if s > best:
                    best, bk = s, k
            if bk >= 0:
                down[i * nj + j] = (i + di[bk]) * nj + j + dj[bk]
            else:
                down[i * nj + j] = parent[i * nj + j]   # flat or edge: follow the flood back to the spill
    return down


@njit(cache=True)
def _accumulate(order, down, size):
    acc = np.zeros(size, dtype=np.float64)
    for t in range(len(order) - 1, -1, -1):        # upstream first
        c = order[t]
        acc[c] += 1.0
        d = down[c]
        if d >= 0:
            acc[d] += acc[c]
    return acc


def edge_cells(mask: np.ndarray) -> np.ndarray:
    """Cells of the mask on the grid border or beside a cell outside it (8 ways)."""
    return mask & ~ndimage.binary_erosion(mask, structure=np.ones((3, 3)), border_value=0)


class Water:
    """Water on one grid. Heights in m, areas in m², volumes in m³."""

    def __init__(self, z: np.ndarray, mask: np.ndarray, spacing: float, min_depth: float = 0.02,
                 outlets: np.ndarray | None = None):
        """outlets: cells where water may leave (default: every edge cell of the mask). Cells that can't
        reach an outlet at all (cut off) keep their own height and are listed in `cut_off`."""
        self.shape, self.spacing, self.mask = z.shape, float(spacing), mask
        zz = np.where(mask, z, np.inf).astype(np.float64)
        self.z = z
        seeds = edge_cells(mask) if outlets is None else (outlets & mask)
        self.filled, self.order, parent = _flood(zz, mask, seeds, DI, DJ)
        reached = np.zeros(z.size, dtype=bool)
        reached[self.order] = True
        self.cut_off = mask & ~reached.reshape(z.shape)
        self.filled = np.where(mask, self.filled, np.nan)
        self.down = _direction(np.where(mask, self.filled, np.inf), mask, parent, DI, DJ, DIST)
        if outlets is not None:
            self.down[seeds.ravel()] = -1                   # an exit lets the water out, even if a cell beside it is lower
        self.acc = _accumulate(self.order, self.down, z.size).reshape(z.shape)   # in cells
        self.depth = np.where(mask, self.filled - z, 0.0)
        self.min_depth = float(min_depth)

    @property
    def cell_m2(self) -> float:
        return self.spacing ** 2

    def ponds(self, min_volume: float = 1.0) -> tuple[np.ndarray, list[dict]]:
        """Label grid (0 = dry) and a table, largest volume first. Pond ids follow the table order."""
        wet = self.depth >= self.min_depth
        lab, k = ndimage.label(wet, structure=np.ones((3, 3)))
        if k == 0:
            return np.zeros(self.shape, dtype=np.int32), []
        idx = np.arange(1, k + 1)
        vol = ndimage.sum(self.depth, lab, idx) * self.cell_m2
        cells = ndimage.sum(wet, lab, idx)
        dmax = ndimage.maximum(self.depth, lab, idx)
        level = ndimage.maximum(np.nan_to_num(self.filled), lab, idx)
        deepest = ndimage.maximum_position(self.depth, lab, idx)
        nj = self.shape[1]
        rows, keep = [], np.zeros(k + 1, dtype=np.int32)
        for r in np.argsort(-vol):
            if vol[r] < min_volume:
                break
            c = deepest[r][0] * nj + deepest[r][1]
            while self.down[c] >= 0 and self.depth.flat[c] >= self.min_depth:   # walk out to the spill
                c = self.down[c]
            rows.append({"id": len(rows) + 1, "cells": int(cells[r]), "area_m2": float(cells[r] * self.cell_m2),
                         "volume_m3": float(vol[r]), "max_depth": float(dmax[r]), "level": float(level[r]),
                         "deepest": tuple(int(v) for v in deepest[r]), "spill": divmod(int(c), nj)})
            keep[r + 1] = len(rows)
        return keep[lab], rows

    def lines(self, min_m2: float = 5000.0) -> list[tuple[int, int, float]]:
        """Flow segments (from flat index, to flat index, catchment m²) where catchment ≥ min_m2."""
        a = self.acc.ravel() * self.cell_m2
        src = np.flatnonzero((a >= min_m2) & (self.down >= 0) & self.mask.ravel())
        return [(int(c), int(self.down[c]), float(a[c])) for c in src]
