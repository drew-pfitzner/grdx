"""GRDX — native Mac window (pywebview). Run: .venv/bin/python app.py"""
from __future__ import annotations

import json
import math
import os
import time
import sys
from datetime import datetime
from pathlib import Path

if getattr(sys, "frozen", False):          # packed app: numba's compiled cache lives outside the bundle
    if sys.platform == "win32":
        _cache = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "GRDX/numba"
    else:
        _cache = Path.home() / "Library/Caches/GRDX/numba"
    os.environ.setdefault("NUMBA_CACHE_DIR", str(_cache))


def _open_path(p):
    """Open a file or folder with the system's own app (Finder / Explorer / the PDF viewer)."""
    if sys.platform == "win32":
        os.startfile(str(p))
    else:
        import subprocess
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(p)])

import numpy as np
import webview

from grdx import project
from grdx.readers import read_any, read_ezigrade
from grdx.sections import Sections, area_m2
from grdx.surface import Surface, make_grid, plane_fit, survey_grid, tin_view
from grdx.water import Water
from grdx import design as plane
from grdx.lpgrid import NoAnswer
from grdx import whynot
from grdx import drain
from grdx import channel
from grdx import workflow
from grdx import pondfix
from grdx import report
from grdx import export
from grdx import prefs
from grdx import profile as prof
from grdx.surface import inside, on_survey
from grdx import blend
from grdx import inflow
from grdx import fieldcheck
from grdx import contour

UI = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "ui" / "app.html"
READABLE = (".path", ".ezigrade", ".cdsdat")


def _err(e):
    if isinstance(e, NoAnswer):                     # a plain answer, not a crash
        return {"ok": False, "msg": str(e)}
    return {"ok": False, "msg": f"{type(e).__name__}: {e}"}


def _pack(pts):
    """Send points as short flat lists, relative to the south-west corner (keeps JSON small)."""
    e0, n0 = float(pts.e.min()), float(pts.n.min())
    return {"ok": True, "summary": pts.summary(), "origin": [e0, n0],
            "x": [round(v, 2) for v in (pts.e - e0).tolist()],
            "y": [round(v, 2) for v in (pts.n - n0).tolist()],
            "z": [round(v, 3) for v in pts.z.tolist()]}


