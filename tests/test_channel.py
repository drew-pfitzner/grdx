"""Step 6c: drawn drains — best-fit invert, cross sections, banks, merge, drain as exit, event log."""
import time

import numpy as np
import pytest

from grdx import channel
from grdx import design as plane
from grdx import drain
from grdx.readers import Points
from grdx.sections import Sections, replay
from grdx.surface import Surface


def plane_ground(fall=0.002, cross=0.0):
    """Ground falling east at `fall`, and north at `cross`."""
    return lambda e, n: 100 - fall * (np.asarray(e) - 400000) - cross * (np.asarray(n) - 6200000)


PATH = [[400000, 6200000], [400400, 6200000]]          # 400 m, flowing east (downhill)


def rec_of(**kw):
    r = channel.new(PATH, "T")
    r["profile"] = {**r["profile"], **kw.pop("profile", {})}
    if "shape" in kw:
        r["shapes"] = [{**channel.SHAPE, **kw.pop("shape")}]
    r.update(kw)
    return r


def solved(r, base):
    ch, z = channel.best_fit(r, base)
    r["invert"] = {"ch": ch.tolist(), "z": z.tolist()}
    return r, channel.sections(r, base)


def test_best_fit_follows_ground_at_min_depth():
    base = plane_ground(0.002)
    r, xs = solved(rec_of(profile={"min_grade": 0.05, "min_depth": 0.4}), base)
    depth = xs["ground"] - xs["invert"]
    assert np.allclose(depth, 0.4, atol=1e-6)            # ground already falls faster than min grade
    # flat ground: the invert has to fall at the min grade, starting at min depth at the inlet
    r, xs = solved(rec_of(profile={"min_grade": 0.1, "min_depth": 0.3}), plane_ground(0.0))
    gr = -np.diff(xs["invert"]) / np.diff(xs["ch"]) * 100
    assert gr.min() > 0.1 - 1e-6 and abs(xs["invert"][0] - 99.7) < 1e-6


def test_pins_inlet_outlet_and_smoothing():
    base = plane_ground(0.002)
    r, xs = solved(rec_of(profile={"inlet_z": 99.5, "outlet_z": 98.6, "pins": [[200, 98.9]], "min_grade": 0.05}), base)
    assert abs(xs["invert"][0] - 99.5) < 1e-6 and abs(xs["invert"][-1] - 98.6) < 1e-6
    assert abs(np.interp(200, xs["ch"], xs["invert"]) - 98.9) < 1e-6
    # bumpy ground + smoothing: grade changes stay inside the limit
    bump = lambda e, n: plane_ground(0.002)(e, n) + 0.15 * np.sin((np.asarray(e) - 400000) / 25)
    r, xs = solved(rec_of(profile={"smooth": 0.5, "min_depth": 0.3}), bump)
    g = -np.diff(xs["invert"]) / np.diff(xs["ch"]) * 100
    assert np.abs(np.diff(g)).max() <= 0.5 * 2 / 100 + 1e-6      # 0.5 %/100 m over 2 m stations


def test_no_answer_says_why():
    with pytest.raises(ValueError, match="under the 0.1 % min grade"):
        channel.best_fit(rec_of(profile={"inlet_z": 99, "outlet_z": 99.5, "min_grade": 0.1}), plane_ground())


def test_cross_section_areas():
    base = plane_ground(0.002)
    # trapezoid, base 1 m, batters 1:3, 0.5 m deep on flat-across ground: A = b·d + m·d² = 0.5 + 0.75
    r, xs = solved(rec_of(profile={"min_depth": 0.5}, shape={"type": "trap", "base": 1, "bl": 3, "br": 3}), base)
    assert np.allclose(xs["cut_a"], 1.25, rtol=0.03)
    assert np.allclose(xs["lt"] + xs["rt"], 4.0, atol=0.3)      # top width b + 2·m·d
    rep = channel.report(r, xs)
    assert abs(rep["cut_m3"] - 1.25 * 400) < 15 and rep["fill_m3"] == 0
    # V: m·d²; box: b·d
    _, xs = solved(rec_of(profile={"min_depth": 0.5}, shape={"type": "v", "bl": 4, "br": 2}), base)
    assert np.allclose(xs["cut_a"], 3 * 0.25, rtol=0.05)
    _, xs = solved(rec_of(profile={"min_depth": 0.5}, shape={"type": "box", "base": 2}), base)
    assert np.allclose(xs["cut_a"], 1.0, rtol=0.15)             # walls land on the 0.25 m sample step
    # fixed width: the batter stops at 3 m wide, so less cut than batter-to-field on a cross slope
    _, a = solved(rec_of(profile={"min_depth": 0.5}, shape={"base": 1, "bl": 3, "br": 3}), plane_ground(0.002, 0.05))
    _, b = solved(rec_of(profile={"min_depth": 0.5}, shape={"base": 1, "bl": 3, "br": 3, "edge": "width", "width": 3}),
                  plane_ground(0.002, 0.05))
    assert (b["lt"] + b["rt"]).max() <= 3.0 + 0.3 and b["cut_a"].mean() < a["cut_a"].mean()


