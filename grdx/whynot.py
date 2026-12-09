"""The "why not" report (step 6b): when no design fits, say which limit to change, and by how much.

The solver keeps what it tried (NoAnswer.ctx: the knot rows with a tag for the limit each side came from,
the cell blend B, natural z, and the limits). Here that LP is solved again "elastic": one limit at a time
may stretch by a slack t ≥ 0, and the LP finds the least t that gives an answer (dirt is only a tie-break).
  grade / smoothing / min fall / exit-height rows:   row + t ≥ lo,  row − t ≤ hi
  max cut / max fill:   X − t ≤ max   (the cells that use t are the "shaded strip")
  min / max height:     q + t ≥ min,  q − t ≤ max
  import / export:      cut − ratio·fill + a − b = −import   (a, b ≥ 0: the m³ to bring in or send out)
Each limit that can fix it alone becomes one fix. They are ranked by how far each one stretches, measured
against a "small change" for its kind (SCALE). If none works alone, all stretch together as one fix.
For placed exits (4b) it also tries moving each exit along the edge on the quick 20 m grid.
Each fix carries the settings to apply; the app re-solves with them (fixes are rounded outward a little,
because the report solves on every 2nd cell like stage 1).
"""
from __future__ import annotations

import math
import time

import numpy as np
from scipy import sparse

from .lpgrid import NoAnswer, TWO_STAGE_MIN, _highs, _num, cellv
from .water import edge_cells

# a "small change" for each kind, to rank fixes against each other
SCALE = {"grade_pct": 0.05, "smooth": 0.05, "m": 0.10, "m3_per_ha": 100.0}
MIN_FALL = 0.01          # % : the least min fall a fix may suggest
GRADES = ("main_min", "main_max", "cross_min", "cross_max", "drain_min")
NAMES = {"main_min": "Min main fall", "main_max": "Max main fall", "cross_min": "Min cross fall",
         "cross_max": "Max cross fall", "drain_min": "Min fall", "smooth": "Smooth", "max_cut": "Max cut",
         "max_fill": "Max fill", "min_z": "Min height", "max_z": "Max height"}


