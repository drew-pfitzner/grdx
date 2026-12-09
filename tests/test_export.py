"""Step 8: exports. .ezigrade must match EziGrade's 2.1.2 layout byte for byte."""
import json
import xml.etree.ElementTree as ET
from datetime import datetime

import numpy as np
import pytest

from grdx import export, project, readers

REF = project.SURVEY_DIR / "test design export.ezigrade"


def _job(nx=12, ny=9, sp=5.0):
    e, n = np.meshgrid(412000 + np.arange(nx) * sp, 6234000 + np.arange(ny) * sp)
    e, n = e.ravel().astype(float), n.ravel().astype(float)
    z = 150 + 0.001 * (e - 412000) + 0.002 * (n - 6234000)
    job = {"e": e, "n": n, "z": z, "design": z - 0.05, "survey": len(e)}
    job["tris"] = export.tin(e, n)
    return job


@pytest.mark.skipif(not REF.exists(), reason="survey folder not on this machine")
def test_ezigrade_round_trip_byte_identical():
    raw = REF.read_bytes()
    lines = raw.decode("latin-1").split("\r\n")
    s = lines.index("#Surface")
    tris = np.array([list(map(int, t.split(","))) for t in lines[s + 2:] if t])
    p = readers.read_ezigrade(REF)
    when = datetime.strptime(lines[2][6:] + " " + lines[3][6:], "%d/%m/%Y %H:%M:%S")
    txt = export.ezigrade_text(p.e, p.n, p.z, p.design, tris, list(p.fields.values()), pt=p.pt,
                               file_label=lines[1][6:], when=when)
    assert txt.encode("latin-1") == raw


def test_write_read_back(tmp_path):
    job = _job()
    ring = [[412010, 6234010], [412040, 6234010], [412040, 6234030]]
    f = export.write_ezigrade(tmp_path / "a.ezigrade", job, [ring])
    b = f.read_bytes()
    assert b.startswith(b"#Version 2.1.2\r\n") and b.endswith(b"\r\n") and b"\n" not in b.replace(b"\r\n", b"")
    p = readers.read_ezigrade(f)
    assert len(p) == len(job["e"]) and p.pt[0] == 1001
    assert np.allclose(p.design, job["design"], atol=5e-4) and np.allclose(p.z, job["z"], atol=5e-4)
    assert len(p.fields["field0"]) == 4                         # closed: first vertex repeated


def test_tin_skips_repeats_and_long_edges():
    e = np.array([0, 10, 0, 10, 0, 500.0]) + 412000
    n = np.array([0, 0, 10, 10, 0, 5.0]) + 6234000             # point 4 repeats point 0; point 5 is far off
    t = export.tin(e, n, max_edge=150)
    assert 4 not in t and 5 not in t and len(t) == 2


def test_projection_round_trip_and_place():
    lon, lat = export.mga_to_ll(412000.0, 6234000.0)
    assert 145.9 < lon < 146.2 and -34.2 < lat < -33.9          # west of Griffith
    e, n = export.ll_to_mga(lon, lat)
    assert abs(e - 412000) < 1e-3 and abs(n - 6234000) < 1e-3
    lon0, lat0 = export.mga_to_ll(500000.0, 10_000_000.0)
    assert abs(lon0 - 147) < 1e-9 and abs(lat0) < 1e-9          # zone 55 central meridian at the equator


def test_outline_points_inside():
    from grdx.surface import inside
    ring = [[0, 0], [100, 0], [100, 50], [50, 20], [0, 50]]     # concave
    e, n = export.outline_points(ring, 2.5)
    assert len(e) > 100 and inside(ring, e, n).all()


def test_csv_landxml_kml_geojson(tmp_path):
    job = _job()
    c = export.write_csv(tmp_path / "a.csv", job).read_text().splitlines()
    assert c[0] == "east,north,natural,design,cut,fill" and len(c) == 1 + len(job["e"])
    assert c[1].split(",")[4] == "0.050"
    x = ET.parse(export.write_landxml(tmp_path / "a.xml", job))
    ns = {"l": "http://www.landxml.org/schema/LandXML-1.2"}
    surfs = x.getroot().findall(".//l:Surface", ns)
    assert len(surfs) == 2 and len(surfs[1].findall(".//l:F", ns)) == len(job["tris"])
    sec = {"id": "S1", "name": "North", "coords": [[412010, 6234010], [412040, 6234010], [412040, 6234030]]}
    dr = {"id": "D1", "name": "Drain", "path": [[412000, 6234000], [412050, 6234040]]}
    cells = [{"e": job["e"], "n": job["n"], "dz": job["z"] - job["design"], "spacing": 5.0, "bearing": 30.0}]
    k = ET.parse(export.write_kml(tmp_path / "a.kml", [sec], [dr], cells)).getroot()
    assert len(k.findall(".//{http://www.opengis.net/kml/2.2}Polygon")) == len(job["e"]) + 1
    g = json.loads(export.write_geojson(tmp_path / "a.geojson", [sec], [dr], {"S1": {"cut_m3": 5}}).read_text())
    f0 = g["features"][0]
    assert f0["properties"]["cut_m3"] == 5 and f0["geometry"]["coordinates"][0][0] == f0["geometry"]["coordinates"][0][-1]
