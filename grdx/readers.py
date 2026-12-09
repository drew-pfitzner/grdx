"""Readers for survey and EziGrade files. Every reader returns a Points (numpy arrays, MGA55 metres).

Formats (see docs/PLAN.md "What the files tell us"):
- .path      CSV: E, N, Z, run-flag (0 = new run), then 6 unused columns.
- .ezigrade  text, Version 2.1.2: #Grid1, #Field polygons, #Points (index, pt#, E, N, natural, design, code), #Surface.
- .cdsdat    OLE compound file; `database` stream = 123-byte records:
             int32 pt# @20, float64 E @24, float64 N @32, float32 Z @40 (float32 @118 = design height).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class Points:
    e: np.ndarray
    n: np.ndarray
    z: np.ndarray
    design: np.ndarray | None = None      # design height, where the file has one
    run: np.ndarray | None = None         # run number (0, 1, 2 …) for .path
    pt: np.ndarray | None = None          # point number from the file
    fields: dict[str, np.ndarray] = field(default_factory=dict)   # name → (k, 2) E,N vertices
    source: str = ""

    def __len__(self):
        return len(self.e)

    def summary(self) -> dict:
        s = {"source": self.source, "count": len(self),
             "z_min": float(self.z.min()), "z_max": float(self.z.max()),
             "e_min": float(self.e.min()), "e_max": float(self.e.max()),
             "n_min": float(self.n.min()), "n_max": float(self.n.max())}
        if self.run is not None:
            s["runs"] = int(self.run.max()) + 1
        if self.fields:
            s["fields"] = list(self.fields)
        return s


def read_path(path: str | Path) -> Points:
    a = np.genfromtxt(path, delimiter=",", usecols=(0, 1, 2, 3), dtype=float)
    a = np.atleast_2d(a)
    run = np.cumsum(a[:, 3] == 0) - 1
    return Points(a[:, 0], a[:, 1], a[:, 2], run=run.astype(np.int32), source=Path(path).name)


def read_ezigrade(path: str | Path) -> Points:
    rows, fields, sec, name = [], {}, None, None
    with open(path, encoding="latin-1") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("//"):
                continue
            if s.startswith("#"):
                sec, _, rest = s[1:].partition(" ")
                if sec == "Field":
                    name = rest.strip() or f"field{len(fields)}"
                    fields[name] = []
                continue
            if sec == "Points":
                p = s.split(",")
                rows.append((float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5])))
            elif sec == "Field":
                p = s.split(",")
                if len(p) == 2:                       # skip the "0.0, 0.0, …" legacy parameter row
                    fields[name].append((float(p[0]), float(p[1])))
    a = np.array(rows)
    return Points(a[:, 1], a[:, 2], a[:, 3], design=a[:, 4], pt=a[:, 0].astype(np.int32),
                  fields={k: np.array(v) for k, v in fields.items()}, source=Path(path).name)


CDS_DTYPE = np.dtype({"names": ["pt", "e", "n", "z", "design"],
                      "formats": ["<i4", "<f8", "<f8", "<f4", "<f4"],
                      "offsets": [20, 24, 32, 40, 118], "itemsize": 123})


def read_cdsdat(path: str | Path) -> Points:
    import olefile
    with olefile.OleFileIO(str(path)) as o:
        d = o.openstream("database").read()
    if len(d) % 123:
        raise ValueError(f"database stream is {len(d)} bytes, not a multiple of 123")
    r = np.frombuffer(d, dtype=CDS_DTYPE)
    return Points(r["e"].copy(), r["n"].copy(), r["z"].astype(float), design=r["design"].astype(float),
                  pt=r["pt"].copy(), source=Path(path).name)


def read_any(path: str | Path) -> Points:
    ext = Path(path).suffix.lower()
    fn = {".path": read_path, ".ezigrade": read_ezigrade, ".cdsdat": read_cdsdat}.get(ext)
    if fn is None:
        raise ValueError(f"Can't read {ext} files yet")
    return fn(path)