def _elastic(ctx: dict, cats: set[str], sample: bool = False):
    """Solve the LP with the limits in `cats` allowed to stretch. Returns (t per cat, q, X, kept cells,
    import change m³) or None if it still has no answer. sample=True: every 2nd cell only (a quick screen;
    it under-reads max cut, so the fix itself comes from a solve on every cell)."""
    A, lo, hi = ctx["rows"]
    tags, B, z, ii, jj, ks, sp, K = ctx["tags"], ctx["B"], ctx["z"], ctx["ii"], ctx["jj"], ctx["ks"], ctx["sp"], ctx["K"]
    zl, zh, mc, mf, ratio, imp = ctx["lim"][:6]
    n = len(z)
    step = max(2, int(round(ks / sp / 2))) if sample and n > TWO_STAGE_MIN else 1
    keep = (ii % step == 0) & (jj % step == 0)
    Bs, zs, ns = B[keep], z[keep], int(keep.sum())
    mcv, mfv = cellv(mc, n)[keep], cellv(mf, n)[keep]         # per cell (step 7 features set some to 0)
    w = np.full(ns, float(step * step))
    names = sorted(cats)                                     # one slack per stretched limit
    col = {c: k for k, c in enumerate(names)}
    nt = len(names)
    use_imp = "import" in cats
    # vars: q K | X ns | Y ns | t nt | a, b (import)
    nv = K + 2 * ns + nt + (2 if use_imp else 0)
    T0 = K + 2 * ns
    inf = np.inf
    blocks, rlo, rhi = [], [], []

    def put(M, l, h):
        M = sparse.csr_array(M)
        blocks.append(sparse.hstack([M, sparse.csr_array((M.shape[0], nv - M.shape[1]))]).tocsr())
        rlo.append(np.asarray(l, float)), rhi.append(np.asarray(h, float))

    lo2, hi2 = lo.copy(), hi.copy()
    el_lo = np.array([t[0] in cats for t in tags], dtype=bool) & np.isfinite(lo)
    el_hi = np.array([t[1] in cats for t in tags], dtype=bool) & np.isfinite(hi)
    lo2[el_lo], hi2[el_hi] = -inf, inf
    put(A, lo2, hi2)
    for side, sign in ((el_lo, 1.0), (el_hi, -1.0)):         # lo side: A q + t ≥ lo ; hi side: A q − t ≤ hi
        r = np.flatnonzero(side)
        if not len(r):
            continue
        k = len(r)
        tc = [T0 + col[tags[i][0 if sign > 0 else 1]] for i in r]
        Tm = sparse.csr_array((np.full(k, sign), (np.arange(k), tc)), shape=(k, nv))
        M = sparse.hstack([A[r], sparse.csr_array((k, nv - K))]).tocsr() + Tm
        blocks.append(M), rlo.append(lo[r] if sign > 0 else np.full(k, -inf)), rhi.append(hi[r] if sign < 0 else np.full(k, inf))
    I = sparse.identity(ns, format="csr")
    put(sparse.hstack([Bs, I, -I]), zs, zs)                  # B q + X − Y = z
    bal = np.zeros(nv)
    bal[K:K + ns], bal[K + ns:K + 2 * ns] = w, -ratio * w
    if use_imp:
        bal[-2], bal[-1] = 1.0, -1.0
    put(bal[None, :], [imp], [imp])
    # max cut / fill stretch only where the cell's limit is the section's own setting (a no-go cell stays no-go)
    own = {"max_cut": _num(ctx["s"].get("max_cut")), "max_fill": _num(ctx["s"].get("max_fill"))}
    for c, lv, off in (("max_cut", mcv, K), ("max_fill", mfv, K + ns)):
        r = np.flatnonzero(np.isclose(lv, own[c])) if c in cats and own[c] is not None else []
        if len(r):                                           # X − t ≤ max
            k = len(r)
            M = sparse.csr_array((np.r_[np.ones(k), -np.ones(k)],
                                  (np.r_[np.arange(k), np.arange(k)], np.r_[off + r, np.full(k, T0 + col[c])])),
                                 shape=(k, nv))
            blocks.append(M), rlo.append(np.full(k, -inf)), rhi.append(lv[r])
    for c, lim, sign in (("min_z", zl, 1.0), ("max_z", zh, -1.0)):
        if c in cats and lim is not None:                    # q + t ≥ min ; q − t ≤ max
            M = sparse.csr_array((np.r_[np.ones(K), np.full(K, sign)],
                                  (np.r_[np.arange(K), np.arange(K)], np.r_[np.arange(K), np.full(K, T0 + col[c])])), shape=(K, nv))
            blocks.append(M), rlo.append(np.full(K, lim) if sign > 0 else np.full(K, -inf))
            rhi.append(np.full(K, inf) if sign > 0 else np.full(K, lim))
    M = sparse.vstack(blocks).tocsr()
    qlo = np.full(K, -inf if (zl is None or "min_z" in cats) else zl)
    qhi = np.full(K, inf if (zh is None or "max_z" in cats) else zh)
    xhi, yhi = mcv.copy(), mfv.copy()
    if "max_cut" in cats and own["max_cut"] is not None:
        xhi[np.isclose(xhi, own["max_cut"])] = inf
    if "max_fill" in cats and own["max_fill"] is not None:
        yhi[np.isclose(yhi, own["max_fill"])] = inf
    clo = np.concatenate([qlo, np.zeros(2 * ns + nt + (2 if use_imp else 0))])
    thi = np.full(nt + (2 if use_imp else 0), inf)
    if "drain_min" in col:                                   # water must still fall: min fall stays ≥ MIN_FALL
        f0 = _num(ctx["s"].get("drain_min"))
        thi[col["drain_min"]] = max(0.0, ((0.02 if f0 is None else f0) - MIN_FALL) / 100 * ks)
    chi = np.concatenate([qhi, xhi, yhi, thi])
    # least stretch first (each slack in "small changes"), the least dirt only as a tie-break
    c = np.concatenate([np.zeros(K), 1e-6 * w, 1e-6 * w, [1.0 / _scale(ctx, k) for k in names],
                        np.full(2 if use_imp else 0, 1.0 / _scale(ctx, "import"))])
    x, status, _ = _highs(c, clo, chi, M, np.concatenate(rlo), np.concatenate(rhi))
    if status != "optimal":
        return None
    t = {k: float(x[T0 + col[k]]) for k in names}
    dimp = float(x[-2] - x[-1]) * sp * sp if use_imp else 0.0
    return t, x[:K], x[K:K + ns], keep, dimp


