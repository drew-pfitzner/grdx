"""Step 8: exports. The one that matters is .ezigrade (the controller reads it directly); the rest are extras.

.ezigrade 2.1.2, as EziGrade writes it (checked byte for byte against `test design export.ezigrade`):
  CRLF lines, latin-1. Header (#Version, #File, #Date dd/mm/yyyy, #Time), #Grid1 (fixed, unused),
  one #Field per outline (legacy parameter row, then E,N vertices, first vertex repeated at the end),
  #Code, #Description, #Points "%7d,%5d,%.3f,%.3f,%8.3f,%8.3f, code" (0-based index, point no. from 1001,
  E, N, natural, design), #Surface "%7d,%5d,%5d" (triangles by 0-based index). EziGrade keeps every survey
  point (duplicates too, left out of the triangles) and drops triangles with an edge past ~150 m.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
from scipy.spatial import Delaunay

GRID1 = ["  Origin 0.000000,0.000000", "  Bearing 90.000000", "  DistanceX 300.000000", "  DistanceY 300.000000",
         "  GridX 50.000000", "  GridY 50.000000"]
LEGACY = ["  // older versions levelguide still need parameters, even if not used", "  0.0, 0.0, 0.0, 0.0, 0.0, 0.0"]


# ---------- The job surface: points with natural + design, and triangles ----------

def trim(xy: np.ndarray, tris: np.ndarray, max_edge: float) -> np.ndarray:
    """Drop triangles with any edge longer than max_edge (the long ones round the survey hull)."""
    a, b, c = xy[tris[:, 0]], xy[tris[:, 1]], xy[tris[:, 2]]
    long = np.maximum.reduce([np.hypot(*(a - b).T), np.hypot(*(b - c).T), np.hypot(*(c - a).T)])
    return tris[long <= max_edge]


def tin(e, n, max_edge: float = 150.0) -> np.ndarray:
    """Delaunay triangles over the points, skipping repeats (they stay in the file, unused, like EziGrade)."""
    xy = np.column_stack([e, n])
    _, first = np.unique(np.round(xy, 3), axis=0, return_index=True)
    first.sort()
    loc = xy[first] - xy[first].min(axis=0)           # local origin keeps the maths exact
    t = first[Delaunay(loc).simplices]
    return trim(xy, t, max_edge)


def job_points(survey_e, survey_n, survey_z, extra: list[tuple[np.ndarray, np.ndarray]], natural, design,
               near: float = 0.5) -> dict:
    """Survey points (their own heights) + design points (section grids, drain stations). An extra point
    within `near` m of a survey point is left out. natural(e, n) and design(e, n) give heights anywhere."""
    from scipy.spatial import cKDTree
    e, n = [np.asarray(survey_e, float)], [np.asarray(survey_n, float)]
    if extra:
        xe = np.concatenate([np.ravel(a) for a, _ in extra])
        xn = np.concatenate([np.ravel(b) for _, b in extra])
        d, _ = cKDTree(np.column_stack([e[0], n[0]])).query(np.column_stack([xe, xn]))
        keep = d > near
        _, u = np.unique(np.round(np.column_stack([xe[keep], xn[keep]]) / 0.2), axis=0, return_index=True)
        u.sort()
        e.append(xe[keep][u])
        n.append(xn[keep][u])
    E, N = np.concatenate(e), np.concatenate(n)
    k = len(survey_e)
    nat = np.concatenate([np.asarray(survey_z, float), natural(E[k:], N[k:])])
    return {"e": E, "n": N, "z": nat, "design": design(E, N), "survey": k}


def outline_points(ring, step: float, inset: float = 0.05):
    """Points every `step` m along an outline, nudged `inset` m inside so they take the section's design.
    Without them the TIN bridges from the last design point straight to the next survey point outside."""
    from .surface import inside
    r = np.asarray(ring, float)
    if (r[0] != r[-1]).any():
        r = np.vstack([r, r[:1]])
    e, n = [], []
    for (x1, y1), (x2, y2) in zip(r[:-1], r[1:]):
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-6:
            continue
        t = np.arange(0, L, step) / L
        nx, ny = -(y2 - y1) / L, (x2 - x1) / L               # left normal
        pe, pn = x1 + t * (x2 - x1), y1 + t * (y2 - y1)
        k = inside(r, pe + inset * nx, pn + inset * ny)
        sgn = np.where(k, 1.0, -1.0)
        e.append(pe + sgn * inset * nx)
        n.append(pn + sgn * inset * ny)
    e, n = np.concatenate(e), np.concatenate(n)
    k = inside(r, e, n)                                      # a nudged corner can still land outside
    return e[k], n[k]


# ---------- .ezigrade ----------

def ezigrade_text(e, n, z, design, tris, fields: list, pt=None, file_label: str = "", when: datetime | None = None,
                  codes=None) -> str:
    when = when or datetime.now()
    pt = np.arange(1001, 1001 + len(e)) if pt is None else pt
    L = ["#Version 2.1.2", f"#File {file_label}", f"#Date {when:%d/%m/%Y}", f"#Time {when:%H:%M:%S}", "#Grid1", *GRID1]
    for i, ring in enumerate(fields):
        ring = [tuple(p) for p in np.asarray(ring, float)]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        L += [f"#Field field{i}", *LEGACY] + [f"  {a:.3f},{b:.3f}" for a, b in ring]
    L += ["#Code", "  //  only codes MB, BM1 etc are put here", "#Description", "#Points",
          "  // index,  point, east, north, height, dsn_height, code"]
    codes = codes if codes is not None else [""] * len(e)
    L += ["%7d,%5d,%.3f,%.3f,%8.3f,%8.3f, %s" % r
          for r in zip(range(len(e)), map(int, pt), e, n, z, design, codes)]
    L += ["#Surface", "  // id 2"] + ["%7d,%5d,%5d" % tuple(t) for t in np.asarray(tris, int).tolist()]
    return "\r\n".join(L) + "\r\n"


def write_ezigrade(path: Path, job: dict, fields: list, when: datetime | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    txt = ezigrade_text(job["e"], job["n"], job["z"], job["design"], job["tris"], fields,
                        file_label=str(path), when=when)
    path.write_bytes(txt.encode("latin-1", errors="replace"))
    return path


# ---------- CSV + LandXML ----------

def write_csv(path: Path, job: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    dz = job["z"] - job["design"]
    a = np.column_stack([job["e"], job["n"], job["z"], job["design"], np.maximum(dz, 0), np.maximum(-dz, 0)])
    with open(path, "w", newline="") as f:
        f.write("east,north,natural,design,cut,fill\r\n")
        np.savetxt(f, a, fmt=["%.3f", "%.3f", "%.3f", "%.3f", "%.3f", "%.3f"], delimiter=",", newline="\r\n")
    return path


def write_landxml(path: Path, job: dict, name: str = "GRDX") -> Path:
    """LandXML 1.2: two TIN surfaces (Natural, Design) on the same points. Pnts are 'N E Z' per the standard."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tris = np.asarray(job["tris"], int)
    used = np.unique(tris)
    pid = np.zeros(len(job["e"]), int)
    pid[used] = np.arange(1, len(used) + 1)
    now = datetime.now()
    with open(path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2" '
                f'date="{now:%Y-%m-%d}" time="{now:%H:%M:%S}">\n'
                '  <Units><Metric areaUnit="squareMeter" linearUnit="meter" volumeUnit="cubicMeter" '
                'temperatureUnit="celsius" pressureUnit="milliBars"/></Units>\n'
                '  <CoordinateSystem desc="MGA zone 55" epsgCode="7855"/>\n'
                '  <Application name="GRDX"/>\n  <Surfaces>\n')
        for sname, zz in (("Natural", job["z"]), ("Design", job["design"])):
            f.write(f'    <Surface name="{escape(name)} {sname}">\n      <Definition surfType="TIN">\n        <Pnts>\n')
            f.writelines(f'          <P id="{pid[i]}">{job["n"][i]:.3f} {job["e"][i]:.3f} {zz[i]:.3f}</P>\n' for i in used)
            f.write('        </Pnts>\n        <Faces>\n')
            f.writelines(f'          <F>{pid[a]} {pid[b]} {pid[c]}</F>\n' for a, b, c in tris)
            f.write('        </Faces>\n      </Definition>\n    </Surface>\n')
        f.write('  </Surfaces>\n</LandXML>\n')
    return path


