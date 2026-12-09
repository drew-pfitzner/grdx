"""Step 7a tests: pond fix — drain cut first, else grow a section; accept is one event."""
import numpy as np
import pytest

from grdx import pondfix
from grdx.readers import Points
from grdx.sections import Sections
from grdx.surface import Surface, inside

POND, DOWN = (400300, 6200300), (400300, 6200500)      # the surface falls north


@pytest.fixture(scope="module")
def surf():
    rng = np.random.default_rng(3)
    e, n = 400000 + rng.uniform(0, 600, 12000), 6200000 + rng.uniform(0, 600, 12000)
    x, y = e - 400000, n - 6200000
    return Surface(Points(e, n, 100 - 0.002 * y - 0.25 * np.exp(-((x - 300) ** 2 + (y - 300) ** 2) / (2 * 40 ** 2))))


def test_outline_matches_cells(surf):
    g = pondfix._window(surf, [(400200, 6200200)], 20.0, margin=150)
    m = np.zeros(g.mask.shape, bool)
    m[3:9, 4:7] = True
    m[8:12, 6:12] = True
    k = inside(pondfix.outline(m, g), g.e, g.n)
    assert (k == m).all()


def test_drain_cut_first(surf):
    r = pondfix.fix(surf, POND, DOWN, "suggest", "variable", {})
    assert r["fits"] and r["how"] == "drain"
    rep, inv = r["drain"]["report"], r["drain"]["rec"]["invert"]["z"]
    assert rep["depth_max"] <= 0.5 and abs(inv[0] - r["pond"]["floor"]) < 1e-3
    assert np.all(np.diff(inv) <= 1e-6)                  # falls all the way to the exit


def test_grows_a_section_when_drain_too_deep(surf):
    r = pondfix.fix(surf, POND, DOWN, "suggest", "variable", {"drain_max": 0.05, "max_cut": 0.15})
    assert r["fits"] and r["how"] == "section" and "drain cut won't do" in r["drain_try"]
    sec = r["section"]
    assert inside(sec["coords"], [POND[0]], [POND[1]])[0]
    full = pondfix.solve_full(surf, r)
    assert full["fits"] and full["rec"]["stats"]["max_cut"] <= 0.15 + 1e-3
    assert pondfix.drains_to(full["rec"], full["grid"], full["design"], POND, DOWN, r["limits"]) == ""


@pytest.mark.parametrize("mode", ["drain", "plane"])
def test_fit_modes(surf, mode):
    r = pondfix.fix(surf, POND, DOWN, "fit", mode, {"max_cut": 0.3})
    assert r["fits"] and r["how"] == "section" and "drain" not in r


def test_cant_be_done_says_why(surf):
    r = pondfix.fix(surf, POND, DOWN, "fit", "variable", {"max_cut": 0.01, "max_fill": 0.01, "grow_max": 60})
    assert not r["fits"] and len(r["tried"]) == 3
    assert r["whynot"]["fixes"]


def test_exit_in_pond_refused(surf):
    with pytest.raises(ValueError, match="inside the pond"):
        pondfix.fix(surf, POND, (POND[0] + 5, POND[1]), "suggest", "variable", {})


def test_accept_is_one_event(tmp_path, surf):
    S = Sections(tmp_path)
    r = pondfix.fix(surf, POND, DOWN, "fit", "variable", {"max_cut": 0.15})
    full = pondfix.solve_full(surf, r)
    sid = S.add_designed(full["coords"], "Pond fix 1", full["rec"], full["grid"], full["design"], "Pond fix")
    ev = S.log.events()
    assert len(ev) == 1 and ev[0]["kind"] == "section.add"
    s = S.all()[sid]
    assert s["source"] == "pond fix" and s["design"]["method"] == "lp"
    assert (tmp_path / "history" / "grids" / s["design"]["grid"]).exists()
    assert S.undo() and sid not in S.all()


# ---------- Step 9d: pond fix on the design ----------

def test_on_design_finds_the_pond_on_the_finished_ground(surf):
    # the finished ground: natural with a new 15 cm hollow dug 150 m west of the natural pond
    def ground(e, n):
        x, y = np.asarray(e) - 400150, np.asarray(n) - 6200300
        return surf.height(e, n) - 0.15 * np.exp(-(x ** 2 + y ** 2) / (2 * 30 ** 2))
    with pytest.raises(ValueError, match="No pond there"):
        pondfix.fix(surf, (400150, 6200300), (400150, 6200500))          # not a pond on natural
    r = pondfix.fix(surf, (400150, 6200300), (400150, 6200500), ground=ground)
    assert r["on"] == "design" and r["fits"] and r["how"] == "drain"
    assert r["drain"]["rec"]["on"] == "design"


def test_on_design_never_grows_over_a_designed_section(surf):
    with pytest.raises(ValueError, match="inside S9"):                    # pond inside a design: no section
        pondfix.fix(surf, POND, DOWN, "fit", "variable", {"max_cut": 0.15}, ground=surf.height,
                    avoid=[("S9", [[400200, 6200200], [400400, 6200200], [400400, 6200400], [400200, 6200400]])])
    west = [[400000, 6200000], [400262, 6200000], [400262, 6200600], [400000, 6200600]]   # just west of the pond
    r = pondfix.fix(surf, POND, DOWN, "fit", "variable", {"max_cut": 0.15}, ground=surf.height, avoid=[("S9", west)])
    q = np.asarray(r["section"]["coords"])
    assert r["fits"] and q[:, 0].min() >= 400262 - 1e-6                  # stops at the design's edge
    free = pondfix.fix(surf, POND, DOWN, "fit", "variable", {"max_cut": 0.15}, ground=surf.height)
    assert np.asarray(free["section"]["coords"])[:, 0].min() < 400262    # without it, it would have gone there


def test_carve_cuts_a_narrow_drain_into_the_grid():
    from types import SimpleNamespace
    from grdx import channel
    E, N = np.meshgrid(np.arange(0, 100, 5.0), np.arange(0, 100, 5.0))
    z = np.where((N > 40) & (N < 60), 1.0, 0.0)                         # a bank across the middle
    g = SimpleNamespace(e=E, n=N, z=z.copy(), mask=np.ones(z.shape, bool), spacing=5.0)
    xs = {"ch": np.array([0.0, 100.0]), "e": np.array([52.0, 53.0]), "n": np.array([0.0, 100.0]),
          "invert": np.array([0.2, -0.2])}                                # a drain line between cell centres
    channel.carve(g, [({}, xs)])
    bank = (N > 40) & (N < 60)
    assert (g.z[bank].min() < 0.1) and (g.z[bank] < 1).sum() >= 3        # a way through the bank
    assert (g.z <= z).all()                                              # only ever lowers
