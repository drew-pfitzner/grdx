"""Variable-slope design on the grid (step 5): the least dirt moved, within your limits.

Same idea as EziGrade's .lpx (see lpx.py), on a regular grid that follows the bearing:
  each cell has cut X ≥ 0 and fill Y ≥ 0, design = natural − X + Y
  minimise Σ (X + Y)
  design heights live on a knot lattice (default 20 m); each cell blends its 4 knots
  main fall   between knots along j (downhill)  in [main_min, main_max]
  cross fall  between knots along i (to the right)  in [cross_min, cross_max]
  smoothing   |change in grade| between neighbouring pairs ≤ smooth (per 100 m), both ways
  X ≤ max cut, Y ≤ max fill, min_z ≤ design ≤ max_z
  balance     cut − ratio × fill = − import   (bank m³; ratio 1.4 like the .lpx)
Solved by HiGHS (interior point), called through highspy.
"""
from __future__ import annotations

import time

import numpy as np
from scipy import sparse
import highspy

from .surface import Grid


class NoAnswer(ValueError):
    """No design fits. `ctx` (set by solve_grid) holds the LP pieces, so whynot.py can stretch the limits."""
    ctx: dict | None = None


def _num(v):
    return None if v in (None, "") else float(v)


def _highs(c, clo, chi, M, rlo, rhi):
    """min c·x, clo ≤ x ≤ chi, rlo ≤ M x ≤ rhi. Interior point + crossover: 8.5 s on 50 ha at 5 m, where
    simplex takes 26 s and PDLP 76 s (WPN, Dec 2026)."""
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("solver", "ipm")
    h.setOptionValue("run_crossover", "on")
    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = len(c), M.shape[0]
    lp.col_cost_, lp.col_lower_, lp.col_upper_ = c, clo, chi
    lp.row_lower_, lp.row_upper_ = rlo, rhi
    A = sparse.csc_array(M)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_, lp.a_matrix_.index_, lp.a_matrix_.value_ = A.indptr, A.indices, A.data
    h.passModel(lp)
    h.run()
    st = h.getModelStatus()
    if st == highspy.HighsModelStatus.kOptimal:
        sol = h.getSolution()
        return np.array(sol.col_value), "optimal", np.array(sol.col_dual)
    if st in (highspy.HighsModelStatus.kInfeasible, highspy.HighsModelStatus.kUnboundedOrInfeasible):
        return None, "infeasible", None
    return None, h.modelStatusToString(st), None


def cellv(v, n):
    """A limit as one value per cell: None = no limit (inf), a number for all, or already per cell."""
    return np.full(n, np.inf) if v is None else np.broadcast_to(np.asarray(v, float), (n,)).copy()


def sub(v, k):
    """A per-cell limit cut down to the cells in mask k (a plain number or None stays as it is)."""
    return v if v is None or np.ndim(v) == 0 else np.asarray(v)[k]


TRUST = 0.05            # m: how far knots may move from stage 1 in stage 2
TWO_STAGE_MIN = 2000    # cells: below this one plain solve is quick enough


