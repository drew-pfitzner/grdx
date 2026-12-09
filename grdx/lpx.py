"""Read EziGrade's .lpx (lp_solve LP format) and solve it with HiGHS (step 5 check).

What EziGrade writes (read from `wpn - design 1.lpx`):
  min:  Σ w·X                      X = cut at a point (m), Y = fill. Design = natural − X + Y.
  ROWk: Σ a·(−X + Y) + const + Ck = 0   one per triangle: Ck is its grade along the bearing
  ROWn: Σ (A/3)·X − r·Σ (A/3)·Y ≥ 0    balance rows (r = 1.2 and 1.4: cut ≥ r × fill)
  bounds: X ≤ max cut, 0.0002 ≤ C ≤ 0.2 (min/max grade), E/F declared but never used.
Variables are ≥ 0 unless a bound says otherwise (lp_solve's rule).
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.optimize import linprog

_TOK = re.compile(r"[+-]|\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+|[A-Za-z_]\w*")


def _terms(expr: str) -> tuple[dict[str, float], float]:
    """'+-0.06 X1 + 0.06 Y1 + -0.01 + C0' → ({X1: -0.06, Y1: 0.06, C0: 1}, -0.01)."""
    coef, const, sign, num = {}, 0.0, 1.0, None
    for t in _TOK.findall(expr):
        if t in "+-":
            if num is not None:                  # a bare number just ended: it was a constant
                const += sign * num
                sign, num = 1.0, None
            if t == "-":
                sign = -sign
        elif t[0].isdigit() or t[0] == ".":
            num = float(t)
        else:
            coef[t] = coef.get(t, 0.0) + sign * (1.0 if num is None else num)
            sign, num = 1.0, None
    if num is not None:
        const += sign * num
    return coef, const


class LP:
    def __init__(self, path: str | Path):
        text = Path(path).read_text(encoding="latin-1")
        stmts = [s.strip() for s in text.split(";") if s.strip()]
        self.obj: dict[str, float] = {}
        self.rows: list[tuple[str, dict, str, float]] = []    # name, coef, op, rhs (constant moved across)
        self.lo: dict[str, float] = {}
        self.hi: dict[str, float] = {}
        for s in stmts:
            if s.startswith("min:"):
                self.obj, _ = _terms(s[4:])
                continue
            name, body = (s.split(":", 1) if ":" in s.split()[0] else (None, s))
            m = re.match(r"(.*?)(>=|<=|=)(.*)$", body, re.S)
            coef, c = _terms(m.group(1))
            rcoef, rc = _terms(m.group(3))
            for k, v in rcoef.items():
                coef[k] = coef.get(k, 0.0) - v
            op, rhs = m.group(2), rc - c
            if name is None and len(coef) == 1:           # unlabelled single variable = a bound
                (v, a), = coef.items()
                b = rhs / a
                if a < 0:
                    op = {">=": "<=", "<=": ">="}.get(op, op)
                if op in (">=", "="):
                    self.lo[v] = b
                if op in ("<=", "="):
                    self.hi[v] = b
            else:
                self.rows.append((name, coef, op, rhs))
        names = set(self.obj) | set(self.lo) | set(self.hi)
        for _, c, _, _ in self.rows:
            names |= set(c)
        self.vars = sorted(names, key=lambda v: (re.sub(r"\d", "", v), int(re.sub(r"\D", "", v) or 0)))
        self.ix = {v: i for i, v in enumerate(self.vars)}

    def solve(self):
        n, ix = len(self.vars), self.ix
        c = np.zeros(n)
        for v, a in self.obj.items():
            c[ix[v]] = a
        ub, eq = ([], [], []), ([], [], [])
        bu, be = [], []
        for _, coef, op, rhs in self.rows:
            tgt, b = (eq, be) if op == "=" else (ub, bu)
            r = len(b)
            s = -1.0 if op == ">=" else 1.0
            for v, a in coef.items():
                tgt[0].append(r), tgt[1].append(ix[v]), tgt[2].append(s * a)
            b.append(s * rhs)
        A_ub = sparse.csr_array((ub[2], (ub[0], ub[1])), shape=(len(bu), n)) if bu else None
        A_eq = sparse.csr_array((eq[2], (eq[0], eq[1])), shape=(len(be), n)) if be else None
        bounds = [(self.lo.get(v, 0.0), self.hi.get(v, None)) for v in self.vars]
        res = linprog(c, A_ub=A_ub, b_ub=bu or None, A_eq=A_eq, b_eq=be or None, bounds=bounds, method="highs")
        return res

    def points(self) -> list[int]:
        return sorted(int(v[1:]) for v in self.vars if v[0] == "X")

    def weights(self) -> dict[int, float]:
        """Area per point (m²): the objective weights."""
        return {int(v[1:]): a for v, a in self.obj.items() if v[0] == "X"}

    def balance_rows(self) -> list[float]:
        """The cut/fill ratios in the balance rows."""
        out = []
        for name, coef, op, rhs in self.rows:
            if any(v[0] == "C" for v in coef):
                continue
            x = sum(a for v, a in coef.items() if v[0] == "X")
            y = -sum(a for v, a in coef.items() if v[0] == "Y")
            out.append(round(y / x, 4))
        return out

    def result(self, res) -> dict:
        """Per point cut/fill (m) and volumes (m³), from a HiGHS result."""
        x = dict(zip(self.vars, res.x))
        w = self.weights()
        pts = self.points()
        cut = np.array([x[f"X{p}"] for p in pts])
        fill = np.array([x.get(f"Y{p}", 0.0) for p in pts])
        wa = np.array([w.get(p, 0.0) for p in pts])
        grades = np.array([x[v] for v in self.vars if v[0] == "C"])
        return {"pt": np.array(pts), "cut": cut, "fill": fill, "w": wa,
                "cut_m3": float(wa @ cut), "fill_m3": float(wa @ fill), "objective": float(res.fun),
                "grade_min": float(grades.min()), "grade_max": float(grades.max())}
