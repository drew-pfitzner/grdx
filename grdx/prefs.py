"""Presets and saved defaults: one plain JSON file (projects/prefs.json), shared by every project.

    {"presets": {"Tight 0.1 cut": {...design settings...}},
     "default": "Tight 0.1 cut" | null,        # what a section with no design starts from
     "satellite": true}

Not design state: a preset only fills the boxes. Applying it to a section is still one event.
"""
from __future__ import annotations

import json
from pathlib import Path

# What a preset may hold (the per-section boxes). Exits and bearing are site-specific, so they stay out.
KEYS = ("method", "main_pct", "cross_pct", "ratio", "spacing", "main_min", "main_max", "cross_min", "cross_max",
        "smooth", "max_cut", "max_fill", "min_z", "max_z", "import_m3", "knot", "drain_min", "hinge_tol", "fixed_tol")
EMPTY = {"presets": {}, "default": None, "satellite": False, "surface": False, "last_project": None}


def load(path: Path) -> dict:
    try:
        d = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        d = {}
    return {**EMPTY, **{k: d[k] for k in EMPTY if k in d}}


def save(path: Path, d: dict) -> dict:
    d = {**EMPTY, **{k: d[k] for k in EMPTY if k in d}}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2))
    tmp.replace(path)
    return d


def clean(settings: dict) -> dict:
    return {k: settings[k] for k in KEYS if k in settings}


def put_preset(path: Path, name: str, settings: dict, as_default: bool = False) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Give the preset a name")
    d = load(path)
    d["presets"][name] = clean(settings)
    if as_default:
        d["default"] = name
    return save(path, d)


def drop_preset(path: Path, name: str) -> dict:
    d = load(path)
    d["presets"].pop(name, None)
    if d["default"] == name:
        d["default"] = None
    return save(path, d)


def set_default(path: Path, name: str | None) -> dict:
    d = load(path)
    if name and name not in d["presets"]:
        raise ValueError(f"No preset called {name}")
    d["default"] = name or None
    return save(path, d)


def set_flag(path: Path, key: str, value) -> dict:
    if key not in EMPTY or key in ("presets", "default"):
        raise ValueError(f"Unknown setting {key}")
    d = load(path)
    d[key] = value
    return save(path, d)