def _stage(knot_rows, B, z, w, near, band, zl, zh, mc, mf, ratio, imp, K, r=None, trust=TRUST, xc=None, mult=None):
    """One LP. Cells in `near` (or all, if near is None) get cut/fill variables X, Y. The rest are more than
    TRUST from grade and the knots can move at most TRUST, so their side (cut or fill) is fixed and their
    dirt is a straight line in the knot heights: it goes into the knot costs and the balance row, with
    no variables at all. xc = (cost, low, high) for every column (12b: drain floor columns have a price
    and no height limits) in place of min_z/max_z. mult (per cell, 16): the cell's dirt counts this many
    times, in the cost and the balance row (1 + its share of the edge blend: that dirt moves too). Returns (q, any knot pressed on the band)."""
    A, lo, hi = knot_rows
    nr, n = A.shape[0], len(z)
    near = np.ones(n, dtype=bool) if near is None else near
    S = np.flatnonzero(near)
    ns = len(S)
    rr = np.zeros(n) if r is None else r
    cutf, fillf = (~near) & (rr > 0), (~near) & (rr < 0)
    wc, wf = w * cutf, w * fillf
    mb = np.ones(n) if mult is None else mult
    bc, bf = wc * mb, wf * mb
    # fixed cells: cut = z − Bq, fill = Bq − z
    cq = -(B.T @ bc) + (B.T @ bf)                            # knot costs
    bal_q = -(B.T @ bc) - ratio * (B.T @ bf)                 # balance row, knot part
    bal_c = float(bc @ z) + ratio * float(bf @ z)            # … and its constant (moved to the right side)
    Bs, ws = B[S], w[S]
    wb = ws * mb[S]
    I = sparse.identity(ns, format="csr")
    rows = [sparse.hstack([A, sparse.csr_array((nr, 2 * ns))]),
            sparse.hstack([Bs, I, -I]),
            sparse.hstack([sparse.csr_array(bal_q[None, :]), sparse.csr_array(wb[None, :]),
                           sparse.csr_array(-ratio * wb[None, :])])]
    rlo, rhi = [lo, z[S], [imp - bal_c]], [hi, z[S], [imp - bal_c]]
    inf = np.inf
    for lim, side, sign in ((mc, cutf, 1.0), (mf, fillf, -1.0)):      # max cut/fill on fixed cells near the limit
        if lim is None:
            continue
        lv = np.broadcast_to(np.asarray(lim, float), (n,))   # one limit, or one per cell (step 7 features)
        k = side & (sign * rr > lv - trust)
        if k.any():                                          # cut: z − Bq ≤ mc → Bq ≥ z − mc ; fill: Bq ≤ z + mf
            rows.append(sparse.hstack([B[k], sparse.csr_array((int(k.sum()), 2 * ns))]))
            rlo.append(z[k] - lv[k] if sign > 0 else np.full(k.sum(), -inf))
            rhi.append(np.full(k.sum(), inf) if sign > 0 else z[k] + lv[k])
    M = sparse.vstack(rows).tocsr()
    qlo, qhi = np.full(K, -inf if zl is None else zl), np.full(K, inf if zh is None else zh)
    if xc is not None:
        cq, qlo, qhi = cq + xc[0], xc[1].copy(), xc[2].copy()
    if band is not None:
        qlo, qhi = np.maximum(qlo, band[0]), np.minimum(qhi, band[1])
    clo = np.concatenate([qlo, np.zeros(2 * ns)])
    chi = np.concatenate([qhi, cellv(mc, n)[S], cellv(mf, n)[S]])
    c = np.concatenate([cq, wb, wb])
    x, status, dual = _highs(c, clo, chi, M, np.concatenate(rlo), np.concatenate(rhi))
    if status != "optimal":
        if band is not None:
            return None, False
        raise NoAnswer("No design fits all these limits. Try a wider slope range, a looser Smooth (bigger, or off), "
                       "a bigger max cut/fill, or some import/export." if status == "infeasible" else
                       f"The solver stopped: {status}")
    q = x[:K]
    # the band matters only where it has a price: a knot that sits on it but costs nothing to move
    # (no cells lean on it) isn't being held back
    priced = np.abs(dual[:K]) > 1e-7
    edge = band is not None and bool((priced & (q - band[0] < 1e-6) & (qlo == band[0])).any()
                                     or (priced & (band[1] - q < 1e-6) & (qhi == band[1])).any())
    return q, edge