# ---------- MGA zone 55 (GDA2020) → lat/lon, Krüger series (sub-mm over a zone) ----------

_A, _F, _K0 = 6378137.0, 1 / 298.257222101, 0.9996
_N = _F / (2 - _F)
_AR = _A / (1 + _N) * (1 + _N ** 2 / 4 + _N ** 4 / 64)
_BETA = [_N / 2 - 2 / 3 * _N ** 2 + 37 / 96 * _N ** 3 - _N ** 4 / 360,
         _N ** 2 / 48 + _N ** 3 / 15 - 437 / 1440 * _N ** 4, 17 / 480 * _N ** 3 - 37 / 840 * _N ** 4,
         4397 / 161280 * _N ** 4]
_ALPHA = [_N / 2 - 2 / 3 * _N ** 2 + 5 / 16 * _N ** 3 + 41 / 180 * _N ** 4,
          13 / 48 * _N ** 2 - 3 / 5 * _N ** 3 + 557 / 1440 * _N ** 4, 61 / 240 * _N ** 3 - 103 / 140 * _N ** 4,
          49561 / 161280 * _N ** 4]
_E2 = _F * (2 - _F)


def mga_to_ll(e, n, zone: int = 55):
    """Eastings/northings (m) → (lon, lat) degrees."""
    xi = (np.asarray(n, float) - 10_000_000) / (_K0 * _AR)
    eta = (np.asarray(e, float) - 500_000) / (_K0 * _AR)
    xp, ep = xi.copy(), eta.copy()
    for j, b in enumerate(_BETA, 1):
        xp -= b * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
        ep -= b * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
    chi = np.arcsin(np.sin(xp) / np.cosh(ep))
    lam = np.arctan2(np.sinh(ep), np.cos(xp))
    phi = chi                                        # conformal → geodetic latitude, by iteration
    for _ in range(6):
        s = np.sin(phi)
        phi = 2 * np.arctan(np.tan(np.pi / 4 + chi / 2) * ((1 + np.sqrt(_E2) * s) / (1 - np.sqrt(_E2) * s)) ** (np.sqrt(_E2) / 2)) - np.pi / 2
    return np.degrees(lam) + (6 * zone - 183), np.degrees(phi)


