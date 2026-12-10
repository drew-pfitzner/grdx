"""Section polygons. Every change goes through the event log; the current state is its replay.

sections.geojson is a plain snapshot rewritten after each event, so the polygons open in QGIS or
Google Earth tools without the app. It is never read back as the truth: the log is.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np

from . import design as _design
from .history import Log


def _clean(coords) -> list[list[float]]:
    """Open ring of [E, N], rounded to mm, closing vertex and repeats dropped."""
    c = [[round(float(e), 3), round(float(n), 3)] for e, n in coords]
    c = [p for i, p in enumerate(c) if i == 0 or p != c[i - 1]]
    if len(c) > 1 and c[0] == c[-1]:
        c.pop()
    if len(c) < 3:
        raise ValueError("A section needs at least 3 corners")
    return c


def area_m2(coords) -> float:
    a = np.asarray(coords, dtype=float)
    x, y = a[:, 0] - a[0, 0], a[:, 1] - a[0, 1]
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2


# Events that don't change the design. They are left out of undo and never greyed.
NOTE_KINDS = {"bookmark"}
JOB_ID = "JOB"
JOB_KINDS = {"restore.job", "undo", "redo"}


def _apply(s: dict, ev: dict) -> None:
    """Apply one event to state s (a fresh top-level dict). Items are shared with earlier states, so an
    item is copied before it changes (copy on write): replay costs one item per event, not the whole job."""
    k, t, d = ev["kind"], ev.get("target"), ev.get("data", {})
    if t in s and k not in ("section.add", "drain.add", "feature.add"):
        s[t] = dict(s[t])
    if k == "section.add":
        s[t] = {"id": t, "name": d["name"], "coords": d["coords"], "source": d.get("source", "drawn")}
        if d.get("design"):                    # step 7a: a pond fix adds the outline and its design as one event
            s[t]["design"] = d["design"]
    elif k == "drain.add":                     # step 6c: drains share the log (and the timeline)
        s[t] = {"id": t, "kind": "drain", **copy.deepcopy(d)}
    elif k == "feature.add":                   # step 7: no-go / cut-only / borrow / fixed, for the whole job
        s[t] = {"id": t, "kind": "feature", **copy.deepcopy(d)}
    elif k == "job.set":                       # plan 5 F2: job settings (cut : fill ratio), one item "JOB"
        s[t] = {**s.get(t, {"id": t, "kind": "job", "name": "Job"}), **copy.deepcopy(d)}
    elif t not in s:
        return
    elif k == "design.ratio":                  # F2 "Use job ratio": the saved design waits for a re-solve
        if s[t].get("design"):
            s[t]["design"] = {**s[t]["design"], "ratio": d["ratio"], "stale": True}
    elif k == "section.edit":
        s[t]["coords"] = d["coords"]
        if s[t].get("design"):                 # outline moved: the balance needs a re-solve
            s[t]["design"] = {**s[t]["design"], "stale": True}
    elif k in ("design.set", "design.reset"):
        if d:
            d = dict(d)
            dr = d.pop("_drain", None)           # 12b: the drain floor solved with it, in the same event
            s[t]["design"] = d
            if dr and dr.get("id") in s:
                s[dr["id"]] = dict(s[dr["id"]])
                s[dr["id"]]["invert"] = copy.deepcopy(dr["invert"])
                if dr.get("stats"):
                    s[dr["id"]]["stats"] = copy.deepcopy(dr["stats"])
        else:                                  # whole section back to natural
            s[t].pop("design", None)
    elif k == "section.rename":
        s[t]["name"] = d["name"]
    elif k == "section.lock":
        if d.get("locked"):
            s[t]["locked"] = True
        else:
            s[t].pop("locked", None)
    elif k == "feature.set":
        s[t].update(copy.deepcopy(d))
    elif k == "drain.set":
        s[t].update(copy.deepcopy(d))
        if "path" in d or "shapes" in d or "profile" in d:
            if "invert" not in d and s[t].get("invert"):
                s[t]["invert"] = {**s[t]["invert"], "stale": True}
    elif k in ("section.delete", "drain.delete", "feature.delete"):
        del s[t]
        return
    if t in s:
        s[t]["seq"] = ev["seq"]


def replay_all(events: list[dict], start: tuple | None = None) -> tuple[list[dict], list[set]]:
    """State and greyed-event set after every event: index 0 = empty job, index i = after seq i.

    A restore copies an earlier state (whole job, or one section) and is itself an event, so it can be
    undone. Events between the restored point and the restore are greyed: kept, but not in effect.
    States share their unchanged items (see _apply): treat them as read-only, copy before changing.
    start = (states, greys) of the first events already replayed: carry on from there.
    """
    states: list[dict] = [{}] if start is None else list(start[0])
    greys: list[set] = [set()] if start is None else list(start[1])
    by_seq: dict[int, dict] = {e["seq"]: e for e in events[:len(states) - 1]}
    for ev in events[len(states) - 1:]:
        k, t, d, seq = ev["kind"], ev.get("target"), ev.get("data", {}), ev["seq"]
        by_seq[seq] = ev
        s, g = dict(states[-1]), set(greys[-1])
        if k in JOB_KINDS:
            to = int(d["to_seq"])
            s, g = dict(states[to]), set(greys[to])
            g |= {q for q, e in by_seq.items() if to < q < seq and e["kind"] not in NOTE_KINDS}
        elif k == "restore.section":
            to = int(d["to_seq"])
            old = states[to].get(t)
            if old is None:
                s.pop(t, None)
            else:
                s[t] = old                     # an existing key keeps its place in the list
            mine = {q for q, e in by_seq.items() if e.get("target") == t and e["kind"] not in NOTE_KINDS}
            g = (g - mine) | (greys[to] & mine) | {q for q in mine if to < q < seq}
        else:
            _apply(s, ev)
        states.append(s)
        greys.append(g)
    return states, greys


def replay(events: list[dict]) -> dict[str, dict]:
    """Section id → {id, name, coords, source, seq, design?}. Order kept as added."""
    return replay_all(events)[0][-1]


def undo_stack(events: list[dict]) -> tuple[list[int], list[int]]:
    """(done, undone) lists of seq. Undo goes back to the state at done[-2]; redo to undone[-1]."""
    done, undone = [], []
    for ev in events:
        k = ev["kind"]
        if k == "undo" and done:
            undone.append(done.pop())
        elif k == "redo" and undone:
            done.append(undone.pop())
        elif k not in NOTE_KINDS and k not in ("undo", "redo"):
            done.append(ev["seq"])
            undone = []
    return done, undone


class Sections:
    def __init__(self, project_dir: Path):
        self.dir = Path(project_dir)
        self.log = Log(self.dir)
        _design.STORE = self.dir / "history" / "grids"     # variable-slope heights of this project

    def _replay(self, ev: list[dict] | None = None) -> tuple[list[dict], list[set]]:
        """replay_all of the log, kept on the log and carried on when events are added (the log only grows)."""
        ev = self.log.events() if ev is None else ev
        c = self.log.replays
        if c and c[0] == len(ev) and (not ev or c[1] == ev[-1]["seq"]):
            return c[2]
        start = c[2] if c and c[0] < len(ev) and c[0] and ev[c[0] - 1]["seq"] == c[1] else None
        r = replay_all(ev, start)
        self.log.replays = (len(ev), ev[-1]["seq"] if ev else 0, r)
        return r

    def _now(self, kind) -> dict[str, dict]:
        """The current items of one kind, as copies the caller may change."""
        return {k: copy.deepcopy(v) for k, v in self._replay()[0][-1].items() if v.get("kind") == kind}

    def all(self) -> dict[str, dict]:
        """Sections only (drains and features live in the same state, marked by kind)."""
        return self._now(None)

    def features(self) -> dict[str, dict]:
        return self._now("feature")

    # ---------- Job settings (plan 5 F2) ----------
    def job(self) -> dict:
        """{"ratio": x} once set; {} before."""
        return self._now("job").get(JOB_ID, {})

    def ratio_mix(self, secs: dict | None = None) -> dict:
        """The job cut : fill ratio (set, or the one most designed sections use) and the sections that differ."""
        secs = self.all() if secs is None else secs
        rs = [(s["id"], s["name"], float(s["design"].get("ratio") or 1.4)) for s in secs.values() if s.get("design")]
        job = self.job().get("ratio")
        if job is None:
            counts: dict[float, int] = {}
            for _, _, r in rs:
                counts[r] = counts.get(r, 0) + 1
            job = max(counts, key=lambda r: (counts[r], -r)) if counts else 1.4
        diff = [{"id": i, "name": n, "ratio": r} for i, n, r in rs if abs(r - job) > 1e-6]
        return {"ratio": float(job), "set": "ratio" in self.job(), "differ": diff}

    def set_job(self, data: dict, label: str) -> None:
        """Job settings as one event, also written to project.json so the file says it without the app."""
        self._commit("job.set", JOB_ID, data, label)
        try:
            pj = self.dir / "project.json"
            meta = json.loads(pj.read_text()) if pj.exists() else {}
            pj.write_text(json.dumps({**meta, **data}, indent=2))
        except Exception:
            pass

    def set_job_ratio(self, ratio: float) -> None:
        r = round(float(ratio), 3)
        if not 0.5 <= r <= 3:
            raise ValueError("Cut : fill should be between 0.5 and 3")
        self.set_job({"ratio": r}, f"Job cut : fill {r:g}")

    def tolerance_cm(self) -> float:
        """F3: how close the machine builds to the design, ± cm (default 2)."""
        return float(self.job().get("tol_cm", 2.0))

    def set_tolerance(self, cm: float) -> None:
        c = round(float(cm), 1)
        if not 0.2 <= c <= 20:
            raise ValueError("Build within ± 0.2 to 20 cm")
        self.set_job({"tol_cm": c}, f"Build within ± {c:g} cm")

    def use_job_ratio(self) -> list[str]:
        """Each designed section on another ratio takes the job's and goes out of date (no re-solve here).
        Locked sections are left as they are."""
        mix, done = self.ratio_mix(), []
        secs = self.all()
        for x in mix["differ"]:
            if secs[x["id"]].get("locked"):
                continue
            self._commit("design.ratio", x["id"], {"ratio": mix["ratio"]},
                         f"{x['name']}: cut : fill {x['ratio']:g} → {mix['ratio']:g} (re-solve)")
            done.append(x["id"])
        return done

    # ---------- Section workflow (step 7) ----------
    def lock(self, sid: str, locked: bool) -> None:
        s = self._need(sid)
        if locked and (not s.get("design") or s["design"].get("stale")):
            raise ValueError(f"{s['name']} needs a saved design before it can be locked")
        if bool(s.get("locked")) == bool(locked):
            return
        self._commit("section.lock", sid, {"locked": bool(locked)},
                     f"{'Locked' if locked else 'Unlocked'} {s['name']}")

    def add_feature(self, rec: dict) -> str:
        from .workflow import TYPES
        if rec.get("type") not in TYPES:
            raise ValueError(f"Unknown feature type {rec.get('type')}")
        c = [[round(float(e), 3), round(float(n), 3)] for e, n in rec["coords"]]
        if rec.get("shape", "area") == "area" and len(c) < 3:
            raise ValueError("An area needs at least 3 corners")
        used = [int(e["target"][1:]) for e in self.log.events()
                if e["kind"] == "feature.add" and e["target"][1:].isdigit()]
        fid = f"F{max(used, default=0) + 1}"
        rec = {**rec, "coords": c, "name": rec.get("name") or f"{TYPES[rec['type']]} {fid[1:]}"}
        self._commit("feature.add", fid, rec, f"Added {rec['name']}")
        return fid

    def set_feature(self, fid: str, data: dict) -> None:
        f = self.features().get(fid)
        if not f:
            raise KeyError(f"No feature {fid}")
        self._commit("feature.set", fid, data, f"Changed {f['name']}")

    def delete_feature(self, fid: str) -> None:
        f = self.features()[fid]
        self._commit("feature.delete", fid, {}, f"Deleted {f['name']}")

    def need_unlocked(self, sid: str) -> dict:
        s = self._need(sid)
        if s.get("locked"):
            raise ValueError(f"{s['name']} is locked. Unlock it to change it.")
        return s

    def drains(self) -> dict[str, dict]:
        return self._now("drain")

    # ---------- Drains (step 6c) ----------
    def add_drain(self, rec: dict) -> str:
        used = [int(e["target"][1:]) for e in self.log.events()
                if e["kind"] == "drain.add" and e["target"][1:].isdigit()]
        did = f"D{max(used, default=0) + 1}"
        self._commit("drain.add", did, rec, f"Added drain {rec['name']}")
        return did

    def set_drain(self, did: str, data: dict, label: str) -> None:
        if did not in self.drains():
            raise KeyError(f"No drain {did}")
        self._commit("drain.set", did, data, label)

    def delete_drain(self, did: str) -> None:
        name = self.drains()[did]["name"]
        self._commit("drain.delete", did, {}, f"Deleted drain {name}")

    def _next_id(self) -> str:
        used = [int(e["target"][1:]) for e in self.log.events()
                if e["kind"] == "section.add" and e["target"][1:].isdigit()]
        return f"S{max(used, default=0) + 1}"      # ids are never reused, even after a delete

    def _commit(self, kind, sid, data, label) -> dict:
        ev = self.log.append(kind, sid, data, label)
        self.write_snapshot()
        return ev

    def add(self, coords, name: str | None = None, source: str = "drawn") -> str:
        sid = self._next_id()
        self._commit("section.add", sid, {"name": name or sid, "coords": _clean(coords), "source": source},
                     f"Added {name or sid}")
        return sid

    def add_designed(self, coords, name: str, rec: dict, grid, design, label: str, source: str = "pond fix") -> str:
        """A new section with its design, as one event (step 7a). coords must be the ones it was solved on."""
        sid = self._next_id()
        if rec["method"] in ("lp", "drain"):
            _design.save_grid(rec, design, self.dir / "history" / "grids")
        self._commit("section.add", sid, {"name": name, "coords": _clean(coords), "source": source, "design": rec},
                     label)
        self._write_result(sid, grid, design)
        return sid

    def edit(self, sid: str, coords) -> None:
        self.need_unlocked(sid)
        self._commit("section.edit", sid, {"coords": _clean(coords)}, "Changed the outline")

    def rename(self, sid: str, name: str) -> None:
        old = self._need(sid)["name"]
        self._commit("section.rename", sid, {"name": name.strip() or sid}, f"Renamed {old} → {name}")

    def delete(self, sid: str) -> None:
        name = self.need_unlocked(sid)["name"]
        self._commit("section.delete", sid, {}, f"Deleted {name}")

    def set_design(self, sid: str, rec: dict, grid=None, design=None) -> None:
        """Log a solved design. The record (a few numbers) is the truth; results/<id>.npz is a snapshot."""
        name = self.need_unlocked(sid)["name"]
        st = rec["stats"]
        if rec["method"] in ("lp", "drain"):
            if design is None:
                raise ValueError("A variable-slope design needs its heights to be saved")
            _design.save_grid(rec, design, self.dir / "history" / "grids")
            g = rec["got"]["main"] or [0, 0]
            text = f"Variable slope on {name}: main {g[0]:.3f}–{g[1]:.3f} %"
            if rec["method"] == "drain":
                dr = rec["drains"]
                fl = rec.get("drain_floor")
                into = (f"into {fl.get('name') or fl['id']} (its floor too, cut {fl['stats']['cut_m3']:,} m³)" if fl and fl.get("stats")
                        else f"to {len(rec['exits'])} exit{'s' * (len(rec['exits']) > 1)}")
                text = (f"Drain {into} on {name}: "
                        + ("every cell drains" if dr["ok"] else f"{dr['stuck_m2']:,} m² doesn't drain"))
        else:
            how = "Best-fit plane" if rec["method"] == "bestfit" else "Plane"
            text = f"{how} on {name}: {rec['main_pct']:.3f} % main, {rec['cross_pct']:.3f} % cross"
        data = rec
        fl = rec.get("drain_floor")
        if fl and fl.get("id") in self.drains():           # 12b: the drain's new floor goes in the same event
            data = {**rec, "_drain": {"id": fl["id"], "invert": {"ch": fl["ch"], "z": fl["z"]}, "stats": fl.get("stats")}}
        self._commit("design.set", sid, data, f"{text} · cut {st['cut_m3']:,} / fill {st['fill_m3']:,} m³")
        self._write_result(sid, grid, design)

    def set_blend(self, sid: str, rec: dict, label: str) -> None:
        """The same design with a new edge blend (step 10): one event, the heights don't change."""
        self.need_unlocked(sid)
        self._commit("design.set", sid, rec, label)

    def _write_result(self, sid, grid, design) -> None:
        if grid is not None:
            out = self.dir / "results"
            out.mkdir(exist_ok=True)
            m = grid.mask
            tmp = out / f"{sid}.tmp.npz"
            np.savez_compressed(tmp, e=grid.e[m], n=grid.n[m], natural=grid.z[m], design=design[m],
                                edge=grid.edge[m], bearing=grid.bearing, spacing=grid.spacing)
            tmp.replace(out / f"{sid}.npz")

    # ---------- Timeline (step 4b) ----------
    def restore_section(self, sid: str, seq: int) -> None:
        states = self._replay()[0]
        seq = int(seq)
        if not 0 <= seq < len(states):
            raise ValueError(f"No event {seq}")
        old = states[seq].get(sid)
        if old is None and sid not in states[-1]:
            raise ValueError(f"{sid} didn't exist at event {seq} and doesn't now")
        name = (old or states[-1][sid])["name"]
        self._commit("restore.section", sid, {"to_seq": seq},
                     f"Restored {name} to #{seq}" if old else f"Restored {name} to #{seq} (removed: it didn't exist yet)")

    def restore_job(self, seq: int) -> None:
        seq = int(seq)
        if not 0 <= seq <= len(self.log.events()):
            raise ValueError(f"No event {seq}")
        self._commit("restore.job", None, {"to_seq": seq}, f"Restored whole job to #{seq}")

    def undo(self) -> bool:
        done, _ = undo_stack(self.log.events())
        if not done:
            return False
        to = done[-2] if len(done) > 1 else 0
        self._commit("undo", None, {"to_seq": to, "undid": done[-1]}, f"Undo #{done[-1]}")
        return True

    def redo(self) -> bool:
        _, undone = undo_stack(self.log.events())
        if not undone:
            return False
        self._commit("redo", None, {"to_seq": undone[-1]}, f"Redo #{undone[-1]}")
        return True

    def reset_design(self, sid: str, rec: dict | None, label: str) -> None:
        """rec=None: the whole section back to natural. Else the design with a new reset area."""
        self.need_unlocked(sid)
        self._commit("design.reset", sid, rec or {}, label)

    def bookmark(self, seq: int, name: str) -> None:
        seq = int(seq)
        if not any(e["seq"] == seq for e in self.log.events()):
            raise ValueError(f"No event {seq}")
        self.log.append("bookmark", None, {"seq": seq, "name": name.strip()},
                        f"Bookmark #{seq}: {name.strip()}" if name.strip() else f"Removed bookmark #{seq}")

    def timeline(self) -> dict:
        """Every event with its lane, whether it's still in effect, and the section stats after it."""
        ev = self.log.events()
        states, greys = self._replay(ev)
        marks: dict[int, str] = {}
        for e in ev:
            if e["kind"] == "bookmark":
                marks[e["data"]["seq"]] = e["data"]["name"]
        names: dict[str, str] = {}
        out = []
        for i, e in enumerate(ev, 1):
            t = e.get("target")
            if t and t in states[i]:
                names[t] = states[i][t]["name"]
            st = states[i].get(t, {}).get("design", {}).get("stats") if t else None
            out.append({"seq": e["seq"], "t": e["t"], "kind": e["kind"], "target": t, "label": e["label"],
                        "grey": e["seq"] in greys[-1], "bookmark": marks.get(e["seq"]) or None,
                        "to_seq": e.get("data", {}).get("to_seq"),
                        "cut": st and st["cut_m3"], "fill": st and st["fill_m3"]})
        done, undone = undo_stack(ev)
        lanes = [{"id": k, "name": names.get(k, k), "alive": k in states[-1]}
                 for k in dict.fromkeys(e["target"] for e in ev if e.get("target"))]
        return {"events": out, "lanes": lanes, "can_undo": bool(done), "can_redo": bool(undone)}

    def state_at(self, seq: int, drains: bool = False) -> dict[str, dict]:
        states = self._replay()[0]
        st = states[max(0, min(int(seq), len(states) - 1))]
        return {k: copy.deepcopy(v) for k, v in st.items() if v.get("kind") == ("drain" if drains else None)}

    def import_fields(self, fields: dict[str, np.ndarray], source: str) -> list[str]:
        """EziGrade #Field polygons. A field already imported from the same file is skipped."""
        have = {(s["source"], s["name"]) for s in self.all().values()}
        return [self.add(v, name=k, source=source) for k, v in fields.items() if (source, k) not in have]

    def _need(self, sid):
        s = self.all().get(sid)
        if s is None:
            raise KeyError(f"No section {sid}")
        return s

    def write_snapshot(self) -> None:
        feats = [{"type": "Feature", "id": s["id"],
                  "properties": {"id": s["id"], "name": s["name"], "source": s["source"],
                                 "ha": round(area_m2(s["coords"]) / 1e4, 3), "event": s["seq"]},
                  "geometry": {"type": "Polygon", "coordinates": [s["coords"] + [s["coords"][0]]]}}
                 for s in self.all().values()]
        for f, s in zip(feats, self.all().values()):
            f["properties"]["locked"] = bool(s.get("locked"))
        fc = {"type": "FeatureCollection", "name": "sections",
              "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::28355"}}, "features": feats}
        tmp = self.dir / "sections.geojson.tmp"
        tmp.write_text(json.dumps(fc, indent=1))
        tmp.replace(self.dir / "sections.geojson")
        geo = lambda f: ({"type": "Polygon", "coordinates": [f["coords"] + [f["coords"][0]]]}
                         if f.get("shape", "area") == "area" else
                         {"type": "Point", "coordinates": f["coords"][0]} if len(f["coords"]) == 1 else
                         {"type": "LineString", "coordinates": f["coords"]})
        feats = [{"type": "Feature", "id": f["id"], "geometry": geo(f),
                  "properties": {k: v for k, v in f.items() if k not in ("coords", "kind")}}
                 for f in self.features().values()]
        fc = {**fc, "name": "features", "features": feats}
        tmp = self.dir / "features.geojson.tmp"
        tmp.write_text(json.dumps(fc, indent=1))
        tmp.replace(self.dir / "features.geojson")
