import numpy as np

from grdx import contour


def test_cone_contour_is_one_closed_ring():
    y, x = np.mgrid[0:41, 0:41] * 1.0
    Z = 10 - np.hypot(x - 20, y - 20) * 0.1           # a cone, 1 m higher every 10 m in
    seg = contour.segments(Z, 0.0, 0.0, 1.0, 9.0)       # the ring 10 m out
    r = np.hypot(seg[:, 0] - 20, seg[:, 1] - 20)
    assert len(seg) > 40 and np.allclose(r, 10, atol=0.05)
    ls = contour.lines(seg)
    assert len(ls) == 1 and np.allclose(ls[0][0], ls[0][-1], atol=1e-6)   # joined all the way round
    assert list(contour.levels(8.97, 10.0, 0.25)) == [9.0, 9.25, 9.5, 9.75, 10.0]


def test_nan_cells_skipped():
    Z = np.tile(np.arange(5.0), (5, 1))
    Z[2, 2] = np.nan
    seg = contour.segments(Z, 0, 0, 1, 2.5)
    assert len(seg) == 2                                  # rows 0 and 3 only: the 2 rows touching the NaN are skipped
