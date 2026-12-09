"""Rain on the ground (plan 3, step 18): a storm runs off a height grid, minute by minute.

A 2D shallow-water model, the "local inertial" form (Bates, Horritt & Fewtrell 2010): water depth h
in each cell, flow q (m²/s) across each cell face. Each step:
    q ← (q − g·hf·dt·∂η/∂x) / (1 + g·dt·n²·|q| / hf^(7/3))      η = ground + water, hf = depth at the face
    h ← h + dt·(Σ q in − Σ q out)/dx + rain·dt − soak-in
dt = 0.7·dx / √(g·h_max): the step shrinks when water is deep. Roughness n = 0.04 (stubble, worked
ground). Soak-in is a steady rate (mm/h) wherever there is water. A cell never gives more than it has.

Cells off the mask are "off the area": water that reaches the mask's edge leaves there, as if the
ground carried on at the edge's height (outflow only). Every m³ that leaves is counted at its cell.

Frames: water depth in every cell, as one byte (b = 255·√(h / 2 m)), every `frame_s` seconds.
"""
from __future__ import annotations

import math

import numpy as np
from numba import njit, prange
from scipy import ndimage

G = 9.81
N_MAN = 0.04         # Manning's n: stubble / worked paddock
H_MAX_CODE = 2.0     # m: depth at byte 255
WET = 0.02           # m: "standing" water, for how long and where


@njit(cache=True, inline="always")
def _face(zl, hl, zr, hr, inl, inr, q0, dt, dx, n2):
    """New flow (m²/s, + = towards r) across one face between cells l and r. A face on the area's edge
    (one side off the mask) only lets water out."""
    if inl and inr:
        el, er = zl + hl, zr + hr
        hf = max(el, er) - max(zl, zr)
        s = (er - el) / dx
    elif inl:
        hf = hl
        s = -hf / dx
    else:
        hf = hr
        s = hf / dx
    if hf <= 1e-4:
        return 0.0
    q = (q0 - G * hf * dt * s) / (1.0 + G * dt * n2 * abs(q0) / (hf * hf * hf ** (1.0 / 3.0)))
    lim = hf * math.sqrt(G * hf)            # no faster than critical
    if q > lim:
        q = lim
    elif q < -lim:
        q = -lim
    if (not inr and q < 0) or (not inl and q > 0):
        q = 0.0
    return q


