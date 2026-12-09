"""Step 4b tests: restore one section or the whole job, undo/redo, reset to natural, bookmarks, greying."""
import numpy as np

from grdx import design as plane
from grdx.readers import Points
from grdx.sections import Sections
from grdx.surface import Surface

SQ = [[400050, 6200050], [400350, 6200050], [400350, 6200350], [400050, 6200350]]
SQ2 = [[400050, 6200400], [400350, 6200400], [400350, 6200600], [400050, 6200600]]


def surf():
    rng = np.random.default_rng(2)
    e, n = 400000 + rng.uniform(0, 400, 4000), 6200000 + rng.uniform(0, 700, 4000)
    z = 100 - 0.002 * (e - 400000) + 0.05 * np.sin((n - 6200000) / 30)      # bumpy, so designs cut and fill
    return Surface(Points(e, n, z))


def solve(S, sf, sid, **kw):
    rec, g, d = plane.solve(sf, S.all()[sid]["coords"], {"method": "plane", **kw})
    S.set_design(sid, rec, g, d)
    return rec


def test_restore_section_keeps_others(tmp_path):
    S, sf = Sections(tmp_path), surf()
    a, b = S.add(SQ, "A"), S.add(SQ2, "B")
    solve(S, sf, a, main_pct=0.1)
    mark = S.log.events()[-1]["seq"]
    solve(S, sf, a, main_pct=0.3)
    solve(S, sf, b, main_pct=0.2)
    S.restore_section(a, mark)
    s = S.all()
    assert s[a]["design"]["main_pct"] == 0.1 and s[b]["design"]["main_pct"] == 0.2
    tl = S.timeline()
    grey = {e["seq"] for e in tl["events"] if e["grey"]}
    assert grey == {mark + 1}                       # A's 0.3 % solve is greyed, B's is not
    S.undo()                                        # undo the restore
    assert S.all()[a]["design"]["main_pct"] == 0.3 and not any(e["grey"] for e in S.timeline()["events"][:5])


def test_restore_job_and_redo(tmp_path):
    S, sf = Sections(tmp_path), surf()
    a = S.add(SQ, "A")
    first = S.log.events()[-1]["seq"]
    S.add(SQ2, "B")
    solve(S, sf, a)
    S.delete(a)
    assert list(S.all()) == ["S2"]
    S.restore_job(first)                            # only A, no design, B gone
    assert list(S.all()) == [a] and "design" not in S.all()[a]
    S.restore_job(4)                                # forward again to just after #4, the delete
    assert list(S.all()) == ["S2"]
    S.restore_section(a, 3)                         # bring back the deleted A with its design
    assert S.all()[a]["design"]["stats"]["cut_m3"] > 0
    n = len(S.all())
    S.undo(); assert len(S.all()) == n - 1
    S.redo(); assert len(S.all()) == n
    S.undo(); S.undo(); S.undo()
    assert list(S.all()) == ["S2"]                  # back past both job restores to after the delete
    assert len(S.log.events()) == 12                # nothing was ever removed from the log


def test_undo_chain_from_start(tmp_path):
    S = Sections(tmp_path)
    S.add(SQ, "A"); S.rename("S1", "Alpha")
    S.undo(); assert S.all()["S1"]["name"] == "A"
    S.undo(); assert S.all() == {}
    assert S.undo() is False
    S.redo(); S.redo(); assert S.all()["S1"]["name"] == "Alpha"
    assert S.redo() is False
    S.undo(); S.add(SQ2)                            # a new edit clears redo
    assert S.redo() is False


def test_reset_to_natural(tmp_path):
    S, sf = Sections(tmp_path), surf()
    a = S.add(SQ, "A")
    rec = solve(S, sf, a, main_pct=0.0)
    poly = {"poly": [[400050, 6200050], [400200, 6200050], [400200, 6200350], [400050, 6200350]]}
    new, g, d = plane.with_reset(sf, SQ, rec, poly)
    S.reset_design(a, new, "half")
    left = plane.area_mask(poly, g.e, g.n) & g.mask
    assert np.allclose(d[left], g.z[left]) and not np.allclose(d[~left & g.mask], g.z[~left & g.mask])
    assert new["stats"]["cut_m3"] + new["stats"]["fill_m3"] < rec["stats"]["cut_m3"] + rec["stats"]["fill_m3"]
    g2, d2 = plane.rebuild(sf, SQ, S.all()[a]["design"])      # survives replay
    assert np.allclose(d2[g2.mask], d[g.mask])
    brush = {"line": [[400300, 6200100], [400300, 6200300]], "r": 12}
    new2, g, d = plane.with_reset(sf, SQ, new, brush)
    assert len(new2["resets"]) == 2
    S.reset_design(a, None, "whole")
    assert "design" not in S.all()[a]
    S.undo(); assert S.all()[a]["design"]["resets"] == [poly]


def test_bookmarks(tmp_path):
    S = Sections(tmp_path)
    S.add(SQ, "A"); S.add(SQ2, "B")
    S.bookmark(1, "before B")
    tl = S.timeline()
    assert tl["events"][0]["bookmark"] == "before B" and [l["name"] for l in tl["lanes"]] == ["A", "B"]
    S.undo()                                        # bookmarks are skipped by undo: this undoes "add B"
    assert list(S.all()) == ["S1"]
