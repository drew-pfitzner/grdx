"""Step 9c: flat-shaded triangles for the Natural / Design / Difference maps."""
import numpy as np
from scipy.spatial import Delaunay

from grdx.surface import tin_view


def _tin(zf):
    x, y = np.meshgrid(np.arange(0, 100, 10.0), np.arange(0, 100, 10.0))
    x, y = x.ravel(), y.ravel()
    return x, y, zf(x, y), Delaunay(np.column_stack([x, y])).simplices


def test_flat_ground_is_shade_one():
    x, y, z, t = _tin(lambda x, y: np.full_like(x, 150.0))
    v = tin_view(x, y, z, t)
    assert np.allclose(v["shade"], 1.0) and np.allclose(v["mean"], 150.0)


def test_slope_facing_the_light_is_brighter():
    # ground rising to the south-east faces the NW light; rising to the NW faces away
    x, y, z, t = _tin(lambda x, y: 150 + 0.01 * (x - y))
    lit = tin_view(x, y, z, t, k=20)["shade"]
    x, y, z, t = _tin(lambda x, y: 150 - 0.01 * (x - y))
    dark = tin_view(x, y, z, t, k=20)["shade"]
    assert (lit > 1).all() and (dark < 1).all()


def test_fixed_stretch_is_kept():
    x, y, z, t = _tin(lambda x, y: 150 + 0.001 * x)
    assert tin_view(x, y, z, t, k=7.5)["k"] == 7.5
    assert tin_view(x, y, z, t)["k"] > 0