def _scale(ctx: dict, k: str) -> float:
    """A "small change" of this limit, in the slack's own units (m per knot step, m, or cell units)."""
    ks, sp = ctx["ks"], ctx["sp"]
    if k in GRADES or k == "exit":
        return SCALE["grade_pct"] / 100 * ks if k != "exit" else SCALE["m"]
    if k == "smooth":
        return SCALE["smooth"] / 1e4 * ks * ks
    if k == "import":
        return SCALE["m3_per_ha"] * len(ctx["z"]) * sp * sp / 1e4 / (sp * sp)
    return SCALE["m"]


def _out(v: float, step: float, up: bool) -> float:
    """Round outward (so the fix is a little more than just enough)."""
    return round((math.ceil(v / step + 1e-9) if up else math.floor(v / step - 1e-9)) * step, 6)


def _fix(ctx: dict, k: str, t: float, q, X, keep, dimp) -> dict | None:
    """Turn the stretch of one limit into words and the settings to apply."""
    s, ks = ctx["s"], ctx["ks"]
    if k in GRADES or k == "smooth":
        old = _num(s[k]) if k != "drain_min" else (_num(s.get(k)) if _num(s.get(k)) is not None else 0.02)
        d = t / ks * 100 if k != "smooth" else t / (ks * ks) * 1e4
        lower = k.endswith("_min")
        new = _out(old - d if lower else old + d, 0.005, up=not lower)
        if k == "drain_min":
            if old - d < MIN_FALL - 1e-6:
                return None                                  # the water would have to stand still: no fix
            new = max(new, MIN_FALL)
        u = "% per 100 m" if k == "smooth" else "%"
        verb = "needs to drop to" if lower else ("needs to allow" if k == "smooth" else "needs to be")
        text = f"{NAMES[k]} {verb} {new:.3f} {u} (not {old:g})"
        if lower and new < 0:
            text += ": it would have to rise that way"
        return {"key": k, "text": text, "set": {k: new}}
    if k in ("max_cut", "max_fill"):
        old = float(s[k])
        new = _out(old + t + 0.005, 0.01, up=True)
        g = ctx["g"]
        over = X > old + 1e-4 if k == "max_cut" else None
        fix = {"key": k, "text": f"{NAMES[k]} needs to be {new:.2f} m (not {old:g})", "set": {k: new}}
        if over is not None and over.any():
            i, j = ctx["ii"][keep][over], ctx["jj"][keep][over]
            step = int(round(np.sqrt(len(ctx["z"]) / max(1, keep.sum()))))
            fix["strip"] = {"en": np.column_stack([g.e[i, j], g.n[i, j]]).round(2).tolist(),
                            "size": step * ctx["sp"], "bearing": g.bearing}
            fix["text"] += " in the shaded strip"
        return fix
    if k in ("min_z", "max_z"):
        old = float(s[k])
        new = _out(old - t, 0.01, up=False) if k == "min_z" else _out(old + t, 0.01, up=True)
        return {"key": k, "text": f"{NAMES[k]} needs to be {new:.2f} m (not {old:g})", "set": {k: new}}
    if k == "import":
        old = float(s.get("import_m3") or 0)
        d = dimp * 1.05
        new = _out(old + d, 10, up=d > 0)
        if old == 0:
            text = f"Bring in ~{abs(new):,.0f} m³" if new > 0 else f"~{abs(new):,.0f} m³ has to go out"
        else:
            text = f"Import needs to be {new:+,.0f} m³ (not {old:+,.0f})"
        return {"key": k, "text": text, "set": {"import_m3": new}}
    if k in ("hinge", "fixed"):                              # step 7: let the join / the held feature move
        old = _num(s.get(k + "_tol"))
        old = 0.02 if old is None else old
        new = _out(old + t + 0.005, 0.01, up=True)
        what = "The join to the locked section" if k == "hinge" else "Fixed features"
        return {"key": k, "text": f"{what} needs to allow ±{new:.2f} m (not ±{old:g})", "set": {k + "_tol": new}}
    if k == "inflow":                                       # step 11: the edge can't sit low enough
        return {"key": "inflow", "text": f"Can't take the water from outside: the edge would have to sit "
                f"{max(t, 0.01):.2f} m above where it arrives. Leave that water out", "set": {"inflow": False}}
    if k == "floor":                                        # 12a: the drain is the exit, at its own floor
        return {"key": "floor", "text": f"The drain is too shallow here: the field beside it would have to sit "
                f"{max(t, 0.01):.2f} m lower than its min depth allows. Deepen the drain, or use other exits",
                "set": {}}
    if k in ("drain_grade", "drain_fix", "drain_depth"):   # 12b: the drain floor solved with the field
        what = {"drain_grade": "its min/max grade", "drain_fix": "its held heights (outlet, inlet, pins)",
                "drain_depth": "its min/max depth"}[k]
        return {"key": k, "text": f"The drain's floor can't keep {what} by {max(t, 0.01):.2f} m. Change the drain's "
                f"profile, or keep its floor as it is", "set": {"shape_drain": False} if k != "drain_depth" else {}}
    if k == "exit":
        A = ctx["rows"][0]
        n0 = ctx["n_base"]
        held = [i for i, x in enumerate(s["exits"] or []) if x.get("z") not in (None, "") or x.get("below") not in (None, "")]
        exits = [dict(x) for x in s["exits"]]
        words = []
        for r, i in enumerate(held):
            got, want = float((A[[n0 + r]] @ q)[0]), float(ctx["rows"][1][n0 + r])
            if abs(got - want) < 0.005:
                continue
            x = exits[i]
            if x.get("below") not in (None, ""):
                x["below"] = round(float(x["below"]) + (want - got) + (0.01 if want > got else -0.01), 2)
            else:
                x["z"] = round(got + (-0.01 if want > got else 0.01), 2)
            words.append(f"exit {i + 1} {abs(want - got):.2f} m {'lower' if got < want else 'higher'}")
        if not words:
            return None
        return {"key": "exit", "text": "Let " + ", ".join(words), "set": {"exits": exits}}
    return None