@njit(cache=True, parallel=True)
def _sim(z, mask, dx, rain, t_rain, loss, t_end, frame_s, alpha, n2, wet):
    ny, nx = z.shape
    h = np.zeros((ny, nx))
    qx = np.zeros((ny, nx + 1))          # face j sits between cells j−1 and j
    qy = np.zeros((ny + 1, nx))          # face i sits between rows i−1 and i
    out = np.zeros((ny, nx))             # m³ that left the area from this cell
    wet_s = np.zeros((ny, nx))           # seconds with h ≥ wet
    hmax = np.zeros((ny, nx))
    scale = np.ones((ny, nx))
    rowmax = np.zeros(ny)
    rowrain = np.zeros(ny)
    rowlost = np.zeros(ny)
    nf = int(t_end // frame_s) + 1
    frames = np.zeros((nf, ny, nx), dtype=np.uint8)
    lost = 0.0
    rained = 0.0
    t = 0.0
    f = 1                                # frame 0 = dry
    steps = 0
    a = dx * dx
    end_rain = np.zeros((ny, nx))
    took_rain = False
    hm = 0.0
    while t < t_end - 1e-9:
        dt = alpha * dx / math.sqrt(G * max(hm, 0.005))
        if dt > 30.0:
            dt = 30.0
        nxt = f * frame_s
        if t < t_rain and t + dt > t_rain:
            dt = t_rain - t
        if t + dt > nxt:
            dt = nxt - t
        if dt < 1e-6:
            dt = 1e-6
        # 1. flows: row i does its x faces and the y face below it (row ny: only the top y faces)
        for i in prange(ny + 1):
            if i < ny:
                for j in range(nx + 1):
                    inl = j - 1 >= 0 and mask[i, j - 1]
                    inr = j < nx and mask[i, j]
                    if not inl and not inr:
                        qx[i, j] = 0.0
                    else:
                        qx[i, j] = _face(z[i, j - 1] if inl else 0.0, h[i, j - 1] if inl else 0.0,
                                         z[i, j] if inr else 0.0, h[i, j] if inr else 0.0,
                                         inl, inr, qx[i, j], dt, dx, n2)
            for j in range(nx):
                inl = i - 1 >= 0 and mask[i - 1, j]
                inr = i < ny and mask[i, j]
                if not inl and not inr:
                    qy[i, j] = 0.0
                else:
                    qy[i, j] = _face(z[i - 1, j] if inl else 0.0, h[i - 1, j] if inl else 0.0,
                                     z[i, j] if inr else 0.0, h[i, j] if inr else 0.0,
                                     inl, inr, qy[i, j], dt, dx, n2)
        # 2. a cell never gives more than it holds: how much to scale its outgoing faces
        for i in prange(ny):
            for j in range(nx):
                scale[i, j] = 1.0
                if not mask[i, j]:
                    continue
                o = max(qx[i, j + 1], 0.0) - min(qx[i, j], 0.0) + max(qy[i + 1, j], 0.0) - min(qy[i, j], 0.0)
                o *= dt / dx
                if o > h[i, j]:
                    scale[i, j] = h[i, j] / o
        # 3. scale each face by its giving cell
        for i in prange(ny + 1):
            if i < ny:
                for j in range(nx + 1):
                    q = qx[i, j]
                    if q > 0 and j - 1 >= 0:
                        qx[i, j] = q * scale[i, j - 1]
                    elif q < 0 and j < nx:
                        qx[i, j] = q * scale[i, j]
            for j in range(nx):
                q = qy[i, j]
                if q > 0 and i - 1 >= 0:
                    qy[i, j] = q * scale[i - 1, j]
                elif q < 0 and i < ny:
                    qy[i, j] = q * scale[i, j]
        # 4. depths
        rr = rain * dt if t < t_rain - 1e-9 else 0.0
        for i in prange(ny):
            rm, rn, rl = 0.0, 0.0, 0.0
            for j in range(nx):
                if not mask[i, j]:
                    continue
                dh = (qx[i, j] - qx[i, j + 1] + qy[i, j] - qy[i + 1, j]) * dt / dx
                o = 0.0                  # what left the area through this cell's open faces
                if j + 1 >= nx or not mask[i, j + 1]:
                    o += qx[i, j + 1]
                if j - 1 < 0 or not mask[i, j - 1]:
                    o -= qx[i, j]
                if i + 1 >= ny or not mask[i + 1, j]:
                    o += qy[i + 1, j]
                if i - 1 < 0 or not mask[i - 1, j]:
                    o -= qy[i, j]
                out[i, j] += o * dt * dx
                hn = h[i, j] + dh + rr
                rn += rr
                s = loss * dt
                if s > hn:
                    s = max(hn, 0.0)
                hn -= s
                rl += s
                if hn < 0:
                    hn = 0.0
                h[i, j] = hn
                if hn > hmax[i, j]:
                    hmax[i, j] = hn
                if hn >= wet:
                    wet_s[i, j] += dt
                if hn > rm:
                    rm = hn
            rowmax[i], rowrain[i], rowlost[i] = rm, rn, rl
        hm = rowmax.max()
        rained += rowrain.sum() * a
        lost += rowlost.sum() * a
        t += dt
        steps += 1
        if not took_rain and t >= t_rain - 1e-9:
            took_rain = True
            end_rain[:, :] = h
        if t >= nxt - 1e-9 and f < nf:
            for i in prange(ny):
                for j in range(nx):
                    v = 255.0 * math.sqrt(min(h[i, j], H_MAX_CODE) / H_MAX_CODE)
                    frames[f, i, j] = np.uint8(min(255.0, v + 0.5))
            f += 1
    return h, frames[:f], out, wet_s, hmax, end_rain, rained, lost, steps


def code(h):
    """Depth (m) → the frame byte."""
    return np.minimum(255, np.round(255 * np.sqrt(np.minimum(h, H_MAX_CODE) / H_MAX_CODE))).astype(np.uint8)


def decode(b):
    """Frame byte → depth (m)."""
    return H_MAX_CODE * (np.asarray(b, float) / 255) ** 2


def storm(z, mask, dx, mm_h, hours, loss_mm_h=0.0, drain_h=3.0, frame_s=None, alpha=0.7):
    """Run a storm on heights z (ny, nx; rows south → north) over `mask`. Rain mm_h for `hours`, then
    drain_h hours more with no rain. Returns plain numbers and arrays (see `summary` for the words)."""
    z = np.where(mask, z, 0.0).astype(float)
    mask = np.asarray(mask, bool)
    t_rain, t_end = hours * 3600.0, (hours + drain_h) * 3600.0
    if frame_s is None:
        frame_s = max(60.0, math.ceil(t_end / 150 / 60) * 60)      # about 150 frames at most, whole minutes
    h, frames, out, wet_s, hmax, end_rain, rained, lost, steps = _sim(
        z, mask, float(dx), mm_h / 1000 / 3600, t_rain, loss_mm_h / 1000 / 3600, t_end, float(frame_s),
        alpha, N_MAN ** 2, WET)
    return {"h": h, "frames": frames, "out": out, "wet_s": wet_s, "hmax": hmax, "end_rain": end_rain,
            "rained": rained, "lost": lost, "steps": steps, "frame_s": frame_s, "t_rain": t_rain, "t_end": t_end}


def summary(r, mask, dx, xy, top=6):
    """What happened, in numbers people use. xy(i, j) → map metres of a cell."""
    a = dx * dx
    stored = float(r["h"][mask].sum() * a)
    off = float(r["out"].sum())
    rain = r["rained"]
    # where it leaves: edge cells that let water out, grouped into runs along the edge
    lab, n = ndimage.label(r["out"] > 0.5, structure=np.ones((3, 3)))
    outs = []
    if n:
        vol = ndimage.sum(r["out"], lab, np.arange(1, n + 1))
        for k in np.argsort(vol)[::-1][:top]:
            ii, jj = np.nonzero(lab == k + 1)
            m = np.argmax(r["out"][ii, jj])
            outs.append({"m3": round(float(vol[k])), "xy": xy(ii[m], jj[m]), "share": round(float(vol[k]) / off * 100, 1) if off else 0})
    # where it stands: water ≥ 2 cm for 15 min or more, as connected patches
    lab, n = ndimage.label(mask & (r["wet_s"] >= 900), structure=np.ones((3, 3)))
    spots = []
    if n:
        idx = np.arange(1, n + 1)
        area = ndimage.sum(np.ones_like(r["wet_s"]), lab, idx) * a
        longest = ndimage.maximum(r["wet_s"], lab, idx)
        deep = ndimage.maximum(r["hmax"], lab, idx)
        peak = ndimage.sum(r["hmax"], lab, idx) * a
        left = ndimage.sum(np.where(r["h"] >= WET, r["h"], 0), lab, idx) * a
        order = np.argsort(area * longest)[::-1][:top]
        for k in order:
            ii, jj = np.nonzero(lab == k + 1)
            m = np.argmax(r["hmax"][ii, jj])
            spots.append({"ha": round(float(area[k]) / 1e4, 2), "hours": round(float(longest[k]) / 3600, 1),
                          "deep_cm": round(float(deep[k]) * 100), "m3_peak": round(float(peak[k])),
                          "m3_end": round(float(left[k])), "xy": xy(ii[m], jj[m])})
    wet_h = r["wet_s"][mask] / 3600
    return {"rain_m3": round(rain), "soak_m3": round(r["lost"]), "off_m3": round(off), "stand_m3": round(stored),
            "stand_rain_end_m3": round(float(r["end_rain"][mask].sum() * a)),
            "error_m3": round(rain - r["lost"] - off - stored),
            "off_pct": round(off / rain * 100, 1) if rain else 0,
            "wet_ha": {"15 min": round(float((wet_h >= 0.25).sum()) * a / 1e4, 2),
                       "1 h": round(float((wet_h >= 1).sum()) * a / 1e4, 2),
                       "3 h": round(float((wet_h >= 3).sum()) * a / 1e4, 2)},
            "still_ha": round(float((r["h"][mask] >= WET).sum()) * a / 1e4, 2),
            "deepest_cm": round(float(r["hmax"][mask].max()) * 100) if mask.any() else 0,
            "outs": outs, "spots": spots, "steps": int(r["steps"])}