def _knots(g: Grid, ks: float):
    """Bilinear weights from a knot lattice (spacing ks, same frame as the grid) to every active cell.
    Returns (B: cells × used knots, knot index grid (KV, KU) with −1 where unused, knot u/v positions)."""
    m = g.mask
    ii, jj = np.nonzero(m)
    r = ks / g.spacing                                   # cells per knot step
    fu, fv = jj / r, ii / r                              # knot coordinates of each cell centre
    j0, i0 = np.minimum(np.floor(fu).astype(int), int(np.ceil((g.nu - 1) / r)) - 1).clip(0), \
        np.minimum(np.floor(fv).astype(int), int(np.ceil((g.nv - 1) / r)) - 1).clip(0)
    KU, KV = int(np.ceil((g.nu - 1) / r)) + 1, int(np.ceil((g.nv - 1) / r)) + 1
    tu, tv = fu - j0, fv - i0
    corners = [(i0, j0, (1 - tv) * (1 - tu)), (i0, j0 + 1, (1 - tv) * tu),
               (i0 + 1, j0, tv * (1 - tu)), (i0 + 1, j0 + 1, tv * tu)]
    used = np.zeros((KV, KU), dtype=bool)
    for a, b, w in corners:
        used[a[w > 1e-12], b[w > 1e-12]] = True
    kix = np.full((KV, KU), -1)
    kix[used] = np.arange(used.sum())
    n = len(ii)
    rr, cc, vv = [], [], []
    for a, b, w in corners:
        k = w > 1e-12
        rr.append(np.arange(n)[k]), cc.append(kix[a[k], b[k]]), vv.append(w[k])
    B = sparse.csr_array((np.concatenate(vv), (np.concatenate(rr), np.concatenate(cc))), shape=(n, int(used.sum())))
    return B, kix