class Api:
    """Sections live in the open project only. Every change goes through Sections → the event log."""
    def __init__(self):
        self.dir = None
        self.surf = None
        self.secs = None

    # ---------- One cache for everything worked out from the job: kept until the next event ----------
    def _ev(self) -> int:
        """Events in the log so far: the key every per-event cache starts with."""
        return self.secs.log.count() if self.secs else 0

    def _hit(self, name, key):
        """The kept result for `name` if it was made with this key (key[0] = event count), else None."""
        c = self.__dict__.get("_cache", {}).get(name)
        return c[1] if c and c[0] == key else None

    def _keep(self, name, key, out):
        self.__dict__.setdefault("_cache", {})[name] = (key, out)
        return out

    def _open_project(self, name):
        d = project.PROJECTS / name
        if not (d / "survey/points.csv").exists():
            if name != "WPN" or not (project.SURVEY_DIR / "WPN Survey.path").exists():   # Drew's dev setup only
                raise FileNotFoundError(f"No project called {name}")
            project.create(name, project.SURVEY_DIR / "WPN Survey.path", root=project.PROJECTS)
        pts = project.load_points(d)
        self.dir, self.surf, self.secs = d, Surface(pts), Sections(d)
        self._cache, self._relief = {}, None
        self.pts = pts
        return pts

    def sections(self):
        """Current sections with area, main-slope bearing and natural fall."""
        if not self.secs:
            return {"ok": True, "project": None, "sections": [], "ezigrade": []}
        out = []
        allsec = self.secs.all()
        ov = self._overlaps()
        fps = {k: workflow.fingerprint(v.get("design")) for k, v in allsec.items() if v.get("locked")}
        for s in allsec.values():
            f = plane_fit(self.surf, s["coords"])
            hs = ((s.get("design") or {}).get("work") or {}).get("hinge", [])
            # a hinge is out of date when the section it joined to was unlocked or changed since
            s = {**s, "hinge_stale": any(fps.get(h["id"]) != h["fp"] for h in hs)}
            o = ov.get(s["id"]) or {}
            out.append({**s, "ha": round(area_m2(s["coords"]) / 1e4, 2), **f,
                        "overlaps": o.get("pairs", []), "overlap_lost": o.get("lost")})
        ez = [f.name for f in sorted(project.SURVEY_DIR.glob("*.ezigrade"))] if project.SURVEY_DIR.exists() else []
        return {"ok": True, "project": self.dir.name, "sections": out, "ezigrade": ez, "totals": workflow.totals(out, blends=self._blend_stats()),
                "events": self._ev(), "job": {**self.secs.ratio_mix(allsec), "tol_cm": self.secs.tolerance_cm()}}

    def _overlaps(self):
        """{section id: {"pairs": [{id, name, m2}], "lost": {...} | None}}. Where two sections overlap, the
        later one wins in the export (see _ground); "lost" is the designed ground of this section a later
        designed section covers, so the totals count it once. Cached per event."""
        key = (self._ev(),)
        if (hit := self._hit("ovl", key)) is not None:
            return hit
        from shapely.geometry import Polygon
        secs = list(self.secs.all().values())
        polys = []
        for s in secs:
            p = Polygon(s["coords"])
            polys.append(p if p.is_valid else p.buffer(0))
        out = {s["id"]: {"pairs": [], "lost": None} for s in secs}
        for i, a in enumerate(secs):
            for j in range(i + 1, len(secs)):
                b = secs[j]
                if not polys[i].intersects(polys[j]):
                    continue
                m2 = polys[i].intersection(polys[j]).area
                if m2 < 1.0:
                    continue
                out[a["id"]]["pairs"].append({"id": b["id"], "name": b["name"], "m2": round(m2)})
                out[b["id"]]["pairs"].append({"id": a["id"], "name": a["name"], "m2": round(m2)})
        lay = {L["id"]: L for L in self._layers()}
        order = [s["id"] for s in secs if s["id"] in lay]
        for k, sid in enumerate(order):
            later = [lay[o] for o in order[k + 1:] if any(p["id"] == o for p in out[sid]["pairs"])]
            if not later:
                continue
            L = lay[sid]
            g, d = L["g"], L["d"]
            m = g.mask.copy()
            cov = np.zeros(m.shape, bool)
            by = []
            for W in later:
                c = inside(W["coords"], g.e, g.n) & m
                if c.any():
                    cov |= c
                    by.append(W)
            if not cov.any():
                continue
            a = g.spacing ** 2
            dz = (g.z - d)[cov]
            out[sid]["lost"] = {"m2": float(cov.sum() * a), "cut_m3": round(float(np.maximum(dz, 0).sum() * a)),
                                "fill_m3": round(float(np.maximum(-dz, 0).sum() * a)),
                                "by": [W["name"] for W in by], "by_id": [W["id"] for W in by]}
        return self._keep("ovl", key, out)

    def trim_section(self, sid):
        """Cut this outline back by every section it overlaps (one outline change; the design goes out of date)."""
        def run():
            from shapely.geometry import Polygon
            from shapely.ops import unary_union
            secs = self.secs.all()
            me = secs[sid]
            p = Polygon(me["coords"]).buffer(0)
            others = [Polygon(secs[o["id"]]["coords"]).buffer(0) for o in self._overlaps()[sid]["pairs"]]
            if not others:
                raise RuntimeError(f"{me['name']} overlaps nothing")
            left = p.difference(unary_union(others))
            parts = list(getattr(left, "geoms", [left]))
            parts = [q for q in parts if q.geom_type == "Polygon" and q.area > 1.0]
            if not parts:
                raise RuntimeError(f"Nothing of {me['name']} would be left")
            big = max(parts, key=lambda q: q.area).simplify(0.05)
            coords = [[round(x, 3), round(y, 3)] for x, y in list(big.exterior.coords)[:-1]]
            self.secs.edit(sid, coords)
            return {"m2": round(p.area - big.area), "dropped": len(parts) - 1}
        return self._do(run)

    def _blend_stats(self):
        """{section id: blend stats} for the paddock totals (cached per event with the bands)."""
        try:
            return {k: v["stats"] for k, v in self._bands().items() if v}
        except Exception:
            return {}

    def _do(self, fn, *a):
        try:
            if not self.secs:
                raise RuntimeError("Open a project first")
            r = fn(*a)
            out = self.sections()
            out["result"] = r
            return out
        except Exception as e:
            return _err(e)

    def add_section(self, coords, name=None):
        return self._do(self.secs and self.secs.add, coords, name)

    def edit_section(self, sid, coords):
        return self._do(self.secs and self.secs.edit, sid, coords)

    def set_job_ratio(self, ratio):
        """The job's cut : fill (an event). Sections keep their own until "Use job ratio"."""
        return self._do(self.secs and self.secs.set_job_ratio, ratio)

    def set_tolerance(self, cm):
        """F3: Build within ± cm, for the field check (an event)."""
        return self._do(self.secs and self.secs.set_tolerance, cm)

    def field_check(self, sid):
        """F3: risky flats and ponds that could form when this section's saved design is built ± the
        tolerance. Cells on the section grid, like water(). Cached per event."""
        try:
            tol = self.secs.tolerance_cm()
            key = (self._ev(), sid, tol)
            if (hit := self._hit("fchk", key)) is not None:
                return hit
            t = time.time()
            L = next((L for L in self._layers() if L["id"] == sid), None)
            if L is None:
                return {"ok": True, "sid": sid, "none": True, "tol_cm": tol}
            g = L["g"]
            r = fieldcheck.check(L["d"], g.mask, g.spacing, tol / 100)
            xy = lambda i, j: [round(float(g.e[i, j] - self.surf.e0), 2), round(float(g.n[i, j] - self.surf.n0), 2)]
            out = {"ok": True, "sid": sid, "tol_cm": tol, "key": f"{key[0]}:{sid}:{tol}",
                   "origin": xy(0, 0), "bearing": g.bearing, "spacing": g.spacing, "nu": g.nu, "nv": g.nv,
                   "risky": np.flatnonzero(r["risky"].ravel()).tolist(), "pond": np.flatnonzero(r["pond"].ravel()).tolist(),
                   **{k: round(r[k], 2) for k in ("risky_ha", "pond_ha", "ha")}, "ponds": r["ponds"],
                   "pond_m3": round(r["pond_m3"]), "ms": round((time.time() - t) * 1000)}
            return self._keep("fchk", key, out)
        except Exception as e:
            return _err(e)

    def preflight(self):
        """F5, before export: the field check of every designed section, and the volumes counted on a 1 m
        sample of the export TIN (inside the designed outlines) against the grid's own figures. Cached per event."""
        try:
            key = (self._ev(), self.secs.tolerance_cm())
            if (hit := self._hit("pre", key)) is not None:
                return hit
            t = time.time()
            risky = []
            for L in self._layers():
                r = self.field_check(L["id"])
                if r.get("ok") and not r.get("none") and (r["risky_ha"] >= 0.01 or r["ponds"]):
                    risky.append({"id": L["id"], "name": L["name"], "risky_ha": r["risky_ha"], "ponds": r["ponds"]})
            vol = None
            secs = [s for s in self.sections()["sections"] if s.get("design") and not s["design"].get("stale")]
            if secs:
                from scipy.interpolate import LinearNDInterpolator
                job = self._job_surface()[0]
                pts = np.column_stack([job["e"], job["n"]])
                f = LinearNDInterpolator(pts - pts.mean(0), job["z"] - job["design"])
                e0, n0 = np.min([np.min(s["coords"], 0) for s in secs], 0)
                e1, n1 = np.max([np.max(s["coords"], 0) for s in secs], 0)
                E, N = np.meshgrid(np.arange(e0, e1, 1.0) + 0.5, np.arange(n0, n1, 1.0) + 0.5)
                E, N = E.ravel(), N.ravel()
                k = np.zeros(E.size, bool)
                for s in secs:
                    k |= inside(s["coords"], E, N)
                dz = np.nan_to_num(f(np.column_stack([E[k], N[k]]) - pts.mean(0)))
                grid_cut = sum(s["design"]["stats"]["cut_m3"] - ((s.get("overlap_lost") or {}).get("cut_m3") or 0) for s in secs)
                grid_fill = sum(s["design"]["stats"]["fill_m3"] - ((s.get("overlap_lost") or {}).get("fill_m3") or 0) for s in secs)
                vol = {"cut_m3": round(float(np.maximum(dz, 0).sum())), "fill_m3": round(float(np.maximum(-dz, 0).sum())),
                       "grid_cut_m3": grid_cut, "grid_fill_m3": grid_fill, "ha": round(float(k.sum()) / 1e4, 2)}
            out = {"ok": True, "risky": risky, "tol_cm": key[1], "volumes": vol, "ms": round((time.time() - t) * 1000)}
            return self._keep("pre", key, out)
        except Exception as e:
            return _err(e)

    def use_job_ratio(self):
        """Sections on another ratio take the job's and go out of date (one event each; nothing re-solved)."""
        return self._do(self.secs and self.secs.use_job_ratio)

    def rename_section(self, sid, name):
        return self._do(self.secs and self.secs.rename, sid, name)

    def delete_section(self, sid):
        return self._do(self.secs and self.secs.delete, sid)

    def import_fields(self, fname):
        def run():
            f = read_ezigrade(project.SURVEY_DIR / fname).fields
            stem = Path(fname).stem
            named = {(k if not k.startswith("field") else f"{stem} {int(k[5:]) + 1}"): v for k, v in f.items()}
            return self.secs.import_fields(named, fname)
        return self._do(run)

    def grid(self, sid, spacing=5.0):
        """Cell centres (relative to the map origin), natural heights and stats for one section."""
        try:
            s = self.secs.all()[sid]
            g = make_grid(self.surf, s["coords"], spacing=float(spacing))
            m = g.mask
            return {"ok": True, "bearing": g.bearing, "spacing": g.spacing, "cells": g.cells,
                    "edge": int(g.edge.sum()), "ha": round(g.area_m2 / 1e4, 2),
                    "z_min": float(g.z[m].min()), "z_max": float(g.z[m].max()),
                    "x": [round(v, 2) for v in (g.e[m] - self.surf.e0).tolist()],
                    "y": [round(v, 2) for v in (g.n[m] - self.surf.n0).tolist()],
                    "z": [round(v, 3) for v in g.z[m].tolist()],
                    "flag": g.edge[m].astype(int).tolist()}
        except Exception as e:
            return _err(e)

    def design(self, sid, settings=None, commit=False):
        """Solve a plane design. commit=False is a live preview (nothing saved); commit=True logs it as
        an event and writes results/<id>.npz. Sends cut/fill (+ = cut) for every cell in the section."""
        try:
            s = self.secs.all()[sid]
            saved = s.get("design")
            if not settings and saved and not saved.get("stale") and not commit:
                rec, (g, d) = saved, plane.rebuild(self.surf, s["coords"], saved)   # as saved, reset areas kept
            else:
                if s.get("locked"):
                    raise ValueError(f"{s['name']} is locked. Unlock it to change it.")
                st = self._exit_drain(s, settings or saved or {})
                if not commit and settings:
                    st = {**st, "_quick": True}             # S2: a drag preview balances in one solve
                rec, g, d = self._solve(s, st)
                if st.get("exit_drain"):
                    rec["exit_drain"] = st["exit_drain"]
                    rec["shape_drain"] = "_floor" in st
                    if rec.get("drain_floor"):
                        rec["drain_floor"]["stats"] = self._floor_stats(s, rec["drain_floor"], g, d)
                if "blend" in st:
                    rec["blend"] = blend.clean(st["blend"])
                w = st.get("_work")
                if w and rec["method"] not in ("lp", "drain") and (w["hinge"] or w["features"]):
                    rec["notes"] = ["Locked neighbours and features only shape Variable and Drain designs. "
                                    "A plane can't bend to fit them."]
            if commit:
                self.secs.set_design(sid, rec, g, d)
            return self._cf(rec, g, d, commit, sid=sid, coords=s["coords"])
        except Exception as e:
            return _err(e)

    def _solve(self, s, st):
        """Solve, with the section's balance counting its edge blend (plan 3, step 16):
        section + blend cut = ratio × (section + blend fill), import on top.
        The blend hangs off the design's edge: its dirt is about each edge cell's cut or fill times the
        band area leaning on it. So each cell counts (1 + its share) in the solver's balance (linear, one
        solve). Then the real band is worked out; what the shares missed (a band widened by the lean cap,
        overlaps) goes back in as an import, with shares from the real band, and it solves again: stop
        within max(2 m³, 0.5 %), at most 3 solves. A Variable or Drain design on a fine grid gets the band's
        widths from a quick 20 m pass first. st["blend_bal"] False = the old way."""
        b = blend.settings(st)
        quick = bool(st.get("_quick"))                 # S2: a drag preview
        st = {k: v for k, v in st.items() if k not in ("_blend_m3", "_blend_w", "_quick")}
        if isinstance(st.get("blend_bal"), dict):      # a saved design (Re-solve) keeps {"on": …}: off stays off
            st["blend_bal"] = st["blend_bal"].get("on") is not False
        if not b or st.get("blend_bal", True) is False:
            rec, g, d = plane.solve(self.surf, s["coords"], st)
            if b:
                rec["blend_bal"] = {"on": False}
            return rec, g, d
        t0 = time.perf_counter()
        ratio, imp = float(st.get("ratio") or 1.4), float(st.get("import_m3") or 0)
        nat = self._ground("natural")
        others = [L for L in self._layers() if L["id"] != s["id"]]
        surv = lambda e, n: on_survey(self.surf, e, n)
        brg = st.get("bearing")
        if st.get("auto_bearing") or brg in (None, ""):
            brg = plane_fit(self.surf, s["coords"])["bearing"]
        fields, polys = [L["field"] for L in others if L["field"]], [L["coords"] for L in others]

        lp = st.get("method") in ("lp", "drain")
        tol = lambda sc, c: max(2.0, 0.005 * (sc["cut_m3"] + c))    # 2 m³ floor: a 0.3 ha section balances too

        def measure(rec, g, d):
            """The real band of this design: (how far out of balance, band cut, band fill, its field)."""
            f = blend.Field(s["coords"], channel.grid_sampler(g, d), nat, b)
            bd = blend.band(g, f, fields + [f], polys, surv)
            a = g.spacing ** 2
            c, fi = float(np.maximum(bd["dz"], 0).sum() * a), float(np.maximum(-bd["dz"], 0).sum() * a)
            sc = rec["stats"]
            return sc["cut_m3"] + c - ratio * (sc["fill_m3"] + fi) + imp, c, fi, f

        def nudge(rec, g, d, off, w):
            """A Variable design a little out: lift it all by a few mm, not another solve. A level shift keeps
            every grade, and the drain rules with it. Up to 1 cm; None if it needs more or doesn't settle."""
            dz = (g.z - d)[g.mask]
            per_m = g.spacing ** 2 * float(((1 + w) * np.where(dz > 0, 1.0, ratio)).sum())  # m³ per m of lift
            lift, best = 0.0, None
            for _ in range(3):
                lift += off / per_m
                if abs(lift) > 0.01:
                    return None
                d2 = d + lift
                r2 = {**rec, "stats": plane.stats(g, d2, ratio)}
                off, c, fi, f = measure(r2, g, d2)
                best = (off, r2, g, d2, c, fi, f)
                if abs(off) <= tol(r2["stats"], c):
                    r2["lift_mm"] = round(lift * 1000, 2)
                    return best
            return None

        def run(st, like, most, last_lift=False):
            """Solve with shares (widths from `like`), correct, solve again… Returns (best, solves)."""
            g0 = make_grid(self.surf, s["coords"], spacing=float(st.get("spacing") or 5), bearing=float(brg) % 360)
            w, x, n, best = blend.edge_share(g0, s["coords"], nat, b, fields, polys, surv, like), 0.0, 0, None
            while True:
                rec, g, d = plane.solve(self.surf, s["coords"], {**st, "_blend_w": w, "_blend_m3": x})
                n += 1
                off, c, fi, f = measure(rec, g, d)
                if best is None or abs(off) < abs(best[0]):
                    best = (off, rec, g, d, c, fi, f)
                if last_lift and n >= most and lp and abs(off) > tol(rec["stats"], c) and g.mask.shape == g0.mask.shape:
                    return nudge(rec, g, d, off, w) or best, n
                if abs(off) <= tol(rec["stats"], c) or n >= most or g.mask.shape != g0.mask.shape:
                    return best, n
                if lp and g.mask.shape == g0.mask.shape:
                    nb = nudge(rec, g, d, off, w)
                    if nb:
                        return nb, n
                # what the shares say the band does at this design, against what it really does
                w = blend.edge_share(g0, s["coords"], nat, b, fields, polys, surv, f)
                dz = (g.z - d)[g.mask]
                x = c - ratio * fi - float((w * (np.maximum(dz, 0) - ratio * np.maximum(-dz, 0))).sum() * g.spacing ** 2)

        like = next((L["field"] for L in self._layers() if L["id"] == s["id"] and L["field"]), None)  # saved design
        rounds = 0
        quick = quick and lp
        if quick:                      # a drag preview: one solve on the saved design's band shares, then a lift
            best, n = run(st, like, 1, last_lift=True)
            rounds = n
        elif lp and float(st.get("spacing") or 5) < 20:
            try:                       # a quick 20 m pass first: the band's real widths (the lean cap widens it)
                (*_, like), rounds = run({**st, "spacing": 20.0}, like, 1)
            except Exception:
                pass
        if not quick:
            best, n = run(st, like, 3)
            rounds += n
        off, rec, g, d, c, fi, _ = best
        sc = rec["stats"]
        tc, tf = sc["cut_m3"] + c, sc["fill_m3"] + fi
        rec["blend_bal"] = {"on": True, "rounds": rounds, "s": round(time.perf_counter() - t0, 2),
                            "cut_m3": round(tc), "fill_m3": round(tf), "ratio": round(tc / tf, 3) if tf else None,
                            "off_m3": round(off), **({"lift_mm": rec.pop("lift_mm")} if "lift_mm" in rec else {})}
        return rec, g, d

    def set_blend(self, sid, b, commit=False, bal=None):
        """Change only the edge blend of a saved design (step 10). commit = one event.
        bal (step 16): balance with the blend (None = as saved). When the balance counts the blend, a new
        blend moves the balance, so it re-solves (as one design event). Otherwise the heights don't change."""
        try:
            s = self.secs.all()[sid]
            saved = s.get("design")
            if not saved:
                raise ValueError("Solve the section first, then set its blend")
            was = (saved.get("blend_bal") or {}).get("on")
            bal = (was is not False) if bal is None else bool(bal)
            if saved.get("stale"):                   # outline moved since: the new blend re-solves it
                return self.design(sid, {**saved, "blend": blend.clean(b), "blend_bal": bal}, commit)
            if (bal or was) and not saved.get("resets") and not s.get("locked"):
                return self.design(sid, {**saved, "blend": blend.clean(b), "blend_bal": bal}, commit)
            rec = {**saved, "blend": blend.clean(b)}
            if blend.settings(rec):
                rec["blend_bal"] = {"on": False}
            g, d = plane.rebuild(self.surf, s["coords"], rec)
            if commit:
                bb = rec["blend"]
                txt = (f"Blend on {s['name']}: {bb['dist']:g} m" + (f", max {bb['max_pct']:g} %" if bb["max_pct"] else "")
                       if bb["dist"] > 0 else f"Blend off on {s['name']}")
                self.secs.set_blend(sid, rec, txt)
            return self._cf(rec, g, d, commit, sid=sid, coords=s["coords"])
        except Exception as e:
            return _err(e)

    def _exit_drain(self, s, settings):
        """A drawn drain as the exit line (6c): its points become the section's exits.
        Also hands the solver the locked neighbours to hinge on and the features (step 7) as `_work`."""
        st = {k: v for k, v in dict(settings).items() if k != "_work"}
        st["_work"] = self._work(s)
        if st.get("method") == "drain" and st.get("exit_drain"):
            dr = self.secs.drains().get(st["exit_drain"])
            if not dr:
                raise ValueError(f"No drain {st['exit_drain']}")
            st["exits"] = channel.as_exits(dr, s["coords"], float(st.get("knot") or 20))
            if st.get("shape_drain", True) is not False:         # 12b: its floor is solved with the section
                base = self._ground(dr.get("on", "design"), skip=s["id"])
                st["_floor"] = channel.floor_spec(dr, base, float(st.get("spacing") or 5))
        if st.get("method") == "drain" and st.get("inflow") is not False:
            st["_work"]["inflow"] = self._arrivals(s, float(st.get("spacing") or 5))
        return st

    def _floor_stats(self, s, fl, g, d):
        """The drain's own report with the floor the section solve gave it (12b), cut into the finished
        ground with this design in place."""
        dr = {**self.secs.drains()[fl["id"]], "invert": {"ch": fl["ch"], "z": fl["z"]}}
        base, smp = self._ground(dr.get("on", "design"), skip=s["id"]), channel.grid_sampler(g, d)
        if dr.get("on", "design") == "design":
            def ground(e, n):
                z = base(e, n)
                k = inside(s["coords"], e, n)
                if k.any():
                    z[k] = smp(np.asarray(e)[k], np.asarray(n)[k])
                return z
        else:
            ground = base
        return channel.report(dr, channel.sections(dr, ground))

    def _arrivals(self, s, spacing):
        """Water that runs into this section from outside (step 11), on the finished ground without it:
        the other sections as they stand now, their blends, the drains. Cached until the next event."""
        key = (self._ev(), s["id"], spacing, tuple(map(tuple, s["coords"])))
        if (hit := self._hit("arr", key)) is None:
            ground, drs = self._ground("design", skip=s["id"]), self._finished()[2]

            def outside(e, n):
                z = ground(e, n)
                for rec, xs in drs:
                    z = channel.burn(rec, xs, e, n, z)
                return z
            hit = self._keep("arr", key, inflow.arrivals(self.surf, s["coords"], outside, spacing))
        return hit

    def _work(self, s):
        """Locked neighbours near this section (with a sampler of their design) and every feature."""
        e, n = np.asarray(s["coords"], float).T
        box = (e.min() - 20, e.max() + 20, n.min() - 20, n.max() + 20)
        hinge = []
        cache = self.__dict__.setdefault("_samplers", {})
        for o in self.secs.all().values():
            rec = o.get("design")
            if o["id"] == s["id"] or not o.get("locked") or not rec or rec.get("stale"):
                continue
            oe, on = np.asarray(o["coords"], float).T
            if oe.max() < box[0] or oe.min() > box[1] or on.max() < box[2] or on.min() > box[3]:
                continue
            fp = workflow.fingerprint(rec)
            if (o["id"], fp) not in cache:
                cache[(o["id"], fp)] = channel.grid_sampler(*plane.rebuild(self.surf, o["coords"], rec))
            hinge.append({"id": o["id"], "name": o["name"], "fp": fp, "coords": o["coords"], "sampler": cache[(o["id"], fp)]})
        return {"hinge": hinge, "features": list(self.secs.features().values())}

    # ---------- Section workflow (step 7) ----------
    def lock(self, sid, locked=True):
        return self._do(self.secs and self.secs.lock, sid, bool(locked))

    def features(self):
        try:
            rel = lambda c: [[round(a - self.surf.e0, 2), round(b - self.surf.n0, 2)] for a, b in c]
            return {"ok": True, "features": [{**f, "xy": rel(f["coords"])} for f in self.secs.features().values()]}
        except Exception as e:
            return _err(e)

    def add_feature(self, rec):
        try:
            fid = self.secs.add_feature(rec)
            return {**self.features(), "result": fid}
        except Exception as e:
            return _err(e)

    def set_feature(self, fid, data):
        try:
            self.secs.set_feature(fid, data)
            return self.features()
        except Exception as e:
            return _err(e)

    def delete_feature(self, fid):
        try:
            self.secs.delete_feature(fid)
            return self.features()
        except Exception as e:
            return _err(e)

    def whynot(self, sid, settings):
        """No design fits these settings: what to change (step 6b). Each fix carries the settings to apply.
        Nothing is logged; applying a fix is a normal design commit."""
        try:
            s = self.secs.all()[sid]
            r = whynot.explain(self.surf, s["coords"], self._exit_drain(s, settings))
            for f in r.get("fixes", []):
                st = f.pop("strip", None)
                if st:
                    f["strip"] = {"xy": [[round(e - self.surf.e0, 2), round(n - self.surf.n0, 2)] for e, n in st["en"]],
                                  "size": st["size"], "bearing": st["bearing"]}
                if "exits" in f["set"]:
                    f["exits_xy"] = [[round(x["e"] - self.surf.e0, 2), round(x["n"] - self.surf.n0, 2)] for x in f["set"]["exits"]]
            return {"ok": True, **r}
        except Exception as e:
            return _err(e)

    def _cf(self, rec, g, d, commit=False, sid=None, coords=None):
        """Cut/fill (+ = cut) for every cell, packed for the map. With the section (sid, coords) the edge
        blend's cells follow the section's (same lattice), and its stats come as `blend`."""
        m = g.mask
        idx = np.flatnonzero(m.ravel())
        # every design: does it pond? A drain design also says which cells can't reach an exit (step 6)
        if rec["method"] == "drain":
            chk = drain.check(g, d, rec["exits"], float(rec.get("knot") or 20), cells=True)
            chk["exits_xy"] = [] if rec.get("exit_drain") else \
                [[round(x["e"] - self.surf.e0, 2), round(x["n"] - self.surf.n0, 2)] for x in rec["exits"]]
        else:
            ponds = Water(d, m, g.spacing).ponds()[1]
            chk = {"ponds": len(ponds), "pond_m3": round(sum(p["volume_m3"] for p in ponds), 1)}
        x, y = (g.e[m] - self.surf.e0).tolist(), (g.n[m] - self.surf.n0).tolist()
        nat, dz = g.z[m].tolist(), (g.z - d)[m].tolist()
        bd = self._band(sid, coords, rec, g, d) if coords is not None else None
        if bd:
            x += (bd["e"] - self.surf.e0).tolist()
            y += (bd["n"] - self.surf.n0).tolist()
            dz += (-bd["tot"]).tolist()
            nat += self._ground("natural")(bd["e"], bd["n"]).tolist()
        patch = self._patch(sid, coords, g, d, bd) if coords is not None and sid else None
        return {"ok": True, "design": rec, "committed": bool(commit), "check": chk, "patch": patch,
                "origin": [round(float(g.e[0, 0] - self.surf.e0), 3), round(float(g.n[0, 0] - self.surf.n0), 3)],
                "nu": g.nu, "nv": g.nv, "spacing": g.spacing, "bearing": g.bearing, "idx": idx.tolist(),
                "x": [round(v, 2) for v in x], "y": [round(v, 2) for v in y],
                "nat": [round(v, 3) for v in nat], "dz": [round(v, 3) for v in dz],
                "blend": bd and bd["stats"], "events": self._ev()}

    def _patch(self, sid, coords, g, d, bd, margin=40.0, max_edge=80.0):
        """The section's design as triangles, joined to the ground round it (plan 3, step 13): its cells,
        points along its outline, its blend band and the survey points out to `margin` m past them, in one
        TIN. A step or shelf where design meets natural shows in the shading, like the natural map.
        val: mean finished height per triangle; dz: mean design − natural (+ fill)."""
        import base64
        b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()
        from scipy.spatial import cKDTree
        m = g.mask & np.isfinite(d)
        smp = channel.grid_sampler(g, d)
        oe, on_ = export.outline_points(coords, g.spacing / 2)
        E = [g.e[m], oe]
        N = [g.n[m], on_]
        Z = [d[m], smp(oe, on_)]
        if bd and len(bd["e"]):
            nb = self._ground("natural")(bd["e"], bd["n"])
            E.append(bd["e"]); N.append(bd["n"]); Z.append(nb + bd["tot"])
        ae, an = np.concatenate(E), np.concatenate(N)
        lo_e, hi_e, lo_n, hi_n = ae.min() - margin, ae.max() + margin, an.min() - margin, an.max() + margin
        pe, pn = self.pts.e, self.pts.n
        k = (pe > lo_e) & (pe < hi_e) & (pn > lo_n) & (pn < hi_n)
        se, sn = pe[k], pn[k]
        keep = ~inside(coords, se, sn)
        if bd and len(bd["e"]):
            dist, _ = cKDTree(np.column_stack([bd["e"], bd["n"]])).query(np.column_stack([se, sn]))
            keep &= dist > 0.75 * g.spacing
        se, sn = se[keep], sn[keep]
        E.append(se); N.append(sn); Z.append(self._ground("design", skip=sid)(se, sn))
        e, n, z = np.concatenate(E), np.concatenate(N), np.concatenate(Z)
        ok = np.isfinite(z)
        e, n, z = e[ok], n[ok], z[ok]
        t = export.tin(e, n, max_edge)
        if not len(t):
            return None
        if getattr(self, "_relief", None) is None:
            self.relief("natural")
        k = self._relief["k"] if getattr(self, "_relief", None) else None
        tv = tin_view(e, n, z, t, k=k)
        dz = (z - self._ground("natural")(e, n))[t].mean(axis=1)
        out = self._pack_tin(e - self.surf.e0, n - self.surf.n0, t, tv["mean"], tv["shade"], b64)
        out["dz"] = b64(np.asarray(dz, "<f4"))
        return out

    # ---------- Timeline (step 4b). Every call adds an event; nothing is overwritten. ----------
    def timeline(self):
        try:
            return {"ok": True, **self.secs.timeline()}
        except Exception as e:
            return _err(e)

    def ghost(self, seq, sid=None):
        """The job as it was after event `seq`: outlines + design stats, and the cut/fill grid of `sid`."""
        try:
            st = self.secs.state_at(seq)
            out = {"ok": True, "seq": int(seq), "sections": [
                {"id": k, "name": v["name"], "coords": v["coords"], "ha": round(area_m2(v["coords"]) / 1e4, 2),
                 "design": v.get("design")} for k, v in st.items()]}
            v = st.get(sid) if sid else None
            if v and v.get("design"):
                g, d = plane.rebuild(self.surf, v["coords"], v["design"])
                out["cf"] = self._cf(v["design"], g, d)
            return out
        except Exception as e:
            return _err(e)

    def restore_section(self, sid, seq):
        return self._do(self.secs and self.secs.restore_section, sid, seq)

    def restore_job(self, seq):
        return self._do(self.secs and self.secs.restore_job, seq)

    def undo(self):
        return self._do(self.secs and self.secs.undo)

    def redo(self):
        return self._do(self.secs and self.secs.redo)

    def bookmark(self, seq, name):
        return self._do(self.secs and self.secs.bookmark, seq, name)

    def reset_natural(self, sid, area=None):
        """area=None: whole section. Else {"poly": [[E,N],…]} or {"line": [[E,N],…], "r": m}."""
        def run():
            s = self.secs.all()[sid]
            if not area:
                self.secs.reset_design(sid, None, f"Reset {s['name']} to natural")
                (self.dir / "results" / f"{sid}.npz").unlink(missing_ok=True)
                return None
            if not s.get("design"):
                raise ValueError("No design here yet: it's already natural")
            rec, g, d = plane.with_reset(self.surf, s["coords"], s["design"], area)
            how = "brushed" if "line" in area else "drawn"
            self.secs.reset_design(sid, rec, f"Reset a {how} area of {s['name']} to natural · cut "
                                   f"{rec['stats']['cut_m3']:,} / fill {rec['stats']['fill_m3']:,} m³")
            return rec["stats"]
        return self._do(run)

    def water(self, scope="survey", spacing=5.0, min_depth=0.02, min_catch_ha=0.5, on="natural"):
        """Flow lines and ponds for the whole survey or one section (scope = section id), on natural
        or on the finished ground (on = design: sections and drains in)."""
        try:
            sp = float(spacing)
            if scope == "survey":
                g = survey_grid(self.surf, sp)
            else:
                g = make_grid(self.surf, self.secs.all()[scope]["coords"], spacing=sp)
            if on == "design" and self.secs:
                fin, _, drs, _ = self._finished()
                g.z[g.mask] = fin(g.e[g.mask], g.n[g.mask])
                channel.carve(g, drs)           # a drain narrower than a cell still lets the water out
            skipped = self._finished()[3] if on == "design" and self.secs else []
            w = Water(g.z, g.mask, sp, min_depth=float(min_depth))
            lab, ponds = w.ponds()
            segs = w.lines(float(min_catch_ha) * 1e4)
            xy = lambda ij: [round(float(g.e[ij] - self.surf.e0), 2), round(float(g.n[ij] - self.surf.n0), 2)]
            for p in ponds:
                p["spill_xy"], p["deepest_xy"] = xy(p.pop("spill")), xy(p.pop("deepest"))
                for k in ("area_m2", "volume_m3"):
                    p[k] = round(p[k])
                p["max_depth"], p["level"] = round(p["max_depth"], 3), round(p["level"], 3)
            wet = np.flatnonzero(lab.ravel() > 0)
            return {"ok": True, "scope": scope, "on": on, "origin": xy((0, 0)), "bearing": g.bearing, "spacing": sp,
                    "nu": g.nu, "nv": g.nv, "cells": int(g.mask.sum()), "ha": round(g.mask.sum() * sp * sp / 1e4, 1),
                    "wet": wet.tolist(), "depth": [round(float(v), 3) for v in w.depth.ravel()[wet]],
                    "pid": lab.ravel()[wet].tolist(), "ponds": ponds, "skipped": skipped,
                    "from": [s[0] for s in segs], "to": [s[1] for s in segs], "acc": [round(s[2]) for s in segs]}
        except Exception as e:
            return _err(e)

    # ---------- Pond fix (step 7a). The preview is kept here; accept is one event. ----------
    def _rel(self, ring):
        return [[round(e - self.surf.e0, 2), round(n - self.surf.n0, 2)] for e, n in ring]

    def _pond_ground(self, on):
        """Pond fix on design: {ground: finished, avoid: designed sections, drains, base: drain fit ground}."""
        if on != "design":
            return {"base": self._ground("natural")}
        design, secs, drs, _ = self._finished()
        return {"ground": design, "avoid": [(s["name"], s["coords"]) for s in secs], "drains": drs,
                "base": self._ground("design")}

    def pond_fix(self, pond, to, way="suggest", mode="variable", limits=None, on="natural"):
        """pond, to = [E, N] (MGA). Suggest (drain cut first) or fit to my limits. Nothing is saved.
        on = design: the pond is one on the finished ground (sections and drains in)."""
        try:
            if not self.secs:
                raise RuntimeError("Open a project first")
            to = [float(v) for v in to]
            lim = {**pondfix.LIMITS, **(limits or {})}
            r = float(lim.get("grow_max") or 200) + 300
            box = [[to[0] - r, to[1] - r], [to[0] + r, to[1] - r], [to[0] + r, to[1] + r], [to[0] - r, to[1] + r]]
            # the exit is on a drawn drain: the drain cut may end below ground there
            into = False
            for d in self.secs.drains().values():
                _, de, dn, _ = channel.stations(d["path"], 2.0)
                into |= bool(np.hypot(de - to[0], dn - to[1]).min() < 5)
            res = pondfix.fix(self.surf, pond, to, way, mode, limits or {}, work=self._work({"id": None, "coords": box}),
                              into_drain=into, **self._pond_ground(on))
            self._pond = res
            return {"ok": True, **self._pond_view(res)}
        except Exception as e:
            return _err(e)

    def _pond_view(self, res):
        v = {k: res[k] for k in ("pond", "way", "mode", "limits", "fits", "how", "seconds", "on") if k in res}
        v["drain_try"] = res.get("drain_try", "")
        v["path_xy"] = self._rel(res["path"])
        v["pond_xy"] = self._rel([[res["pond"]["e"], res["pond"]["n"]]])[0]
        if res["how"] == "drain":
            dr = res["drain"]
            v["drain"] = {"report": dr["report"], **{k: self._rel(x) if k == "cut" else [self._rel(b) for b in x]
                                                       for k, x in channel.outline(dr["rec"], dr["xs"]).items()}}
        else:
            sec = res["section"]
            v["section"] = {"xy": self._rel(sec["coords"]), "stats": sec.get("stats"), "tried": sec["tried"],
                            "settings": sec["settings"]}
            if res.get("whynot"):
                v["whynot"] = self._fixes(res["whynot"])
        return v

    def _fixes(self, w):
        """Why-not fixes a pond fix can use: limits only (a moved exit = click a new exit)."""
        out = [{"text": f["text"], "set": f["set"]} for f in w.get("fixes", []) if "exits" not in f["set"]]
        return {"msg": w.get("msg", ""), "fixes": out}

    def pond_accept(self, name=None):
        """Save the previewed pond fix as one event: a drain, or a section with its design (solved at 5 m)."""
        try:
            res = getattr(self, "_pond", None)
            if not res or not res.get("fits"):
                raise ValueError("Nothing to accept. Run a pond fix first.")
            pid = res["pond"]["id"]
            if res["how"] == "drain":
                rec = res["drain"]["rec"]
                rec["name"] = name or f"Pond drain {len(self.secs.drains()) + 1}"
                rec["stats"] = res["drain"]["report"]
                did = self.secs.add_drain(rec)
                self._pond = None
                return {**self.sections(), "result": {"drain": did}}
            box = res["section"]["coords"]
            pg = self._pond_ground(res.get("on", "natural"))
            pg.pop("base")
            full = pondfix.solve_full(self.surf, res, work=self._work({"id": None, "coords": box}), **pg)
            if not full["fits"]:
                return {"ok": True, "fits": False, "tried": full["tried"], "xy": self._rel(full["coords"]),
                        "whynot": self._fixes(full.get("whynot") or {})}
            rec, st = full["rec"], full["rec"]["stats"]
            nm = name or f"Pond fix {len([s for s in self.secs.all().values() if s.get('source') == 'pond fix']) + 1}"
            more = full["ring_m"] - res["section"]["ring_m"]
            label = (f"Pond fix: {nm}, {st['ha']:.2f} ha, {res['mode']} · cut {st['cut_m3']:,} / fill {st['fill_m3']:,} m³"
                     + (f" (5 m solve needed {more:.0f} m more)" if more > 0 else ""))
            sid = self.secs.add_designed(full["coords"], nm, rec, full["grid"], full["design"], label)
            self._pond = None
            return {**self.sections(), "result": {"section": sid, "more_m": more}}
        except Exception as e:
            return _err(e)

    def pond_discard(self):
        self._pond = None
        return {"ok": True}

    # ---------- Drains (step 6c). Every saved change is an event; previews save nothing. ----------
    def _ground(self, on="design", skip=None):
        """Heights anywhere: natural, with each section's design over it when on = design, and each
        section's edge blend (step 10) easing back to natural outside it. skip: leave this section out."""
        def nat(e, n):
            z = self.surf.height(e, n)
            bad = np.isnan(z)
            if bad.any():
                z[bad] = self.surf.nearest(np.asarray(e)[bad], np.asarray(n)[bad])
            return z
        if on != "design":
            return nat
        layers = [L for L in self._layers() if L["id"] != skip]
        fields = [L["field"] for L in layers if L["field"]]

        def f(e, n):
            e, n = np.asarray(e, float), np.asarray(n, float)
            z = nat(e, n)
            free = np.ones(e.shape, bool)
            for L in layers:
                k = inside(L["coords"], e, n)
                if k.any():
                    z[k] = L["smp"](e[k], n[k])
                    free &= ~k
            if fields and free.any():
                z[free] += blend.offset(fields, e[free], n[free]).reshape(z[free].shape)
            return z
        return f

    def _layers(self):
        """Every designed (not out-of-date) section: grid, heights, sampler and blend. Cached per event."""
        key = self._ev()
        if (hit := self._hit("lay", key)) is not None:
            return hit
        nat = self._ground("natural")
        out = []
        for s in self.secs.all().values():
            rec = s.get("design")
            if rec and not rec.get("stale"):
                try:
                    g, d = plane.rebuild(self.surf, s["coords"], rec)
                    smp = channel.grid_sampler(g, d)
                    b = blend.settings(rec)
                    out.append({"id": s["id"], "name": s["name"], "coords": s["coords"], "rec": rec, "g": g, "d": d,
                                "smp": smp, "field": blend.Field(s["coords"], smp, nat, b) if b else None})
                except Exception:
                    pass
        self._keep("lay", key, out)
        return out

    def _band(self, sid, coords, rec, g, d):
        """The blend band of one section (saved or a preview), against the other designed sections."""
        b = blend.settings(rec)
        if not b or not self.secs:
            return None
        others = [L for L in self._layers() if L["id"] != sid]
        f = blend.Field(coords, channel.grid_sampler(g, d), self._ground("natural"), b)
        return blend.band(g, f, [L["field"] for L in others if L["field"]] + [f], [L["coords"] for L in others],
                          lambda e, n: on_survey(self.surf, e, n))

    def _bands(self):
        """{section id: band} for every designed section with a blend. Cached per event."""
        key = self._ev()
        if (hit := self._hit("bnd", key)) is not None:
            return hit
        out = {}
        for L in self._layers():
            if L["field"]:
                out[L["id"]] = self._band(L["id"], L["coords"], L["rec"], L["g"], L["d"])
        self._keep("bnd", key, out)
        return out

    def _drain_view(self, rec, xs, ratio=None):
        e0, n0 = self.surf.e0, self.surf.n0
        rel = lambda ring: [[round(a - e0, 2), round(b - n0, 2)] for a, b in ring]
        ol = channel.outline(rec, xs)
        step = max(1, len(xs["ch"]) // 600)
        touch = []
        for s in self.secs.all().values():
            k = inside(s["coords"], xs["e"], xs["n"])
            if k.any():
                touch.append(s["id"])
        return {"id": rec.get("id"), "name": rec["name"], "rec": {k: v for k, v in rec.items() if k != "invert"},
                "path_xy": rel(rec["path"]), "cut_xy": rel(ol["cut"]), "banks_xy": [rel(b) for b in ol["banks"]],
                "report": channel.report(rec, xs, ratio), "sections": touch,
                "stale": bool((rec.get("invert") or {}).get("stale")),
                "prof": {"ch": xs["ch"][::step].round(2).tolist(), "ground": xs["ground"][::step].round(3).tolist(),
                         "invert": xs["invert"][::step].round(3).tolist(),
                         "lt": xs["lt"][::step].round(2).tolist(), "rt": xs["rt"][::step].round(2).tolist()}}

    def _drain_solve(self, rec, refit):
        base = self._ground(rec.get("on", "design"))
        if refit or not (rec.get("invert") or {}).get("ch"):
            ch, z = channel.best_fit(rec, base)
            rec["invert"] = {"ch": ch.round(3).tolist(), "z": z.round(5).tolist()}
        return rec, channel.sections(rec, base)

    def drains(self):
        """Every drain with its report and map outline (from the saved invert)."""
        try:
            out = []
            for d in self.secs.drains().values():
                try:
                    rec, xs = self._drain_solve(dict(d), False)
                    out.append(self._drain_view(rec, xs))
                except Exception as e:
                    out.append({"id": d["id"], "name": d["name"], "path_xy": [[round(a - self.surf.e0, 2), round(b - self.surf.n0, 2)] for a, b in d["path"]],
                                "error": str(e), "rec": {k: v for k, v in d.items() if k != "invert"}})
            return {"ok": True, "drains": out, "events": self._ev()}
        except Exception as e:
            return _err(e)

    def add_drain(self, path, name=None):
        try:
            n = len(self.secs.drains()) + 1
            rec = channel.new(path, name or f"Drain {n}")
            rec, xs = self._drain_solve(rec, True)
            rec["stats"] = channel.report(rec, xs)
            did = self.secs.add_drain(rec)
            return {**self.drains(), "result": did}
        except Exception as e:
            return _err(e)

    def drain(self, did, changes=None, commit=False, refit=None):
        """Preview (commit=False) or save a change to a drain. changes = any of path, profile, shapes, on,
        spoil, name. refit None = best fit again when the path, profile or shape changed."""
        try:
            changes = dict(changes or {})
            if "path" in changes:
                changes["path"] = channel.clean_path(changes["path"])
            rec = {**self.secs.drains()[did], **changes}
            if refit is None:
                refit = bool({"path", "profile", "shapes", "on"} & set(changes)) or (rec.get("invert") or {}).get("stale", False)
            rec, xs = self._drain_solve(rec, refit)
            rep = channel.report(rec, xs)
            if commit:
                data = {**changes, "stats": rep}
                if refit:
                    data["invert"] = rec["invert"]
                what = ", ".join(sorted(k for k in changes if k != "name")) or "settings"
                label = (f"Renamed drain → {changes['name']}" if set(changes) == {"name"} else
                         f"Drain {rec['name']}: {what} · cut {rep['cut_m3']:,} / fill {rep['fill_m3']:,} m³")
                self.secs.set_drain(did, data, label)
            return {"ok": True, "committed": bool(commit), "view": self._drain_view({**rec, "id": did}, xs),
                    "events": self._ev()}
        except Exception as e:
            return _err(e)

    def drain_route(self, did, changes=None):
        """A new path between the drain's first and last points that cuts the least (preview only:
        the screen saves it through drain(..., {"path": …}, commit=True))."""
        try:
            rec = {**self.secs.drains()[did], **(changes or {})}
            path = channel.route(rec, self._ground(rec.get("on", "design")))
            cut = lambda r: channel.report(*self._drain_solve(dict(r), True))["cut_m3"]
            return {"ok": True, "path": path, "cut_m3": cut({**rec, "path": path}), "was_m3": cut(rec)}
        except Exception as e:
            return _err(e)

    def drain_cross(self, did, ch, changes=None):
        """One cross section at chainage ch: offsets, ground and design (trimmed to where it changes)."""
        try:
            rec = {**self.secs.drains()[did], **(changes or {})}
            rec, xs = self._drain_solve(rec, bool(changes and {"path", "profile", "shapes", "on"} & set(changes)))
            i = int(np.argmin(np.abs(xs["ch"] - float(ch))))
            o, G, D = xs["o"], xs["G"][i], xs["D"][i]
            ch_ = np.flatnonzero(np.abs(G - D) > 1e-4)
            a, b = (ch_[0], ch_[-1]) if len(ch_) else (len(o) // 2 - 8, len(o) // 2 + 8)
            pad = 12
            a, b = max(a - pad, 0), min(b + pad, len(o) - 1)
            return {"ok": True, "ch": round(float(xs["ch"][i]), 2), "o": o[a:b + 1].round(2).tolist(),
                    "ground": G[a:b + 1].round(3).tolist(), "design": D[a:b + 1].round(3).tolist(),
                    "invert": round(float(xs["invert"][i]), 3), "cut_m2": round(float(xs["cut_a"][i]), 2),
                    "fill_m2": round(float(xs["fill_a"][i]), 2)}
        except Exception as e:
            return _err(e)

    def delete_drain(self, did):
        try:
            self.secs.delete_drain(did)
            return self.drains()
        except Exception as e:
            return _err(e)

    def drain_csv(self, did):
        """Chainage table to <project>/drains/<id> <name>.csv (opens in Excel)."""
        try:
            rec, xs = self._drain_solve(dict(self.secs.drains()[did]), False)
            safe = "".join(c for c in rec["name"] if c.isalnum() or c in " -_").strip()
            p = channel.write_csv(xs, self.dir / "drains" / f"{did} {safe}.csv")
            return {"ok": True, "path": str(p), "rows": len(xs["ch"])}
        except Exception as e:
            return _err(e)

    # ---------- Job report (step 7b) ----------
    def report(self, skip=None):
        """The job table + totals, from the saved records (fast, for the live panel).
        skip: section / drain ids not counted in the totals (ticked off in the table)."""
        try:
            if not self.secs:
                raise RuntimeError("Open a project first")
            bl = {k: v["stats"] for k, v in self._bands().items() if v}
            return {"ok": True, **report.build(self.sections()["sections"], list(self.secs.drains().values()), self.dir.name, bl, skip or ())}
        except Exception as e:
            return _err(e)

    def _report_map(self, max_cells=400_000):
        """North-up grid over the whole job: design (sections + drains burned in), what was worked, flow."""
        secs = list(self.secs.all().values())
        drs = list(self.secs.drains().values())
        pts = [p for s in secs for p in s["coords"]] + [p for d in drs for p in d["path"]]
        if not pts:
            return None
        e, n = np.asarray(pts, float).T
        pad = max(40.0, 0.06 * max(np.ptp(e), np.ptp(n)))
        box = [[e.min() - pad, n.min() - pad], [e.max() + pad, n.min() - pad], [e.max() + pad, n.max() + pad], [e.min() - pad, n.max() + pad]]
        sp = max(5.0, float(np.ceil(np.sqrt((np.ptp(e) + 2 * pad) * (np.ptp(n) + 2 * pad) / max_cells))))
        from types import SimpleNamespace
        E, N = np.meshgrid(np.arange(box[0][0], box[1][0], sp) + sp / 2, np.arange(box[0][1], box[2][1], sp) + sp / 2)
        z = self.surf.height(E, N)                       # row 0 = south, column 0 = west
        bad = np.isnan(z)
        if bad.any():
            z[bad] = self.surf.nearest(E[bad], N[bad])
        g = SimpleNamespace(e=E, n=N, z=z, mask=np.ones(z.shape, bool), spacing=sp)
        d = self._ground("design")(g.e.ravel(), g.n.ravel()).reshape(g.z.shape)
        for dr in drs:
            try:
                rec, xs = self._drain_solve(dict(dr), False)
                d = channel.burn(rec, xs, g.e.ravel(), g.n.ravel(), d.ravel()).reshape(g.z.shape)
            except Exception:
                pass
        worked = np.abs(g.z - d) > 1e-4
        for s in secs:
            if s.get("design"):
                worked |= inside(s["coords"], g.e, g.n)
        w = Water(d, g.mask, sp)
        fe, fn = g.e.ravel(), g.n.ravel()
        flow = [(fe[a], fn[a], fe[b], fn[b], acc) for a, b, acc in w.lines(max(2e4, 0.002 * g.mask.size * sp * sp))]
        return report.map_layers(g, d, worked, flow)

    def report_save(self, kind="pdf", open_it=True, skip=None):
        """Write <project>/reports/<project> job <date>.pdf or .csv (same table)."""
        try:
            rep = self.report(skip)
            if not rep["ok"]:
                return rep
            rep["rows"] = [r for r in rep["rows"] if not r.get("out")]   # the file lists only what's counted
            stamp = rep["made"].replace(":", "")
            path = self.dir / "reports" / f"{self.dir.name} job {stamp}.{kind}"
            if kind == "csv":
                report.write_csv(rep, path)
            else:
                secs = list(self.secs.all().values())
                report.write_report_pdf(rep, self._report_map(), secs, list(self.secs.drains().values()), path)
            if open_it:
                try:
                    _open_path(path)
                except OSError:
                    pass
            return {"ok": True, "path": str(path), "rows": len(rep["rows"])}
        except Exception as e:
            return _err(e)

    # ---------- Step 8: export. .ezigrade is the one the controller reads; the rest are extras. ----------
    def _finished(self):
        """The finished ground: natural, each designed section over it, drains cut in.
        Cached until the next event. Returns (f(E, N) → z, designed sections, [(drain rec, xs)], skipped)."""
        key = self._ev()
        if (hit := self._hit("fin", key)) is not None:
            return hit
        secs = [s for s in self.secs.all().values() if s.get("design") and not s["design"].get("stale")]
        skipped = [s["name"] for s in self.secs.all().values() if s.get("design") and s["design"].get("stale")]
        drs = []
        for dr in self.secs.drains().values():
            try:
                drs.append(self._drain_solve(dict(dr), False))
            except Exception:
                skipped.append(dr["name"])
        ground = self._ground("design")

        def design(e, n):
            z = ground(e, n)
            for rec, xs in drs:
                z = channel.burn(rec, xs, e, n, z)
            return z
        out = (design, secs, drs, skipped)
        self._keep("fin", key, out)
        return out

    def _job_surface(self, max_edge=150.0):
        """Survey points + each designed section's grid cells + drain cross-section points, natural and
        design (sections over natural, drains burned in), triangulated like EziGrade."""
        design, secs, drs, skipped = self._finished()
        skipped = list(skipped)
        extra, cells = [], []
        for s in secs:
            g, d = plane.rebuild(self.surf, s["coords"], s["design"])
            extra.append((g.e[g.mask], g.n[g.mask]))
            extra.append(export.outline_points(s["coords"], g.spacing / 2))
            cells.append({"g": g, "d": d})
        for bd in self._bands().values():                # the edge blend: its cells carry the ramp to natural
            if bd is not None and len(bd["e"]):
                extra.append((bd["e"], bd["n"]))
        for rec, xs in drs:
            o = xs["o"]                                      # every 2nd sample across (0.5 m), every station
            changed = np.abs(xs["G"] - xs["D"]) > 1e-3
            sel = changed | np.roll(changed, 1, 1) | np.roll(changed, -1, 1)
            sel[:, [j for j in range(len(o)) if j % 2]] = False
            if sel.any():
                step = float({**channel.PROFILE, **rec.get("profile", {})}["step"])
                left = channel.stations(rec["path"], step)[3]
                ii, jj = np.nonzero(sel)
                extra.append((xs["e"][ii] + o[jj] * left[0][ii], xs["n"][ii] + o[jj] * left[1][ii]))
        nat = self._ground("natural")
        job = export.job_points(self.pts.e, self.pts.n, self.pts.z, extra, nat, design)
        job["tris"] = export.tin(job["e"], job["n"], max_edge)
        return job, secs, [r for r, _ in drs], cells, skipped

    def export(self, kinds=("ezigrade",), contour_step=0.25):
        """Write the chosen files to <project>/exports/. kinds: ezigrade, csv, landxml, kml, geojson.
        contour_step: m between the finished-ground contours in the KML (C1)."""
        try:
            if not self.secs:
                raise RuntimeError("Open a project first")
            import time
            t0 = time.perf_counter()
            job, secs, drs, cells, skipped = self._job_surface()
            if not secs and not drs:
                raise RuntimeError("Nothing designed yet: solve a section or add a drain first")
            stamp = datetime.now().strftime("%Y-%m-%d %H%M")
            base = self.dir / "exports" / f"{self.dir.name} design {stamp}"
            out = []
            for k in kinds:
                if k == "ezigrade":
                    out.append(export.write_ezigrade(base.with_suffix(".ezigrade"), job, [s["coords"] for s in secs]))
                elif k == "csv":
                    out.append(export.write_csv(base.with_suffix(".csv"), job))
                elif k == "landxml":
                    out.append(export.write_landxml(base.with_suffix(".xml"), job, self.dir.name))
                elif k == "geojson":
                    rows = {r["id"]: r for r in report.build(self.sections()["sections"], list(self.secs.drains().values()))["rows"] if r.get("id")}
                    out.append(export.write_geojson(base.with_suffix(".geojson"), secs, drs, rows))
                elif k == "kml":
                    cl = [{"e": c["g"].e[c["g"].mask], "n": c["g"].n[c["g"].mask],
                           "dz": (c["g"].z - c["d"])[c["g"].mask], "spacing": c["g"].spacing, "bearing": c["g"].bearing} for c in cells]
                    out.append(export.write_kml(base.with_suffix(".kml"), secs, drs, cl, self.dir.name,
                                                contours=self._kml_contours(float(contour_step or 0.25))))
                else:
                    raise ValueError(f"Unknown export {k}")
            return {"ok": True, "paths": [str(p) for p in out], "points": len(job["e"]), "triangles": len(job["tris"]),
                    "sections": len(secs), "drains": len(drs), "skipped": skipped,
                    "seconds": round(time.perf_counter() - t0, 2)}
        except Exception as e:
            return _err(e)

    # ---------- Step 9: profile tool, satellite frame, presets / saved defaults ----------
    def profile(self, path):
        """Natural vs design along a drawn line (MGA). Design = sections over natural, drains cut in."""
        try:
            if not self.surf:
                raise RuntimeError("Open a project first")
            nat = self._ground("natural")
            if not self.secs:
                return {"ok": True, **prof.profile(path, nat, nat)}
            ground, drs = self._ground("design"), []
            for dr in self.secs.drains().values():
                try:
                    drs.append(self._drain_solve(dict(dr), False))
                except Exception:
                    pass

            def design(e, n):
                z = ground(e, n)
                for rec, xs in drs:
                    z = channel.burn(rec, xs, e, n, z)
                return z
            return {"ok": True, **prof.profile(path, nat, design)}
        except Exception as e:
            return _err(e)

    def sat_frame(self, e_min, n_min, e_max, n_max, origin):
        try:
            return {"ok": True, **prof.sat_frame(e_min, n_min, e_max, n_max, origin)}
        except Exception as e:
            return _err(e)

    def prefs(self):
        return {"ok": True, **prefs.load(project.PREFS)}

    def preset_save(self, name, settings, as_default=False):
        try:
            return {"ok": True, **prefs.put_preset(project.PREFS, name, settings, as_default)}
        except Exception as e:
            return _err(e)

    def preset_delete(self, name):
        return {"ok": True, **prefs.drop_preset(project.PREFS, name)}

    def preset_default(self, name):
        try:
            return {"ok": True, **prefs.set_default(project.PREFS, name)}
        except Exception as e:
            return _err(e)

    def pref_flag(self, key, value):
        try:
            return {"ok": True, **prefs.set_flag(project.PREFS, key, value)}
        except Exception as e:
            return _err(e)

    def heights_at(self, pts):
        """Natural and finished heights at map points (x, y m from the survey's south-west corner), for the
        measure tool. Finished = every designed section and drain, the same ground the Design map shows.
        designs: how many sections + drains are in it (0 = finished is just natural)."""
        try:
            p = np.asarray(pts, float).reshape(-1, 2)
            e, n = p[:, 0] + self.surf.e0, p[:, 1] + self.surf.n0
            nat = self._ground("natural")(e, n)
            if not self.secs:
                return {"ok": True, "nat": nat.round(4).tolist(), "fin": nat.round(4).tolist(), "designs": 0}
            f, secs, drs, _ = self._finished()
            return {"ok": True, "nat": nat.round(4).tolist(), "fin": np.asarray(f(e, n), float).round(4).tolist(),
                    "designs": len(secs) + len(drs)}
        except Exception as e:
            return _err(e)

    def relief(self, view="natural", max_edge=80.0):
        """The map's surface as flat-shaded triangles (step 9c). view: natural (the survey's own TIN),
        design (the finished ground: the export TIN, survey + section design points + drains) or diff.
        x, y: float32 m from the survey's south-west corner (the dots' frame); tris: uint32 vertex triples;
        val: float32 per triangle (mean height, or mean design − natural for diff: + fill, − cut);
        shade: uint8 per triangle (100 = flat). Natural is kept; design/diff until the next event."""
        try:
            import base64
            b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()
            surf = self.surf or Surface(self.pts)
            if getattr(self, "_relief", None) is None:
                xy = surf.xy
                t = export.trim(xy, surf.tri.simplices, max_edge)
                tv = tin_view(xy[:, 0], xy[:, 1], surf.z, t)
                self._relief = {"k": tv["k"], "pack": self._pack_tin(xy[:, 0], xy[:, 1], t, tv["mean"], tv["shade"], b64)}
            if view == "natural":
                return self._relief["pack"]
            if not self.secs:
                raise RuntimeError("Open a project to see the design")
            key = (self._ev(), view)
            if (hit := self._hit("relief_d", key)) is not None:
                return hit
            job, secs, drs, _, _ = self._job_surface(max_edge)
            x, y = job["e"] - surf.e0, job["n"] - surf.n0
            t = job["tris"]
            tv = tin_view(x, y, job["design"], t, k=self._relief["k"])
            val = tv["mean"] if view == "design" else (job["design"] - job["z"])[t].mean(axis=1)
            out = self._pack_tin(x, y, t, val, tv["shade"], b64)
            out.update(view=view, sections=len(secs), drains=len(drs))
            if view == "diff":
                ch = np.abs(val[np.abs(val) > 0.005])
                out["dz_scale"] = round(float(np.percentile(ch, 98)), 3) if ch.size else 0.1
            self._keep("relief_d", key, out)
            return out
        except Exception as e:
            return _err(e)

    def view3d(self, sid=None, cells=250_000):
        """Heights for the 3D view (plan 3, step 15): natural and finished ground on one square grid, over
        the section (sid, out 60 m past its blend) or the whole survey. Spacing is picked so the grid has
        about `cells` points. x0, y0: m from the survey's south-west corner (the map's frame); nat, fin:
        float32 rows south → north, NaN off the survey. Also each section's outline and each drain's path."""
        try:
            import base64
            b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()
            if not self.secs:
                raise RuntimeError("Open a project to see it in 3D")
            key = (self._ev(), sid, cells)
            if (hit := self._hit("v3", key)) is not None:
                return hit
            t0 = time.perf_counter()
            secs = self.secs.all()
            xy = self.surf.xy
            if sid and sid in secs:
                c = np.asarray(secs[sid]["coords"], float)
                b = ((secs[sid].get("design") or {}).get("blend") or {}).get("dist") or 0.0
                pad = float(b) + 60.0
                e_lo, n_lo = c.min(axis=0) - pad
                e_hi, n_hi = c.max(axis=0) + pad
            else:
                e_lo, n_lo = xy.min(axis=0) + (self.surf.e0, self.surf.n0)
                e_hi, n_hi = xy.max(axis=0) + (self.surf.e0, self.surf.n0)
            sp = max(1.0, math.ceil(math.sqrt((e_hi - e_lo) * (n_hi - n_lo) / cells) * 2) / 2)
            nx, ny = int((e_hi - e_lo) // sp) + 1, int((n_hi - n_lo) // sp) + 1
            E, N = np.meshgrid(e_lo + sp * np.arange(nx), n_lo + sp * np.arange(ny))
            E, N = E.ravel(), N.ravel()
            nat = self.surf.height(E, N)
            on = np.isfinite(nat)
            fin = np.full_like(nat, np.nan)
            fin[on] = self._finished()[0](E[on], N[on])
            rel = lambda pts: [[round(a - self.surf.e0, 2), round(b - self.surf.n0, 2)] for a, b in pts]
            out = {"ok": True, "x0": round(float(e_lo - self.surf.e0), 3), "y0": round(float(n_lo - self.surf.n0), 3),
                   "spacing": sp, "nx": nx, "ny": ny,
                   "nat": b64(nat.astype("<f4")), "fin": b64(fin.astype("<f4")),
                   "zmin": round(float(np.nanmin(nat)), 3), "zmax": round(float(np.nanmax(nat)), 3),
                   "sections": [{"id": s["id"], "name": s["name"], "xy": rel(s["coords"]),
                                 "designed": bool(s.get("design"))} for s in secs.values()],
                   "drains": [{"name": d["name"], "xy": rel(d["path"])} for d in self.secs.drains().values()],
                   "sid": sid, "events": key[0], "seconds": round(time.perf_counter() - t0, 2)}
            self._keep("v3", key, out)
            return out
        except Exception as e:
            return _err(e)

    def contours(self):
        """C1: natural and finished heights on one north-up grid over the survey (the 3D view's grid at about
        5 m); the page works out the lines, so a new step needs no call. Cached per event."""
        return self.view3d(None, 400_000)

    def _kml_contours(self, step):
        """Finished-ground contours as [(level, major, [(E, N) …])] for the KML (every 5th is major)."""
        r = self.contours()
        if not r.get("ok"):
            return []
        import base64
        Z = np.frombuffer(base64.b64decode(r["fin"]), "<f4").astype(float).reshape(r["ny"], r["nx"])
        x0, y0 = r["x0"] + self.surf.e0, r["y0"] + self.surf.n0
        out = []
        for lv in contour.levels(np.nanmin(Z), np.nanmax(Z), step):
            major = abs(lv / (5 * step) - round(lv / (5 * step))) < 1e-6
            for ln in contour.lines(contour.segments(Z, x0, y0, r["spacing"], lv)):
                if len(ln) >= 3:
                    out.append((float(lv), major, ln))
        return out

    def _area3d(self, sid):
        """The 3D view's box (E, N): the section out 60 m past its blend, or the whole survey."""
        secs = self.secs.all()
        if sid and sid in secs:
            c = np.asarray(secs[sid]["coords"], float)
            b = ((secs[sid].get("design") or {}).get("blend") or {}).get("dist") or 0.0
            pad = float(b) + 60.0
            return (*(c.min(axis=0) - pad), *(c.max(axis=0) + pad))
        xy = self.surf.xy
        return (*(xy.min(axis=0) + (self.surf.e0, self.surf.n0)), *(xy.max(axis=0) + (self.surf.e0, self.surf.n0)))

    def rain(self, sid=None, storm=None, cells=60_000):
        """Rain in 3D (plan 3, step 18): a storm on the ground shown, run as shallow water on a grid over
        the 3D view's area (about `cells` cells). storm: mm_h and hours (or total_mm and hours), loss_mm_h
        (soak-in), drain_h (hours after the rain), on = design | natural. Sends water depth per cell
        every frame_s seconds (one byte each, see rain.decode), and what happened (rain.summary)."""
        try:
            import base64
            from grdx import rain as rainmod
            from grdx.surface import Grid
            if not self.secs:
                raise RuntimeError("Open a project first")
            st = dict(storm or {})
            hours = max(0.05, min(48.0, float(st.get("hours") or 1)))
            mm_h = float(st["total_mm"]) / hours if st.get("total_mm") not in (None, "") else float(st.get("mm_h") or 25)
            if mm_h <= 0 or mm_h > 500:
                raise ValueError("Rain must be above 0 and at most 500 mm per hour")
            loss = max(0.0, float(st.get("loss_mm_h") or 0))
            drain_h = max(0.0, min(24.0, float(st.get("drain_h", 3) or 0)))
            on = "natural" if st.get("on") == "natural" else "design"
            key = (self._ev(), sid, on, round(mm_h, 3), hours, loss, drain_h, cells)
            if (hit := self._hit("rain", key)) is not None:
                return hit
            t0 = time.perf_counter()
            e_lo, n_lo, e_hi, n_hi = self._area3d(sid)
            sp = max(2.0, math.ceil(math.sqrt((e_hi - e_lo) * (n_hi - n_lo) / cells) * 2) / 2)
            nx, ny = int((e_hi - e_lo) // sp) + 1, int((n_hi - n_lo) // sp) + 1
            E, N = np.meshgrid(e_lo + sp * np.arange(nx), n_lo + sp * np.arange(ny))
            z = self.surf.height(E.ravel(), N.ravel()).reshape(E.shape)
            mask = np.isfinite(z)
            if on == "design":
                fin, _, drs, _ = self._finished()
                z[mask] = fin(E[mask], N[mask])
                g = Grid((float(e_lo), float(n_lo)), 0.0, sp, nx, ny, E, N, z, mask, np.zeros_like(mask))
                channel.carve(g, drs)
            r = rainmod.storm(z, mask, sp, mm_h, hours, loss, drain_h)
            xy = lambda i, j: [round(float(E[i, j] - self.surf.e0), 2), round(float(N[i, j] - self.surf.n0), 2)]
            sm = rainmod.summary(r, mask, sp, xy)
            out = {"ok": True, "x0": round(float(e_lo - self.surf.e0), 3), "y0": round(float(n_lo - self.surf.n0), 3),
                   "spacing": sp, "nx": nx, "ny": ny, "on": on, "sid": sid, "ha": round(float(mask.sum()) * sp * sp / 1e4, 1),
                   "storm": {"mm_h": round(mm_h, 2), "hours": hours, "total_mm": round(mm_h * hours, 1),
                             "loss_mm_h": loss, "drain_h": drain_h},
                   "frame_s": r["frame_s"], "nframes": int(len(r["frames"])), "t_rain": r["t_rain"], "t_end": r["t_end"],
                   "frames": base64.b64encode(np.ascontiguousarray(r["frames"]).tobytes()).decode(),
                   "summary": sm, "events": key[0], "seconds": round(time.perf_counter() - t0, 2)}
            self._keep("rain", key, out)
            return out
        except Exception as e:
            return _err(e)

    @staticmethod
    def _pack_tin(x, y, tris, val, shade, b64):
        return {"ok": True, "view": "natural", "points": len(x), "triangles": len(tris),
                "x": b64(np.asarray(x, "<f4")), "y": b64(np.asarray(y, "<f4")), "tris": b64(np.asarray(tris, "<u4")),
                "val": b64(np.asarray(val, "<f4")), "shade": b64(np.round(np.asarray(shade) * 100).astype(np.uint8))}

    # ---------- Projects: one folder each under projects/, made from a survey file ----------
    def _pick(self, kinds, title):
        """An open dialog. kinds: suffixes like ('.path',). Returns a Path, or None if cancelled."""
        pat = ";".join(f"*{k}" for k in kinds)
        got = webview.windows[0].create_file_dialog(webview.OPEN_DIALOG, file_types=(f"{title} ({pat})",))
        return Path(got[0]) if got else None

    def projects(self):
        """Every project folder: name, points, sections, when last changed, and where it is on disk."""
        out = []
        if project.PROJECTS.exists():
            for d in sorted(project.PROJECTS.iterdir(), key=lambda p: p.name.lower()):
                if not (d / "survey/points.csv").exists():
                    continue
                meta = {}
                try:
                    meta = json.loads((d / "project.json").read_text())
                except (OSError, ValueError):
                    pass
                ev = d / "history/events.jsonl"
                when = (ev if ev.exists() else d / "survey/points.csv").stat().st_mtime
                try:
                    nsec = len(json.loads((d / "sections.geojson").read_text())["features"])
                except (OSError, ValueError, KeyError):
                    nsec = 0
                out.append({"name": d.name, "points": meta.get("points"), "sections": nsec,
                            "source": Path(meta.get("source") or "").name, "changed": datetime.fromtimestamp(when).strftime("%d %b %Y %H:%M"),
                            "open": self.dir is not None and d.resolve() == self.dir.resolve()})
        last = prefs.load(project.PREFS).get("last_project")
        if not any(p["name"] == last for p in out):
            last = out[0]["name"] if out else None
        return {"ok": True, "projects": out, "last": last, "root": str(project.PROJECTS),
                "dir": str(self.dir) if self.dir else None}

    def _free_name(self, name):
        name = "".join(c for c in name.strip() if c not in '/:\\*?"<>|').strip() or "Project"
        n, i = name, 2
        while (project.PROJECTS / n).exists():
            n, i = f"{name} {i}", i + 1
        return n

    def new_project(self):
        """Pick a survey file (.path, .ezigrade, .cdsdat) and make a project from it, named after the file."""
        try:
            f = self._pick(READABLE, "Survey files")
            if not f:
                return {"ok": True, "name": None}
            name = self._free_name(f.stem.replace(" Survey", "").replace(" survey", ""))
            project.create(name, f, root=project.PROJECTS)
            return {"ok": True, "name": name}
        except Exception as e:
            return _err(e)

    def copy_project(self, name):
        """Copy the open project (survey, sections, history) to a new name, to try another design.
        Exports and reports stay with the original."""
        try:
            if not self.dir:
                raise RuntimeError("Open a project first")
            import shutil
            new = self._free_name(name or f"{self.dir.name} copy")
            shutil.copytree(self.dir, project.PROJECTS / new, ignore=shutil.ignore_patterns("exports", "reports"))
            self._stamp(project.PROJECTS / new, new, copied_from=self.dir.name)
            return {"ok": True, "name": new}
        except Exception as e:
            return _err(e)

    def rename_project(self, name):
        try:
            if not self.dir:
                raise RuntimeError("Open a project first")
            name = name.strip()
            if name == self.dir.name:
                return {"ok": True, "name": name}
            new = self._free_name(name)
            to = self.dir.rename(project.PROJECTS / new)
            self._stamp(to, new)
            self.dir = None
            prefs.set_flag(project.PREFS, "last_project", new)
            return {"ok": True, "name": new}
        except Exception as e:
            return _err(e)

    @staticmethod
    def _stamp(d, name, **more):
        f = d / "project.json"
        try:
            meta = json.loads(f.read_text())
        except (OSError, ValueError):
            meta = {}
        meta.update(name=name, **more)
        f.write_text(json.dumps(meta, indent=2))

    def reveal(self, what="project"):
        """Show the project folder (or its exports/) in Finder / Explorer."""
        try:
            d = self.dir if self.dir else project.PROJECTS
            if what == "exports" and self.dir:
                d = self.dir / "exports"
                d.mkdir(exist_ok=True)
            _open_path(d)
            return {"ok": True, "path": str(d)}
        except Exception as e:
            return _err(e)

    def import_fields_file(self):
        """Pick any .ezigrade file and bring in its #Field outlines as sections."""
        f = self._pick((".ezigrade",), "EziGrade files")
        if not f:
            return {"ok": True, "cancelled": True}
        return self.import_fields(str(f))

    def sources(self):
        """Every project, then every readable file in the survey folder (if there is one)."""
        out = [{"id": f"project:{p['name']}", "label": f"{p['name']} project"} for p in self.projects()["projects"]]
        if project.SURVEY_DIR.exists():
            for f in sorted(project.SURVEY_DIR.iterdir()):
                if f.suffix.lower() in READABLE and f.stat().st_size > 0:
                    out.append({"id": f"file:{f.name}", "label": f.name})
        return out

    def load(self, sid):
        try:
            kind, _, name = sid.partition(":")
            self._relief = None
            self._cache = {}                     # every per-event result belonged to the last job
            if kind == "project":
                out = _pack(self._open_project(name))
                prefs.set_flag(project.PREFS, "last_project", name)
                return out
            self.dir = self.surf = self.secs = None
            self.pts = read_any(project.SURVEY_DIR / name)
            return _pack(self.pts)
        except Exception as e:
            return _err(e)


def _dark_titlebar():
    """Paint the macOS title bar the app's panel colour (--panel #1c2227) with light title text."""
    try:
        from AppKit import NSApp, NSAppearance, NSColor
        from PyObjCTools import AppHelper

        def paint():
            dark = NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua")
            bg = NSColor.colorWithSRGBRed_green_blue_alpha_(0x1c / 255, 0x22 / 255, 0x27 / 255, 1.0)
            for w in NSApp.windows():
                w.setAppearance_(dark)
                w.setTitlebarAppearsTransparent_(True)
                w.setBackgroundColor_(bg)
                btn = w.standardWindowButton_(0)  # close button -> its title bar view -> container
                bar = btn and btn.superview() and btn.superview().superview()
                if bar:
                    bar.setWantsLayer_(True)
                    bar.layer().setBackgroundColor_(bg.CGColor())
        AppHelper.callAfter(paint)
    except Exception as e:  # not macOS, or no pyobjc: leave the stock title bar
        print("title bar:", e)


def _test_project():
    """A made-up 400 x 300 m paddock (gentle fall, a low line) in a temp folder, for selftest when
    there's no survey here (a fresh install, the release build on GitHub)."""
    import tempfile
    root = Path(tempfile.mkdtemp(prefix="grdx-selftest-"))
    project.PROJECTS, project.PREFS = root, root / "prefs.json"
    d = root / "Test"
    for sub in project.SUBDIRS:
        (d / sub).mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(1)
    e, n = np.meshgrid(np.arange(0, 400, 6.0), np.arange(0, 300, 6.0))
    e, n = e.ravel() + 500000 + rng.normal(0, 1, e.size), n.ravel() + 6000000 + rng.normal(0, 1, e.size)
    z = 100 - 0.002 * (e - 500000) - 0.001 * (n - 6000000) - 0.3 * np.exp(-((n - 6000150) / 30) ** 2) + rng.normal(0, 0.02, e.size)
    run = ((n - 6000000) // 6).astype(int)
    np.savetxt(d / "survey/points.csv", np.column_stack([e, n, z, run]), fmt=["%.3f", "%.3f", "%.3f", "%d"],
               delimiter=",", header="E,N,Z,run", comments="")
    (d / "sections.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": []}))
    (d / "project.json").write_text(json.dumps({"name": "Test", "points": int(e.size)}))
    return "Test"


def selftest(logfile=None):
    """Load a project and run the parts a packed app could lose (numba, HiGHS, shapely, the LP, export).
    Uses the first project here, or a made-up one if there is none. Exit code 0 = all fine."""
    out = open(logfile, "w", encoding="utf-8") if logfile else None
    bad = []

    def say(*a):
        line = " ".join(str(x) for x in a)
        if sys.stdout:
            print(line, flush=True)
        if out:
            out.write(line + "\n"); out.flush()

    def check(name, fn):
        t = time.perf_counter()
        try:
            r = fn()
            ok = not (isinstance(r, dict) and r.get("ok") is False)
            say(name, "ok" if ok else "FAILED", r if not isinstance(r, dict) else (r.get("msg") or ""),
                f"{time.perf_counter() - t:.1f} s")
        except Exception as e:
            ok = False
            say(name, "FAILED", f"{type(e).__name__}: {e}")
        if not ok:
            bad.append(name)

    say("GRDX selftest ·", sys.platform, "· python", sys.version.split()[0], "· utf8 mode", sys.flags.utf8_mode)
    api = Api()
    for s in api.sources():
        r = api.load(s["id"])
        say(s["label"], r["summary"]["count"] if r["ok"] else r["msg"])
    have = api.projects()["projects"]
    name = "WPN" if any(p["name"] == "WPN" for p in have) else (have[0]["name"] if have else _test_project())
    check(f"open {name}", lambda: api.load("project:" + name))
    if api.pts is None:
        say("FAILED: no project"); return 1
    check("water (numba)", lambda: api.water("survey", 20.0))
    from grdx import lpgrid
    from scipy.optimize import linprog
    check("HiGHS", lambda: linprog([1, 1], A_ub=[[-1, -2]], b_ub=[-2], method="highs").status == 0 and lpgrid.__name__
          and __import__("highspy").__name__)
    sm = api.pts.summary()
    check("satellite fit", lambda: api.sat_frame(sm["e_min"], sm["n_min"], sm["e_max"], sm["n_max"], [sm["e_min"], sm["n_min"]]))
    check("profile", lambda: api.profile([[sm["e_min"] + 50, sm["n_min"] + 50], [sm["e_max"] - 50, sm["n_max"] - 50]]))
    check("prefs", lambda: sorted(api.prefs()))
    check("surface", api.relief)
    check("rain (numba, parallel)", lambda: api.rain(None, {"mm_h": 25, "hours": 1, "loss_mm_h": 5, "on": "natural"}))
    if name == "Test":                  # the made-up paddock: a section, a design (the LP), shapely, an export
        e0, n0 = sm["e_min"] + 20, sm["n_min"] + 20
        check("add section", lambda: api.add_section([[e0, n0], [e0 + 300, n0], [e0 + 300, n0 + 220], [e0, n0 + 220]], "S1"))
        sid = next(iter(api.secs.all()), None)
        check("design best fit", lambda: api.design(sid, {"method": "bestfit"}, commit=False))
        check("design Variable (LP, save)", lambda: api.design(sid, {"method": "lp"}, commit=True))
        check("sections + overlaps", api.sections)
        check("export .ezigrade", lambda: next(iter((api.dir / "exports").glob("*.ezigrade"))).stat().st_size > 1000
              if api.export(("ezigrade",))["ok"] else api.export(("ezigrade",)))
    say("projects at", project.PROJECTS)
    say("ALL OK" if not bad else f"FAILED: {', '.join(bad)}")
    if out:
        out.close()
    return 1 if bad else 0


def main():
    if sys.argv[1:2] == ["selftest"]:
        sys.exit(selftest(sys.argv[2] if len(sys.argv) > 2 else None))
    if getattr(sys, "frozen", False) and sys.stdout is None:   # Windows app has no console: keep a log
        try:
            log = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "GRDX" / "grdx.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", buffering=1)
        except OSError:
            pass
    window = webview.create_window("GRDX", url=UI.as_uri(), js_api=Api(), width=1400, height=900,
                                   min_size=(1000, 650), background_color="#14181c")
    if sys.platform == "darwin":
        window.events.shown += _dark_titlebar
    webview.start(debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