def test_banks_and_shape_blend():
    base = plane_ground(0.002)
    bank = {"on": True, "h": 0.5, "top": 1.0, "batter": 3.0, "gap": 1.0}
    r, xs = solved(rec_of(profile={"min_depth": 0.5}, shape={"base": 1, "bl": 3, "br": 3, "bank_r": bank}), base)
    assert np.allclose(xs["fill_a"], 0.5 * (1.0 + 0.5 * 3), rtol=0.05)   # h·(top + h·batter)
    # shape keyframes: base 1 m at ch 0 → 3 m at ch 400, so 2 m halfway
    r = rec_of(profile={"min_depth": 0.5})
    r["shapes"] = [{**channel.SHAPE, "ch": 0, "base": 1}, {**channel.SHAPE, "ch": 400, "base": 3, "type": "box"}]
    sh = channel.shape_at(r["shapes"], np.array([0, 200, 399, 400]))
    assert np.allclose(sh["base"][:2], [1, 2]) and list(sh["type"]) == ["trap", "trap", "trap", "box"]


def test_burn_matches_cross_sections():
    base = plane_ground(0.002, 0.01)
    bank = {"on": True, "h": 0.4, "top": 1.0, "batter": 2.0, "gap": 1.0}
    r, xs = solved(rec_of(profile={"min_depth": 0.6}, shape={"base": 1.5, "bl": 3, "br": 2, "bank_l": bank}), base)
    rep = channel.report(r, xs)
    E, N = np.meshgrid(np.arange(400020, 400380, 0.25), np.arange(6199970, 6200030, 0.25))
    z = base(E, N)
    d = channel.burn(r, xs, E, N, z)
    cut = np.maximum(z - d, 0).sum() * 0.0625
    fill = np.maximum(d - z, 0).sum() * 0.0625
    L = 360 / 400
    assert abs(cut - rep["cut_m3"] * L) / (rep["cut_m3"] * L) < 0.03
    assert abs(fill - rep["fill_m3"] * L) / (rep["fill_m3"] * L) < 0.05
    far = np.abs(N - 6200000) > 30
    assert np.allclose(d[far], z[far])                          # nothing changes away from the drain


def test_speed_long_drain():
    base = plane_ground(0.001)
    r = channel.new([[400000 + 10 * i, 6200000 + 300 * np.sin(i / 20)] for i in range(201)], "long")
    t = time.time()
    r, xs = solved(r, base)
    rep = channel.report(r, xs)
    assert time.time() - t < 1.0 and rep["length_m"] > 2000


def surf():
    rng = np.random.default_rng(3)
    e, n = 400000 + rng.uniform(0, 400, 5000), 6200000 + rng.uniform(0, 400, 5000)
    z = 100 - 0.002 * (e - 400000) + 0.03 * np.sin((n - 6200000) / 40)
    return Surface(Points(e, n, z))


SQ = [[400050, 6200050], [400350, 6200050], [400350, 6200350], [400050, 6200350]]


def test_event_log_and_timeline(tmp_path):
    S = Sections(tmp_path)
    sid = S.add(SQ, "Sq")
    did = S.add_drain(channel.new(PATH, "D"))
    assert did == "D1" and list(S.all()) == [sid] and list(S.drains()) == ["D1"]
    S.set_drain(did, {"shapes": [{**channel.SHAPE, "base": 2}]}, "wider")
    S.set_drain(did, {"name": "Main drain"}, "rename")
    assert S.drains()[did]["shapes"][0]["base"] == 2 and S.drains()[did]["name"] == "Main drain"
    S.restore_section(did, 2)                                   # back to as added
    assert S.drains()[did]["shapes"][0]["base"] == 1.0 and S.drains()[did]["name"] == "D"
    assert [l["id"] for l in S.timeline()["lanes"]] == [sid, did]
    S.delete_drain(did)
    assert S.drains() == {} and sid in S.all()
    S.undo()
    assert did in S.drains()
    assert "D1" not in [f["properties"]["id"] for f in __import__("json").loads((tmp_path / "sections.geojson").read_text())["features"]]