def _compass(de: float, dn: float) -> str:
    a = math.degrees(math.atan2(de, dn)) % 360
    return ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"][int((a + 22.5) // 45) % 8]


def _move_exits(surf, coords, s: dict, budget_s: float = 8.0) -> list[dict]:
    """Placed exits (4b): try each one at other spots along the edge, nearest first. Each spot is the
    lowest edge cell in its distance band. A spot is tried on the quick 20 m grid, and if that works,
    on the real grid; the first that works on both is the fix."""
    from .design import solve
    from .surface import make_grid
    exits = s.get("exits") or []
    if s.get("method") != "drain" or not exits or any(x.get("auto") for x in exits):
        return []
    t0, out = time.perf_counter(), []
    quick = {**s, "spacing": max(20.0, float(s.get("spacing") or 5))}
    for i, x in enumerate(exits[:3]):
        g = make_grid(surf, coords, spacing=quick["spacing"])
        ed = edge_cells(g.mask)
        e, n, zz = g.e[ed], g.n[ed], g.z[ed]
        dist = np.hypot(e - x["e"], n - x["n"])
        for a, b in ((15, 30), (30, 50), (50, 80), (80, 120), (120, 170), (170, 240), (240, 320)):
            k = np.flatnonzero((dist >= a) & (dist < b))
            if not len(k) or time.perf_counter() - t0 > budget_s:
                continue
            k = k[np.argmin(zz[k])]
            moved = [dict(v) for v in exits]
            moved[i] = {**moved[i], "e": round(float(e[k]), 2), "n": round(float(n[k]), 2)}
            try:
                solve(surf, coords, {**quick, "exits": moved})
                if quick["spacing"] != float(s.get("spacing") or 5):
                    solve(surf, coords, {**s, "exits": moved})
            except NoAnswer:
                continue
            m = float(dist[k])
            out.append({"key": "move", "text": f"Move exit {i + 1} {m:.0f} m {_compass(e[k] - x['e'], n[k] - x['n'])}",
                        "set": {"exits": moved}, "rel": m / 40.0})
            break
    return out


