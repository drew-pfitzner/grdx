"""Step 6b: the "why not" report. Every fix it offers must give a design when applied."""
import time

import numpy as np
import pytest

from grdx import design as plane
from grdx import whynot
from grdx.lpgrid import NoAnswer
from test_lp import SQ, surf_of, wavy

LP = {"method": "lp", "bearing": 0.0, "spacing": 5.0}


def applies(s, poly, settings, fixes):
    for f in fixes:
        plane.solve(s, poly, {**settings, **f["set"]})       # raises NoAnswer if the fix isn't enough


def test_fits_says_so():
    assert whynot.explain(surf_of(wavy), SQ, LP) == {"fits": True}


def test_tight_slope_and_cut():
    s = surf_of(wavy)                         # falls ~0.2 % north
    st = {**LP, "main_min": 0.6, "max_cut": 0.05, "max_fill": 0.05}
    with pytest.raises(NoAnswer):
        plane.solve(s, SQ, st)
    r = whynot.explain(s, SQ, st)
    keys = [f["key"] for f in r["fixes"]]
    assert not r["fits"] and "main_min" in keys and keys == [f["key"] for f in sorted(r["fixes"], key=lambda f: f["rel"])]
    mm = next(f for f in r["fixes"] if f["key"] == "main_min")
    assert 0 < mm["set"]["main_min"] < 0.6
    applies(s, SQ, st, r["fixes"])
    cut = next((f for f in r["fixes"] if f["key"] == "max_cut"), None)
    if cut:
        assert cut["set"]["max_cut"] > 0.05 and cut.get("strip") and len(cut["strip"]["en"]) > 0


def test_import_when_all_fill():
    s = surf_of(wavy)                         # natural tops out near 100.15: a 100.5 floor is all fill
    st = {**LP, "min_z": 100.5, "max_cut": 0.1}
    r = whynot.explain(s, SQ, st)
    imp = next(f for f in r["fixes"] if f["key"] == "import")
    assert imp["set"]["import_m3"] > 0 and imp["text"].startswith("Bring in")
    assert any(f["key"] == "min_z" for f in r["fixes"])
    applies(s, SQ, st, r["fixes"])


def test_divert_uphill_offers_a_move_or_a_limit():
    s = surf_of(wavy)                         # water wants to go north; send it to the high south edge, held at natural
    st = {"method": "drain", "spacing": 5.0, "max_cut": 0.05, "max_fill": 0.05, "drain_min": 0.05,
          "exits": [{"e": 400200.0, "n": 6200052.0, "below": 0.0}]}
    t = time.perf_counter()
    r = whynot.explain(s, SQ, st)
    assert not r["fits"] and r["fixes"] and time.perf_counter() - t < 15
    applies(s, SQ, st, r["fixes"])


def test_move_exit_downhill():
    s = surf_of(wavy)
    st = {"method": "drain", "spacing": 5.0, "max_cut": 0.2, "max_fill": 0.2, "drain_min": 0.05,
          "exits": [{"e": 400200.0, "n": 6200052.0, "below": 0.0}]}
    r = whynot.explain(s, SQ, st)
    mv = next(f for f in r["fixes"] if f["key"] == "move")
    assert "north" in mv["text"] and mv["set"]["exits"][0]["n"] > 6200200
    applies(s, SQ, st, [mv])