def test_drain_as_exit():
    sf = surf()
    # a drain across the middle of the square, running north (cross the fall): the field must fall into it
    r = channel.new([[400200, 6200000], [400200, 6200400]], "X")
    r["id"] = "D1"
    ex = channel.as_exits(r, SQ, 20.0)
    assert len(ex) >= 30 and all(x["drain"] == "D1" for x in ex)
    rec, g, d = plane.solve(sf, SQ, {"method": "drain", "spacing": 5.0, "exits": ex})
    assert rec["drains"]["ok"]
    with pytest.raises(ValueError, match="doesn't touch"):
        channel.as_exits({**r, "path": [[401000, 6200000], [401000, 6200400]]}, SQ)


def test_drain_line_exit_at_its_floor():
    """12a: a drain with a floor, down a valley that runs through the middle of the knot squares. The field
    falls into it from both sides, stays its min depth above the floor, and the finished ground (drain cut in)
    has no ponds."""
    from grdx.water import Water
    rng = np.random.default_rng(5)
    e, n = 400000 + rng.uniform(0, 400, 6000), 6200000 + rng.uniform(0, 400, 6000)
    sf = Surface(Points(e, n, 100 - 0.002 * (e - 400000) + 0.004 * np.abs(n - 6200203)))
    r = channel.new([[400000, 6200203], [400400, 6200203]], "V")
    r["id"] = "D1"
    ch, z = channel.best_fit(r, sf.height)
    r["invert"] = {"ch": ch.tolist(), "z": z.tolist()}
    ex = channel.as_exits(r, SQ, 20.0)
    assert all(x["floor"] is not None and x["depth"] == 0.3 for x in ex)
    t = time.perf_counter()
    rec, g, d = plane.solve(sf, SQ, {"method": "drain", "spacing": 5.0, "exits": ex})
    assert time.perf_counter() - t < 5
    assert rec["drains"]["ok"] and rec["knots"] > 16 * 16                   # free cells by the drain
    lc, least = drain.line(g, ex, 20.0)
    assert len(lc) > 50 and (d.ravel()[lc] >= least - 1e-3).all()
    xs = channel.sections(r, sf.height)
    g.z[g.mask] = channel.burn(r, xs, g.e[g.mask], g.n[g.mask], d[g.mask])     # the finished ground
    channel.carve(g, [(r, xs)])
    assert Water(g.z, g.mask, g.spacing).ponds()[1] == []