def _together(surf, coords, ctx: dict, have: set[str]) -> dict | None:
    """Every limit stretches at once. On every cell this LP is slow for HiGHS (29 s on 50 ha), so big
    sections solve it on every 2nd cell (2 s), then check the fix with a real solve and widen it
    (×1.3, ×1.7) until it works."""
    from .design import solve
    sample = len(ctx["z"]) > TWO_STAGE_MIN
    r = _elastic(ctx, have, sample=sample)
    if r is None:
        return None
    t, q, X, keep, dimp = r
    cap = ((_num(ctx["s"].get("drain_min")) or 0.02) - MIN_FALL) / 100 * ctx["ks"]
    for grow in ((1.0, 1.3, 1.7) if sample else (1.0,)):
        tt = {k: (min(v * grow, cap) if k == "drain_min" else v * grow) for k, v in t.items()}
        parts = [f for k in sorted(have) if (k == "import" and abs(dimp) > 1) or tt.get(k, 0) > 1e-6
                 for f in [_fix(ctx, k, tt.get(k, 0.0), q, X, keep, dimp * grow)] if f]
        if not parts:
            return None
        fix = {"key": "together", "text": "No one change is enough. Together: " +
               "; ".join(p["text"][0].lower() + p["text"][1:] for p in parts),
               "set": {k: v for p in parts for k, v in p["set"].items()},
               "strip": next((p["strip"] for p in parts if "strip" in p), None), "rel": 0}
        if not sample:
            return fix
        try:
            solve(surf, coords, {**ctx["s"], **fix["set"]})
            return fix
        except NoAnswer:
            continue
    return None


def _finer_knots(surf, coords, ctx: dict) -> list[dict]:
    """Step 7: a join or a feature close to another can need the design to bend inside one knot square.
    Try half the knot spacing (one solve)."""
    from .design import solve
    ks, sp = ctx["ks"], ctx["sp"]
    k2 = max(sp, round(ks / 2 / sp) * sp)
    if k2 >= ks:
        return []
    try:
        solve(surf, coords, {**ctx["s"], "knot": k2})
    except NoAnswer:
        return []
    return [{"key": "knot", "text": f"Use {k2:g} m knots (not {ks:g}), so the design can bend between the join "
             "and features that sit close together", "set": {"knot": k2}, "rel": 1.0}]


def explain(surf, coords, settings: dict) -> dict:
    """Solve; if no design fits, find the fixes. {"fits": True} or {"fits": False, "msg", "fixes": [...]},
    each fix {"key", "text", "set": settings to change, "rel": size in small changes, maybe "strip"}."""
    from .design import solve
    t0 = time.perf_counter()
    try:
        solve(surf, coords, settings)
        return {"fits": True}
    except NoAnswer as e:
        ctx = e.ctx
        msg = str(e)
    if ctx is None:
        return {"fits": False, "msg": msg, "fixes": []}
    tags = ctx["tags"]
    have = {t for pair in tags for t in pair if t}
    have |= {k for k in ("max_cut", "max_fill", "min_z", "max_z") if _num(ctx["s"].get(k)) is not None}
    have.add("import")
    fixes = []
    for k in sorted(have):
        r = _elastic(ctx, {k}, sample=True)                  # quick screen: can this limit fix it alone?
        if r is not None:
            r = _elastic(ctx, {k})                           # yes: how far, on every cell
        if r is None:
            continue
        t, q, X, keep, dimp = r
        size = abs(dimp) / (_scale(ctx, "import") * ctx["sp"] ** 2) if k == "import" else t[k] / _scale(ctx, k)
        f = _fix(ctx, k, t.get(k, 0.0), q, X, keep, dimp)
        if f:
            fixes.append({**f, "rel": round(float(size), 2)})
            if k == "smooth":                                # looser than any number: always fixes it too
                fixes.append({"key": "smooth_off", "text": "Turn Smooth off", "set": {"smooth": None},
                              "rel": round(float(size), 2) + 0.01})
    together = False
    if not fixes:                                            # nothing works alone: stretch everything at once
        f = _together(surf, coords, ctx, have)
        if f:
            together, fixes = True, [f]
    fixes += _move_exits(surf, coords, ctx["s"])
    if {"hinge", "fixed"} & have or ctx["s"].get("_work", {}) and ctx["s"]["_work"].get("features"):
        fixes += _finer_knots(surf, coords, ctx)
    fixes.sort(key=lambda f: f["rel"])
    return {"fits": False, "msg": msg, "fixes": fixes, "together": together,
            "seconds": round(time.perf_counter() - t0, 2)}
