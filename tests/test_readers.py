"""Step 1 test: readers give the right point counts on the real WPN survey (read-only)."""
import numpy as np
import pytest

from grdx import project
from grdx.readers import read_cdsdat, read_ezigrade, read_path

S = project.SURVEY_DIR
need = pytest.mark.skipif(not S.exists(), reason="WPN survey folder not on this machine")


@need
def test_path():
    p = read_path(S / "WPN Survey.path")
    assert len(p) == 22341
    assert p.run.max() + 1 == 6
    assert (p.e[0], p.n[0], p.z[0]) == (413171.618, 6234683.957, 157.351)


@need
def test_ezigrade():
    p = read_ezigrade(S / "test design export.ezigrade")
    assert len(p) == 34145
    assert list(p.fields) == ["field0", "field1", "field2"]
    assert p.fields["field1"].shape == (5, 2)
    assert np.allclose(p.fields["field1"][0], p.fields["field1"][-1])     # closed ring


@need
def test_cdsdat_matches_ezigrade():
    c = read_cdsdat(S / "wpn survey.cdsdat")
    g = read_ezigrade(S / "test design export.ezigrade")
    assert len(c) == 34145
    assert np.array_equal(c.pt, g.pt)
    assert np.allclose(c.e, g.e, atol=1e-3) and np.allclose(c.n, g.n, atol=1e-3)
    assert np.allclose(c.z, g.z, atol=2e-3)                               # float32 in the job file


@need
def test_project_roundtrip(tmp_path):
    d = project.create("WPN", S / "WPN Survey.path", root=tmp_path)
    for s in project.SUBDIRS:
        assert (d / s).is_dir()
    p = project.load_points(d)
    assert len(p) == 22341 and p.run.max() == 5
