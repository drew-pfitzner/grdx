"""Rain model (plan 3, step 18): water is kept track of, a bowl holds it, a slope sheds it."""
import numpy as np

from grdx import rain


def _run(z, loss=0.0):
    mask = np.ones(z.shape, bool)
    r = rain.storm(z, mask, 5.0, 30.0, 0.5, loss, 1.0)
    return r, rain.summary(r, mask, 5.0, lambda i, j: [float(j), float(i)])


def test_slope_runs_off_and_balances():
    ny, nx = 30, 40
    z = np.tile(np.arange(nx) * -0.01, (ny, 1))             # 1 % fall to the east
    r, s = _run(z)
    assert abs(s["error_m3"]) <= max(1, 0.001 * s["rain_m3"])
    assert s["off_pct"] > 50
    assert s["outs"] and s["outs"][0]["xy"][0] >= nx - 3    # leaves on the low (east) side


def test_bowl_holds_and_soak_in():
    ny, nx = 30, 30
    j, i = np.meshgrid(np.arange(nx), np.arange(ny))
    z = 0.002 * ((i - 15) ** 2 + (j - 15) ** 2)             # a bowl: only rain on the rim gets out
    r, s = _run(z)
    assert s["off_m3"] < 0.02 * s["rain_m3"] and s["stand_m3"] > 0.9 * s["rain_m3"]   # only the rim cells shed
    assert s["spots"] and s["spots"][0]["deep_cm"] > 1
    r2, s2 = _run(z, loss=10.0)
    assert s2["soak_m3"] > 0 and s2["stand_m3"] < s["stand_m3"]
    assert abs(s2["error_m3"]) <= max(1, 0.001 * s2["rain_m3"])
