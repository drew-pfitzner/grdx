"""Step 2 tests: TIN + bearing grid, section polygons through the event log, EziGrade #Field import."""
import json
import time

import numpy as np
import pytest

from grdx import project
from grdx.readers import Points, read_ezigrade, read_path
from grdx.sections import Sections, area_m2
from grdx.surface import Surface, inside, make_grid, plane_fit

S = project.SURVEY_DIR
need = pytest.mark.skipif(not S.exists(), reason="WPN survey folder not on this machine")


def plane_points(bearing=135.0, fall=0.002, size=400, k=3000):
    """Random points on a plane falling `fall` (m/m) towards `bearing`."""
    rng = np.random.default_rng(1)
    e, n = 400000 + rng.uniform(0, size, k), 6200000 + rng.uniform(0, size, k)
    t = np.radians(bearing)
    z = 100 - fall * ((e - 400000) * np.sin(t) + (n - 6200000) * np.cos(t))
    return Points(e, n, z)


def test_plane_bearing_and_grid():
    surf = Surface(plane_points())
    sq = [(400050, 6200050), (400350, 6200050), (400350, 6200350), (400050, 6200350)]
    f = plane_fit(surf, sq)
    assert abs(f["bearing"] - 135) < 0.01 and abs(f["fall_pct"] - 0.2) < 1e-4
    g = make_grid(surf, sq, spacing=5)
    assert abs(g.area_m2 - 300 * 300) / 9e4 < 0.02          # cells cover the polygon area
    assert np.all(np.isfinite(g.z[g.mask]))
    # Down a grid row (u axis) the height falls by spacing × fall every cell
    row = g.z[g.nv // 2][g.mask[g.nv // 2]]
    assert np.allclose(np.diff(row), -5 * 0.002, atol=1e-6)


def test_inside_concave():
    L = [(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)]
    assert inside(L, np.array([2, 8, 8]), np.array([8, 2, 8])).tolist() == [True, True, False]


def test_log_replay(tmp_path):
    s = Sections(tmp_path)
    a = s.add([(0, 0), (100, 0), (100, 100), (0, 100)], name="A")
    b = s.add([(0, 0), (50, 0), (50, 50)])
    s.edit(a, [(0, 0), (200, 0), (200, 100), (0, 100)])
    s.rename(b, "Tri")
    s.delete(b)
    c = s.add([(0, 0), (1, 0), (1, 1)])
    assert c == "S3"                                       # ids are never reused
    st = s.all()
    assert list(st) == ["S1", "S3"] and area_m2(st["S1"]["coords"]) == 20000
    ev = s.log.events()
    assert [e["seq"] for e in ev] == list(range(1, 7))     # one line per edit, nothing rewritten
    gj = json.loads((tmp_path / "sections.geojson").read_text())
    assert [f["id"] for f in gj["features"]] == ["S1", "S3"] and gj["features"][0]["properties"]["ha"] == 2.0
    with open(s.log.path, "a") as f:                       # a crash mid-write leaves a broken last line
        f.write('{"seq": 7, "ki')
    assert len(Sections(tmp_path).log.events()) == 6


@need
def test_wpn_fields_grid(tmp_path):
    ez = read_ezigrade(S / "test design export.ezigrade")
    s = Sections(tmp_path)
    ids = s.import_fields(ez.fields, "test design export.ezigrade")
    assert len(ids) == 3
    assert s.import_fields(ez.fields, "test design export.ezigrade") == []   # second import skips
    ha = sum(area_m2(x["coords"]) for x in s.all().values()) / 1e4
    assert 33 < ha < 34.5

    t = time.perf_counter()
    surf = Surface(read_path(S / "WPN Survey.path"))
    t_tin = time.perf_counter() - t
    for x in s.all().values():
        t = time.perf_counter()
        g = make_grid(surf, x["coords"], spacing=5)
        dt = time.perf_counter() - t
        assert dt < 1.0, f"{x['name']} grid took {dt:.2f}s"
        assert abs(g.area_m2 - area_m2(x["coords"])) / area_m2(x["coords"]) < 0.03
        assert np.all(np.isfinite(g.z[g.mask]))             # edge cells filled from nearest point
        assert g.edge.sum() / g.cells < 0.05
    assert t_tin < 2.0


def test_job_ratio(tmp_path):
    s = Sections(tmp_path)
    ids = [s.add([(0, 0), (10, 0), (10, 10)], name=n) for n in "ABC"]
    st = s._replay()[0][-1]
    for i, r in zip(ids, (1.3, 1.3, 1.4)):                 # designs as saved, without a solve
        st[i]["design"] = {"ratio": r, "stats": {"cut_m3": 1, "fill_m3": 1}}
    mix = s.ratio_mix()
    assert mix["ratio"] == 1.3 and not mix["set"] and [x["name"] for x in mix["differ"]] == ["C"]
    assert s.use_job_ratio() == ["S3"]
    c = s.all()["S3"]["design"]
    assert c["ratio"] == 1.3 and c["stale"]
    s.set_job_ratio(1.35)
    assert s.ratio_mix()["set"] and s.job()["ratio"] == 1.35
    assert list(s.all()) == ids                            # the job item is not a section
    assert any(l["id"] == "JOB" and l["name"] == "Job" for l in s.timeline()["lanes"])
    assert json.loads((tmp_path / "project.json").read_text())["ratio"] == 1.35
