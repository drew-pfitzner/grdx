import numpy as np

from grdx import fieldcheck


def test_steep_plane_is_safe_flat_plane_is_risky():
    i, j = np.mgrid[0:60, 0:60]
    mask = np.ones(i.shape, bool)
    steep = 100 - 0.005 * 5 * i                   # 0.5 % fall: 10 cm over 20 m
    r = fieldcheck.check(steep, mask, 5.0, 0.02)
    assert r["risky_ha"] == 0 and r["ponds"] == 0
    flat = 100 - 0.0002 * 5 * i                   # 0.02 %: 4 mm over 20 m
    r = fieldcheck.check(flat, mask, 5.0, 0.02)
    assert r["risky_ha"] == r["ha"] and r["ponds"] > 0
    assert fieldcheck.check(flat, mask, 5.0, 0.02)["pond_m3"] == r["pond_m3"]   # seeded: same answer
