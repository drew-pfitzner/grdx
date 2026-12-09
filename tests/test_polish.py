"""Step 9: profile tool, satellite frame, presets / saved defaults."""
import numpy as np

from grdx import prefs
from grdx import profile as prof
from grdx.export import mga_to_ll


def test_profile_plane_vs_bowl():
    nat = lambda e, n: 100 - 0.001 * np.asarray(n)                        # falls 0.1 % to the north
    des = lambda e, n: nat(e, n) + np.where(np.asarray(e) > 50, -0.2, 0.1)
    p = prof.profile([[0, 0], [100, 0], [100, 100]], nat, des, step=1.0)
    assert p["length"] == 200.0 and p["knots"] == [0, 100, 100 + 100]
    assert p["changed"] and abs(p["max_cut"] - 0.2) < 1e-9 and abs(p["max_fill"] - 0.1) < 1e-9
    assert abs(p["fall_nat_pct"] - 0.05) < 1e-6                            # falls 0.1 m over 200 m
    same = prof.profile([[0, 0], [10, 0]], nat, nat)
    assert not same["changed"] and same["max_cut"] == 0


def test_sat_frame_fits_mercator():
    e0, n0, e1, n1 = 400_000, 6_230_000, 403_000, 6_233_000
    f = prof.sat_frame(e0, n0, e1, n1, origin=[e0, n0])
    assert f["resid_m"] < 1.0
    lon, lat = mga_to_ll(401_234.5, 6_231_987.6)                          # a point inside: back through the affine
    X, Y = prof.merc(lon, lat)
    X, Y = X - f["ref"][0], Y - f["ref"][1]
    x = f["ax"][0] * X + f["ax"][1] * Y + f["ax"][2]
    y = f["ay"][0] * X + f["ay"][1] * Y + f["ay"][2]
    assert abs(x - 1_234.5) < 1.0 and abs(y - 1_987.6) < 1.0


def test_presets_round_trip(tmp_path):
    f = tmp_path / "prefs.json"
    assert prefs.load(f) == prefs.EMPTY
    d = prefs.put_preset(f, " Tight ", {"method": "lp", "max_cut": 0.1, "exits": [[1, 2]], "bearing": 12}, as_default=True)
    assert d["presets"] == {"Tight": {"method": "lp", "max_cut": 0.1}} and d["default"] == "Tight"
    prefs.set_flag(f, "satellite", True)
    assert prefs.load(f)["satellite"] is True
    d = prefs.drop_preset(f, "Tight")
    assert d["presets"] == {} and d["default"] is None
    f.write_text("not json")
    assert prefs.load(f) == prefs.EMPTY                                   # a broken file never stops the app
