"""A project is a plain folder you can open without the app:

    projects/<name>/
      project.json        name, coordinate system, source file
      survey/points.csv   E,N,Z,run  (natural surface, copied from the import)
      sections.geojson    section polygons            (step 2)
      settings/           per-section design settings (step 4+)
      results/            solved grids as .npz        (step 4+)
      history/            event log, append-only      (step 2 / 4b)
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import numpy as np

from .readers import Points, read_any

import sys

# Where projects live (APP_DIR/projects, prefs.json beside them). First that applies:
#   GRDX_HOME env  →  home.txt baked in by build_app.sh (Drew's build: this repo folder)
#   →  running from source: this repo folder  →  installed copy: ~/Documents/GRDX (made on first run).
def _home() -> Path:
    v = os.environ.get("GRDX_HOME")
    if v:
        return Path(v).expanduser()
    if getattr(sys, "frozen", False):
        f = Path(getattr(sys, "_MEIPASS", "")) / "home.txt"
        if f.exists() and f.read_text().strip():
            return Path(f.read_text().strip())
        return Path.home() / "Documents" / "GRDX"
    return Path(__file__).resolve().parent.parent


APP_DIR = _home()
PROJECTS = APP_DIR / "projects"
PREFS = PROJECTS / "prefs.json"      # presets + saved defaults, shared by every project
try:
    PROJECTS.mkdir(parents=True, exist_ok=True)
except OSError:
    pass
# Where your own survey files live (Drew's dev setup only: tests, selftest, the mockup script). May not exist.
# Set GRDX_SURVEY, or put the folder path on one line in survey_dir.txt (git-ignored).
def _survey_dir() -> Path:
    v = os.environ.get("GRDX_SURVEY")
    f = APP_DIR / "survey_dir.txt"
    if not v and f.exists():
        v = f.read_text().strip()
    return Path(v).expanduser() if v else APP_DIR / "survey"


SURVEY_DIR = _survey_dir()
SUBDIRS = ("survey", "settings", "results", "history")


def create(name: str, source: str | Path, root: Path = PROJECTS) -> Path:
    """Make a project folder from a survey file. The source file is only read, never written."""
    pts = read_any(source)
    d = root / name
    for s in SUBDIRS:
        (d / s).mkdir(parents=True, exist_ok=True)
    run = pts.run if pts.run is not None else np.zeros(len(pts), dtype=int)
    np.savetxt(d / "survey/points.csv", np.column_stack([pts.e, pts.n, pts.z, run]),
               fmt=["%.3f", "%.3f", "%.3f", "%d"], delimiter=",", header="E,N,Z,run", comments="")
    if not (d / "sections.geojson").exists():
        (d / "sections.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": []}))
    meta = {"name": name, "crs": "MGA zone 55 (EPSG:28355 / 7855), metres",
            "source": str(source), "points": len(pts), "created": datetime.now().isoformat(timespec="seconds")}
    (d / "project.json").write_text(json.dumps(meta, indent=2))
    return d


def load_points(d: Path) -> Points:
    a = np.loadtxt(d / "survey/points.csv", delimiter=",", skiprows=1)
    return Points(a[:, 0], a[:, 1], a[:, 2], run=a[:, 3].astype(np.int32), source=f"{d.name}/survey/points.csv")