def ll_to_mga(lon, lat, zone: int = 55):
    """(lon, lat) degrees → eastings/northings. Only used to check mga_to_ll."""
    phi, lam = np.radians(np.asarray(lat, float)), np.radians(np.asarray(lon, float) - (6 * zone - 183))
    es = np.sqrt(_E2)
    t = np.sinh(np.arctanh(np.sin(phi)) - es * np.arctanh(es * np.sin(phi)))
    xi = np.arctan2(t, np.cos(lam))
    eta = np.arctanh(np.sin(lam) / np.sqrt(1 + t * t))
    x, y = xi.copy(), eta.copy()
    for j, a in enumerate(_ALPHA, 1):
        x += a * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
        y += a * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
    return 500_000 + _K0 * _AR * y, 10_000_000 + _K0 * _AR * x


def _ll(ring) -> list:
    r = np.asarray(ring, float)
    lon, lat = mga_to_ll(r[:, 0], r[:, 1])
    return [[round(float(a), 8), round(float(b), 8)] for a, b in zip(lon, lat)]


def _closed(ring):
    ring = [list(p) for p in ring]
    return ring if ring[0] == ring[-1] else ring + [ring[0]]


# ---------- GeoJSON + KML ----------

def write_geojson(path: Path, sections: list[dict], drains: list[dict], rows: dict | None = None) -> Path:
    """Section outlines + drain lines in lon/lat (RFC 7946), each with its report line as properties."""
    rows = rows or {}
    feats = []
    for s in sections:
        props = {"kind": "section", "id": s["id"], "name": s.get("name", s["id"]), **rows.get(s["id"], {})}
        feats.append({"type": "Feature", "properties": props,
                      "geometry": {"type": "Polygon", "coordinates": [_ll(_closed(s["coords"]))]}})
    for d in drains:
        props = {"kind": "drain", "id": d.get("id"), "name": d.get("name"), **rows.get(d.get("id"), {})}
        feats.append({"type": "Feature", "properties": props,
                      "geometry": {"type": "LineString", "coordinates": _ll(d["path"])}})
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, default=str))
    return path


# cut/fill classes (m, cut positive): colour as KML aabbggrr
CLASSES = [(0.30, 9e9, "Cut > 0.30", "ff2630d6"), (0.15, 0.30, "Cut 0.15–0.30", "ff5a6ee6"),
           (0.05, 0.15, "Cut 0.05–0.15", "ff9aa8f0"), (0.02, 0.05, "Cut 0.02–0.05", "ffd2d8f8"),
           (-0.02, 0.02, "On grade ±0.02", "ffe8e8e8"), (-0.05, -0.02, "Fill 0.02–0.05", "fff4dcc8"),
           (-0.15, -0.05, "Fill 0.05–0.15", "ffe8b48c"), (-0.30, -0.15, "Fill 0.15–0.30", "ffd88c50"),
           (-9e9, -0.30, "Fill > 0.30", "ffcc6b2b")]