def test_drain_floor_solved_with_the_field():
    """12b: the same valley, with the drain floor solved in the LP: it keeps its min grade, min and max
    depth and a held outlet, the field stays its min depth above it, it moves less dirt than the fixed
    floor (12a), and saving it is one event that moves the drain's floor too."""
    rng = np.random.default_rng(5)
    e, n = 400000 + rng.uniform(0, 400, 6000), 6200000 + rng.uniform(0, 400, 6000)
    sf = Surface(Points(e, n, 100 - 0.002 * (e - 400000) + 0.004 * np.abs(n - 6200203)))
    r = channel.new([[400000, 6200203], [400400, 6200203]], "V")
    r["id"] = "D1"
    r["profile"] = {"max_depth": 0.8, "outlet_z": 98.6}
    ch, z = channel.best_fit(r, sf.height)
    r["invert"] = {"ch": ch.tolist(), "z": z.tolist()}
    ex = channel.as_exits(r, SQ, 20.0)
    st = {"method": "drain", "spacing": 5.0, "exits": ex}
    fixed, _, _ = plane.solve(sf, SQ, st)
    rec, g, d = plane.solve(sf, SQ, {**st, "_floor": channel.floor_spec(r, sf.height, 5.0)})
    fl = rec["drain_floor"]
    f, fch = np.array(fl["z"]), np.array(fl["ch"])
    assert rec["drains"]["ok"] and abs(f[-1] - 98.6) < 1e-4
    assert (-np.diff(f) / np.diff(fch) * 100 >= 0.05 - 1e-4).all()
    assert 0.3 - 1e-3 <= fl["depth_min"] and fl["depth_max"] <= 0.8 + 1e-3
    lc, _ = drain.line(g, ex, 20.0)
    c, _ = channel.locate(r["path"], g.e.ravel()[lc], g.n.ravel()[lc])
    assert (d.ravel()[lc] >= np.interp(c, fch, f) + 0.3 - 1e-3).all()
    xs = channel.sections({**r, "invert": {"ch": fl["ch"], "z": fl["z"]}}, sf.height)
    old = channel.report(r, channel.sections(r, sf.height))["cut_m3"]
    both = lambda a, b: a["stats"]["cut_m3"] + a["stats"]["fill_m3"] + b
    assert both(rec, fl["cut_m3"]) < both(fixed, old)
    # one event: the design, and the drain's new floor with it
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        secs = Sections(Path(tmp))
        did = secs.add_drain({k: v for k, v in r.items() if k != "id"})
        sid = secs.add(SQ, "S")
        rec["drain_floor"] = {**fl, "id": did, "stats": channel.report(r, xs)}
        n0 = len(secs.log.events())
        secs.set_design(sid, rec, g, d)
        assert len(secs.log.events()) == n0 + 1
        st = replay(secs.log.events())
        assert st[did]["invert"]["z"] == fl["z"] and "_drain" not in st[sid]["design"]


# ---------- Invert modes, fill under the floor, route ----------

def test_modes_straight_ends_balance():
    bump = lambda e, n: plane_ground(0.002)(e, n) + 0.2 * np.sin((np.asarray(e) - 400000) / 40)
    shape = {"type": "trap", "base": 36, "bl": 20, "br": 20}
    r, xs = solved(rec_of(profile={"mode": "straight", "min_depth": 0.1}, shape=shape), bump)
    g = -np.diff(xs["invert"]) / np.diff(xs["ch"])
    assert np.ptp(g) < 1e-6                                       # one grade the whole way
    r, xs = solved(rec_of(profile={"mode": "ends", "min_depth": 0.2}, shape=shape), bump)
    assert abs(xs["ground"][0] - xs["invert"][0] - 0.2) < 1e-3 and abs(xs["ground"][-1] - xs["invert"][-1] - 0.2) < 1e-3
    assert np.ptp(-np.diff(xs["invert"]) / np.diff(xs["ch"])) < 1e-6
    r, xs = solved(rec_of(profile={"mode": "balance", "ratio": 1.4}, shape=shape), bump)
    rep = channel.report(r, xs)
    assert rep["fill_m3"] > 100 and abs(rep["cut_m3"] - 1.4 * rep["fill_m3"]) < 0.01 * rep["cut_m3"]
    assert abs(rep["spare_m3"]) < 0.01 * rep["cut_m3"]            # spare spoil uses the drain's ratio


def test_raised_floor_is_fill_with_batters_down():
    r, xs = solved(rec_of(profile={"inlet_z": 100.3, "outlet_z": 99.5, "min_depth": 0, "min_grade": 0},
                          shape={"type": "trap", "base": 4, "bl": 2, "br": 2}), plane_ground(0.0))
    i = 0                                                         # 0.3 m above flat ground at the inlet
    assert abs(xs["fill_a"][i] - (4 * 0.3 + 2 * 0.3 * 0.3)) < 0.05 and xs["cut_a"][i] < 1e-6


def test_route_finds_the_valley():
    # flat-ish ground with a 30 m wide gully bowing 80 m north of the straight line between the ends
    def ground(e, n):
        e, n = np.asarray(e, float) - 400000, np.asarray(n, float) - 6200000
        mid = 80 * np.sin(np.pi * np.clip(e / 400, 0, 1))
        return 100 - 0.001 * e + np.where(np.abs(n - mid) < 15, -0.6, 0.0)
    r = rec_of(shape={"type": "trap", "base": 4, "bl": 3, "br": 3}, profile={"min_depth": 0.3})
    path = channel.route(r, ground)
    assert path[0] == PATH[0] and path[-1] == PATH[-1] and len(path) < 40
    p = np.asarray(path)
    north = np.interp(200, p[:, 0] - 400000, p[:, 1] - 6200000)
    assert abs(north - 80) < 15