def solve_grid(g: Grid, ref, s: dict, bearing: float, auto: bool):
    """Design heights live on a knot lattice (default 20 m, never finer than the grid). Cells take their
    height by bilinear blend from the 4 knots around them, so slope and smoothing limits are rows on the
    knots only (small), while cut and fill are still counted on every cell. A bilinear blend keeps every
    fall between knot lines, so the slope limits hold everywhere, not just at the knots."""
    from .design import LP_DEFAULTS, stats, _uv
    s = {**LP_DEFAULTS, **s}
    t0 = time.perf_counter()
    m = g.mask
    n = int(m.sum())
    sp, ratio = g.spacing, float(s["ratio"])
    ks = max(sp, round(float(s.get("knot") or 20.0) / sp) * sp)
    B, kix = _knots(g, ks)
    K = B.shape[1]
    z = g.z[m]
    # vars: q (knot heights, K) | X cut (n) | Y fill (n).  Rows on knots: lo ≤ Σ w·q ≤ hi
    rows, cols, vals, lo, hi = [], [], [], [], []
    tags = []                    # per knot row: (limit its low side comes from, … its high side) for whynot.py

    def add(idxs, ws, lo_v, hi_v, tag_lo=None, tag_hi=None):
        k = len(idxs[0])
        if k == 0 or (lo_v is None and hi_v is None):
            return
        r = np.arange(len(lo), len(lo) + k)
        for a, w in zip(idxs, ws):
            rows.append(r), cols.append(a), vals.append(np.full(k, w))
        tags.extend([(tag_lo, tag_hi)] * k)
        lo.extend([-np.inf if lo_v is None else lo_v] * k)
        hi.extend([np.inf if hi_v is None else hi_v] * k)

    def runs(axis, L):
        out = []
        for o in range(L):
            e = kix.shape[axis] - (L - 1) + o
            out.append(kix[:, o:e] if axis == 1 else kix[o:e, :])
        k = np.logical_and.reduce([a >= 0 for a in out])
        return [a[k] for a in out]

    drain = s["method"] == "drain"
    pct = lambda v: None if _num(v) is None else _num(v) / 100 * ks      # grade % → height step per knot
    if drain:      # no set bearing: max grades hold both ways, min grades come from the flow tree instead
        for axis, k in ((1, "main_max"), (0, "cross_max")):
            v = pct(s[k])
            add(runs(axis, 2), [1.0, -1.0], None if v is None else -v, v, k, k)
    else:
        for axis, lo_k, hi_k in ((1, "main_min", "main_max"), (0, "cross_min", "cross_max")):
            add(runs(axis, 2), [1.0, -1.0], pct(s[lo_k]), pct(s[hi_k]), lo_k, hi_k)     # fall = q_a − q_b
    sm = _num(s["smooth"])
    if sm is not None:
        k = sm / 100 / 100 * ks * ks                                      # % per 100 m → height per knot²
        for axis in (1, 0):
            add(runs(axis, 3), [1.0, -2.0, 1.0], -k, k, "smooth", "smooth")
    nr = len(lo)
    A = sparse.csr_array((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                         shape=(nr, K)) if nr else sparse.csr_array((0, K))
    lo, hi = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
    # step 7: hinges to locked neighbours and fixed features are rows on cell blends; no-go, cut-only and
    # borrow come back as per-cell max cut / max fill
    from .workflow import cell_limits, report
    wrows, mc, mf, winfo = cell_limits(g, s.get("_work"), s)
    if wrows:
        A = sparse.vstack([A] + [B[idx] for idx, *_ in wrows]).tocsr()
        lo = np.concatenate([lo] + [r[1] for r in wrows])
        hi = np.concatenate([hi] + [r[2] for r in wrows])
        for idx, _, _, tag in wrows:
            tags.extend([(tag, tag)] * len(idx))
    # 12a: a drawn drain as the exit. The cells inside the knot squares it runs through get their own
    # height (a column each, in place of their knot blend), so the field can fall into it from both sides
    always = None
    if drain and any(x.get("sink") for x in s.get("exits") or []):
        from .drain import band_rows, free_cells
        fc = free_cells(g, s["exits"], ks)
        if len(fc):
            row_of = np.full(m.size, -1)
            row_of[np.flatnonzero(m.ravel())] = np.arange(n)
            fr = row_of[fc]
            keep = np.ones(n)
            keep[fr] = 0
            B = sparse.hstack([sparse.diags_array(keep) @ B,
                               sparse.csr_array((np.ones(len(fr)), (fr, np.arange(len(fr)))), shape=(n, len(fr)))]).tocsr()
            B.eliminate_zeros()
            A = sparse.hstack([A, sparse.csr_array((A.shape[0], len(fr)))]).tocsr()
            K = B.shape[1]
            always = np.zeros(n, dtype=bool)
            always[fr] = True
        gm = [v for v in (_num(s["main_max"]), _num(s["cross_max"])) if v is not None]
        for R, rl, rh, tag in band_rows(g, s["exits"], ks, B, float(s.get("drain_min") or 0.02) / 100,
                                        max(gm) / 100 if gm else None, kix):
            A = sparse.vstack([A, R]).tocsr()
            lo, hi = np.concatenate([lo, rl]), np.concatenate([hi, rh])
            tags.extend([(tag, tag if tag != "drain_min" else None)] * R.shape[0])
    zl, zh = _num(s["min_z"]), _num(s["max_z"])
    # 12b: the drain's floor is solved here too: a column per drain station (and one for its cut area),
    # with its own grades, depths and outlet, and the field on the line held its min depth above it
    xc, fl = None, None
    if drain and s.get("_floor") and any(x.get("sink") for x in s.get("exits") or []):
        from .drain import floor_lp
        fl = floor_lp(g, s["_floor"], s["exits"], ks, B)
        K0, N2 = B.shape[1], 2 * fl["N"]
        B = sparse.hstack([B, sparse.csr_array((n, N2))]).tocsr()
        A = sparse.hstack([A, sparse.csr_array((A.shape[0], N2))]).tocsr()
        for R, rl, rh, tag in fl["rows"]:
            A = sparse.vstack([A, R]).tocsr()
            lo, hi = np.concatenate([lo, rl]), np.concatenate([hi, rh])
            tags.extend([tag] * R.shape[0])
        K = B.shape[1]
        fl["K0"] = K0
        s["exits"] = [{k: v for k, v in x.items() if k not in ("floor", "depth")} for x in s["exits"]]
        xc = (np.r_[np.zeros(K0), fl["cost"] / (sp * sp)],
              np.r_[np.full(K0, -np.inf if zl is None else zl), fl["lo"]],
              np.r_[np.full(K0, np.inf if zh is None else zh), fl["hi"]])
    # in cell units: Σ cut − ratio Σ fill = imp. _blend_m3 = what the edge blend leaves out of balance (16)
    imp = -(float(s["import_m3"] or 0) + float(s.get("_blend_m3") or 0)) / (sp * sp)
    bw = s.get("_blend_w")
    lim = (zl, zh, mc, mf, ratio, imp, None if bw is None else 1.0 + np.asarray(bw, float))
    ii, jj = np.nonzero(m)
    t1 = time.perf_counter()
    extra, info = {}, {"n_hold": 0, "n_floor": 0}

    def tried(rows, **kw):       # on "no answer", keep what was tried so whynot.py can stretch it
        try:
            return _solve_q(rows, B, z, K, ii, jj, ks, sp, lim, always=always, xc=xc, **kw)
        except NoAnswer as e:
            n0 = len(tags)
            t = tags + [("exit", "exit")] * info["n_hold"] + [("floor", None)] * info["n_floor"]
            t += [("drain_min", None)] * (rows[0].shape[0] - len(t))
            e.ctx = {"rows": rows, "tags": t[:rows[0].shape[0]], "B": B, "z": z, "ii": ii, "jj": jj, "ks": ks,
                     "sp": sp, "lim": lim, "K": K, "n_base": n0, "s": s, "bearing": bearing, "g": g}
            raise
    if drain:
        from .drain import route
        A, lo, hi, extra = route(g, s, B, kix, ks, z, (A, lo, hi),
                                 lambda rows, coarse: tried(rows, coarse=coarse), info)
    # drain-to-exit moves knots further than a plain fit, so its band starts wider (a narrow one is
    # nearly always pressed, and that round is wasted: 50 ha divert 11.3 s → see the step 6 note)
    q, rounds = tried((A, lo, hi), trust0=4 * TRUST if drain else TRUST)
    rounds += extra.pop("rounds", 0)
    d = np.full(m.shape, np.nan)
    d[m] = B @ q
    if drain:                    # some cells can't reach an exit: one repair round (see drain.repair_rows)
        from .drain import check, repair_rows
        if not check(g, d, extra["exits"], ks)["ok"]:
            fix = repair_rows(g, d, extra["exits"], B, kix, ks, float(s.get("drain_min") or 0.02) / 100)
            if fix is not None:
                rows = (sparse.vstack([A, fix[0]]).tocsr(), np.concatenate([lo, fix[1]]), np.concatenate([hi, fix[2]]))
                try:
                    q2, k = _solve_q(rows, B, z, K, ii, jj, ks, sp, lim, trust0=4 * TRUST, always=always, xc=xc)
                    rounds += k
                    d2 = np.full(m.shape, np.nan)
                    d2[m] = B @ q2
                    if check(g, d2, extra["exits"], ks)["stuck_cells"] < check(g, d, extra["exits"], ks)["stuck_cells"]:
                        q, d = q2, d2
                    extra["repaired"] = True
                except NoAnswer:
                    extra["repaired"] = False
    t2 = time.perf_counter()
    # what came out: real grade ranges and the plane that best matches it (for labels and the timeline)
    falls = lambda axis: (lambda a, b: (q[a] - q[b]) / ks * 100)(*runs(axis, 2))
    mg, cg = falls(1), falls(0)
    u, v = _uv(g, ref, bearing)
    Am = np.column_stack([np.ones(n), u[m], v[m]])
    (_, bu, bv), *_ = np.linalg.lstsq(Am, d[m], rcond=None)
    keep = {k: (_num(s[k]) if k != "import_m3" else float(s[k] or 0)) for k in
            ("main_min", "main_max", "cross_min", "cross_max", "smooth", "max_cut", "max_fill", "min_z", "max_z", "import_m3")}
    rng = lambda a: [round(float(a.min()), 4), round(float(a.max()), 4)] if len(a) else None
    rec = {"method": s["method"], "bearing": round(bearing, 3), "auto_bearing": auto,
           "main_pct": round(-bu * 100, 5), "cross_pct": round(-bv * 100, 5), "ratio": ratio, "spacing": sp,
           "knot": ks, "ref": list(ref), **keep, "got": {"main": rng(mg), "cross": rng(cg)},
           "knots": K, "rounds": rounds, "solve_s": round(t2 - t1, 3), "build_s": round(t1 - t0, 3), "stats": stats(g, d, ratio)}
    if s.get("_work"):
        rec["work"] = report(g, d, winfo)
        rec["hinge_tol"], rec["fixed_tol"] = _num(s.get("hinge_tol")), _num(s.get("fixed_tol"))
    if drain:
        from .drain import check
        rec["drain_min"] = _num(s.get("drain_min"))
        rec.update(extra)
        rec["drains"] = check(g, d, rec["exits"], ks)
        if fl is not None:
            from .drain import floor_report
            rec["drain_floor"] = floor_report(fl, q)
        if winfo.get("inflow"):
            from .inflow import report as inflow_report
            rec["inflow"] = inflow_report(g, d, rec["exits"], ks, winfo["inflow"])
        elif s.get("inflow") is False:
            rec["inflow"] = {"off": True}
    return rec, g, d


def _solve_q(knot_rows, B, z, K, ii, jj, ks, sp, lim, coarse=False, trust0=TRUST, always=None, xc=None):
    """Knot heights q for these knot rows. Big sections: stage 1 on every `step`-th cell, then stage 2 on
    every cell with the knots held near stage 1 (see the module notes). coarse=True stops after stage 1
    (drain-to-exit routing rounds). Cells in `always` (with their own height, 12a) are in stage 1 too,
    each counted once. Returns (q, LP solves)."""
    zl, zh, mc, mf, ratio, imp, mult = lim
    n = len(z)
    rounds = 0
    step = max(2, int(round(ks / sp / 2)))                   # stage 1 samples every `step`-th cell (10 m for 20 m knots)
    if n > TWO_STAGE_MIN:
        lat = (ii % step == 0) & (jj % step == 0)
        keep = lat | (always if always is not None else False)
        (q, _), rounds = _stage(knot_rows, B[keep], z[keep], np.where(lat[keep], step * step * 1.0, 1.0), None, None,
                                zl, zh, sub(mc, keep), sub(mf, keep), ratio, imp, K, xc=xc, mult=sub(mult, keep)), 1
        if coarse:
            return q, rounds
        for k in range(3):                                   # stage 2: every cell, knots within ±trust of q
            tr = trust0 * 4 ** k                             # pushed on the band last time: widen it
            r = z - B @ q
            near = np.abs(r) < tr
            if near.mean() > 0.95:                           # nearly every cell near grade: no saving, solve it whole
                q = None
                break
            qn, at_edge = _stage(knot_rows, B, z, np.ones(n), near, (q - tr, q + tr),
                                 zl, zh, mc, mf, ratio, imp, K, r=r, trust=tr, xc=xc, mult=mult)
            rounds += 1
            if qn is None:                                   # the band was too tight: solve it whole
                q = None
                break
            q = qn
            if not at_edge:
                break
        else:
            q = None
    else:
        q = None
    if q is None:
        q, _ = _stage(knot_rows, B, z, np.ones(n), None, None, zl, zh, mc, mf, ratio, imp, K, xc=xc, mult=mult)
        rounds += 1
    return q, rounds