def write_kml(path: Path, sections: list[dict], drains: list[dict], cells: list[dict], name: str = "GRDX",
              contours: list | None = None) -> Path:
    """Google Earth: cut/fill squares grouped by class, section outlines, drains, finished-ground contours
    (contours = [(level m, major, [(E, N) …])]).
    cells = [{"e","n" (centres), "dz" (natural − design), "spacing", "bearing"}] one per section."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f'<name>{escape(name)}</name>']
    for i, (_, _, label, col) in enumerate(CLASSES):
        out.append(f'<Style id="c{i}"><LineStyle><width>0</width></LineStyle><PolyStyle><color>{col}</color>'
                   '<outline>0</outline></PolyStyle></Style>')
    out.append('<Style id="sec"><LineStyle><color>ff00c8ff</color><width>2</width></LineStyle>'
               '<PolyStyle><fill>0</fill></PolyStyle></Style>')
    out.append('<Style id="drn"><LineStyle><color>ffff9a1e</color><width>3</width></LineStyle></Style>')
    out.append('<Folder><name>Cut / fill</name>')
    sq = []
    for c in cells:
        t, h = np.radians(c["bearing"]), c["spacing"] / 2
        u, v = np.array([np.sin(t), np.cos(t)]), np.array([np.cos(t), -np.sin(t)])
        corners = [(su * u + sv * v) * h for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]
        sq.append((np.asarray(c["e"]), np.asarray(c["n"]), np.asarray(c["dz"]), corners))
    for i, (lo, hi, label, _) in enumerate(CLASSES):
        polys = []
        for E, N, dz, corners in sq:
            k = (dz >= lo) & (dz < hi)
            if not k.any():
                continue
            pe = E[k][:, None] + np.array([p[0] for p in corners])[None, :]
            pn = N[k][:, None] + np.array([p[1] for p in corners])[None, :]
            lon, lat = mga_to_ll(pe, pn)
            for a, b in zip(lon, lat):
                polys.append("<Polygon><outerBoundaryIs><LinearRing><coordinates>"
                             + " ".join(f"{x:.8f},{y:.8f}" for x, y in zip(a, b))
                             + "</coordinates></LinearRing></outerBoundaryIs></Polygon>")
        if polys:
            out.append(f'<Placemark><name>{escape(label)}</name><styleUrl>#c{i}</styleUrl><MultiGeometry>'
                       + "".join(polys) + '</MultiGeometry></Placemark>')
    out.append('</Folder><Folder><name>Sections</name>')
    for s in sections:
        c = " ".join(f"{a},{b}" for a, b in _ll(_closed(s["coords"])))
        out.append(f'<Placemark><name>{escape(s.get("name", s["id"]))}</name><styleUrl>#sec</styleUrl>'
                   f'<Polygon><outerBoundaryIs><LinearRing><coordinates>{c}</coordinates></LinearRing>'
                   '</outerBoundaryIs></Polygon></Placemark>')
    out.append('</Folder><Folder><name>Drains</name>')
    for d in drains:
        c = " ".join(f"{a},{b}" for a, b in _ll(d["path"]))
        out.append(f'<Placemark><name>{escape(d.get("name") or "")}</name><styleUrl>#drn</styleUrl>'
                   f'<LineString><coordinates>{c}</coordinates></LineString></Placemark>')
    if contours:
        out.append('<Style id="ct"><LineStyle><color>b4ffffff</color><width>1</width></LineStyle></Style>'
                   '<Style id="ctM"><LineStyle><color>ffffffff</color><width>2</width></LineStyle></Style>')
        out.append('</Folder><Folder><name>Contours (finished ground)</name>')
        for lv, major, ln in contours:
            lon, lat = mga_to_ll(np.asarray(ln)[:, 0], np.asarray(ln)[:, 1])
            c = " ".join(f"{a:.8f},{b:.8f}" for a, b in zip(lon, lat))
            out.append(f'<Placemark><name>{lv:.2f} m</name><styleUrl>#{"ctM" if major else "ct"}</styleUrl>'
                       f'<LineString><coordinates>{c}</coordinates></LineString></Placemark>')
    out.append('</Folder></Document></kml>')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    return path
