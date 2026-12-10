"""Job report (step 7b): one line per section and drain, whole-job totals, a map page, PDF + CSV.

Plain numbers from the saved records only, so the live table costs nothing. The map page is built on
demand (design surface with the drains burned in, cut/fill colours, flow lines on the finished design).
The PDF is written by hand (no extra library): Helvetica text, vector lines and one RGB image.
"""
from __future__ import annotations

import csv
import time
import zlib
from pathlib import Path

import numpy as np

METHOD = {"bestfit": "Best-fit plane", "plane": "Plane", "lp": "Variable", "drain": "Drain to exits"}
COLS = [("name", "Name"), ("kind", "Kind"), ("ha", "Area ha"), ("cut_m3", "Cut m³"), ("fill_m3", "Fill m³"),
        ("net_m3", "Net m³"), ("ratio", "Ratio"), ("m3_ha", "m³/ha"), ("max_cut", "Max cut m"),
        ("max_fill", "Max fill m"), ("slope", "Slope %"), ("in_out", "Borrow / import / export"),
        ("settings", "Settings")]


def _f(v, d=3):
    return "" if v is None else f"{v:.{d}f}".rstrip("0").rstrip(".") if d else f"{v:.0f}"


def _rng(a, b):
    return f"{a:.3f}" if abs(a - b) < 5e-4 else f"{a:.3f}–{b:.3f}"


# ---------- Table ----------

def section_row(s: dict, bst: dict | None = None) -> dict:
    """bst: the section's blend stats; with the balance counting the blend (step 16) the in/out is for both."""
    rec = s.get("design")
    row = {"id": s["id"], "name": s["name"], "kind": "section", "ha": s.get("ha"), "locked": bool(s.get("locked"))}
    if not rec:
        return {**row, "settings": "No design yet", "none": True}
    st, r = rec["stats"], float(rec.get("ratio") or 1.4)
    m = rec["method"]
    if m in ("lp", "drain") and rec.get("got"):
        gm, gc = rec["got"].get("main") or [0, 0], rec["got"].get("cross") or [0, 0]
        slope = f"main {_rng(*gm)} · cross {_rng(*gc)}"
    else:
        slope = f"main {rec['main_pct']:.3f} · cross {rec['cross_pct']:.3f}"
    bits = [METHOD.get(m, m), f"ratio {r:.2f}", f"{_f(rec['spacing'], 1)} m grid",
            f"bearing {rec['bearing']:.0f}°" + (" auto" if rec.get("auto_bearing") else "")]
    if m in ("lp", "drain"):
        def lim(a, b):
            lo, hi = rec.get(a), rec.get(b)
            if lo is None and hi is None:
                return "free"
            if hi is None:
                return f"min {_f(lo)} %"
            if lo is None:
                return f"max {_f(hi)} %"
            return f"{_f(lo)}–{_f(hi)} %"
        bits[1:1] = [f"main {lim('main_min', 'main_max')}", f"cross {lim('cross_min', 'cross_max')}"]
        for k, w in (("max_cut", "max cut"), ("max_fill", "max fill")):
            if rec.get(k) is not None:
                bits.append(f"{w} {_f(rec[k])} m")
        bits.append(f"knots {_f(rec.get('knot'), 0)} m")
    if m == "drain":
        bits.append(f"{len(rec.get('exits', []))} exit{'s' * (len(rec.get('exits', [])) != 1)}" +
                    (" on a drain" if rec.get("exit_drain") else ""))
    if rec.get("resets"):
        bits.append(f"{len(rec['resets'])} reset area{'s' * (len(rec['resets']) > 1)}")
    if s.get("locked"):
        bits.append("locked")
    if rec.get("stale"):
        bits.append("OUT OF DATE (outline changed)")
    borrow = (rec.get("work") or {}).get("borrow_m3", 0)
    imp = float(rec.get("import_m3") or 0)
    short = r * st["fill_m3"] - st["cut_m3"]          # + = the fill wants more than the cut gives
    io = []
    both = bool(bst) and (rec.get("blend_bal") or {}).get("on")
    if both:
        c, f = st["cut_m3"] + bst["cut_m3"], st["fill_m3"] + bst["fill_m3"]
        short = r * f - c
        io.append(f"{s['name']} + blend at {c / f:.2f}" if f else f"{s['name']} + blend")
    if borrow:
        io.append(f"borrow {borrow:,}")
    if imp:
        io.append(f"import set {imp:+,.0f}")
    if abs(short) >= max(10.0, 0.005 * (c if both else st["cut_m3"])):
        io.append(f"bring in {short:,.0f}" if short > 0 else f"export {-short:,.0f}")
    elif both:
        io.append("in balance")
    return {**row, "ha": st["ha"], "cut_m3": st["cut_m3"], "fill_m3": st["fill_m3"], "net_m3": st["net_m3"],
            "ratio": st["ratio"], "m3_ha": st["m3_ha"], "max_cut": st["max_cut"], "max_fill": st["max_fill"],
            "slope": slope, "in_out": " · ".join(io) or "balanced", "settings": " · ".join(bits),
            "stale": bool(rec.get("stale")), "_need": r * st["fill_m3"], "_borrow": borrow, "_imp": imp}


def drain_row(d: dict, ratio: float = 1.4) -> dict:
    st = d.get("stats") or {}
    row = {"id": d["id"], "name": d["name"], "kind": "drain"}
    if not st:
        return {**row, "settings": "Not solved", "none": True}
    sh = (d.get("shapes") or [{}])[0]
    banks = [k for k in ("bank_l", "bank_r") if (sh.get(k) or {}).get("on")]
    bits = [f"{st['length_m']:,.0f} m long", f"fall {st['fall_m']:.2f} m", f"depth {st['depth_min']:.2f}–{st['depth_max']:.2f} m",
            f"{sh.get('kind', 'v')} shape" + (f", {len(d['shapes'])} shapes" if len(d.get("shapes") or []) > 1 else ""),
            "banks " + ("both sides" if len(banks) == 2 else "left" if banks == ["bank_l"] else "right" if banks else "off"),
            f"cut into {d.get('on', 'design')}"]
    spoil = d.get("spoil", "banks")
    spare = st["cut_m3"] - ratio * st["fill_m3"]
    io = (f"spare {spare:,.0f} to the job balance" if spoil == "balance" else
          ("banks short" if spare < 0 else f"spare {spare:,.0f} on banks") if banks else f"spare {spare:,.0f} to spread")
    # spoil on banks keeps the drain to itself; spoil into the balance counts like a section
    need = ratio * st["fill_m3"] if spoil == "balance" else st["cut_m3"]
    return {**row, "ha": None, "cut_m3": st["cut_m3"], "fill_m3": st["fill_m3"], "net_m3": st["net_m3"],
            "ratio": round(st["cut_m3"] / st["fill_m3"], 3) if st["fill_m3"] else None, "m3_ha": None,
            "max_cut": st["depth_max"], "max_fill": None,
            "slope": _rng(st["grade_min"], st["grade_max"]), "in_out": io, "settings": " · ".join(bits),
            "stale": bool((d.get("invert") or {}).get("stale")), "_need": need, "_borrow": 0, "_imp": 0}


def blend_row(s: dict, st: dict) -> dict:
    """A section's edge blend (step 10) as its own line, under the section. Counts in the job totals."""
    r = float((s.get("design") or {}).get("ratio") or 1.4)
    both = ((s.get("design") or {}).get("blend_bal") or {}).get("on")
    bits = [f"blend {_f(st['dist'], 0)} m", f"max {_f(st['max_pct'], 2)} %" if st.get("max_pct") else "no max grade",
            f"widest {_f(st['width_max'], 0)} m", f"step at edge up to {_f(st['edge_step_max'])} m",
            f"steepest cell to cell {_f(st['grade_max'], 2)} % (with the section's own changes along the edge)"]
    return {"id": None, "of": s["id"], "name": f"{s['name']} blend", "kind": "blend", "ha": st["ha"],
            "cut_m3": st["cut_m3"], "fill_m3": st["fill_m3"], "net_m3": st["net_m3"],
            "ratio": round(st["cut_m3"] / st["fill_m3"], 3) if st["fill_m3"] else None,
            "m3_ha": round(st["cut_m3"] / st["ha"]) if st["ha"] else 0, "max_cut": None, "max_fill": None,
            "slope": f"leans ≤ {_f(st['lean_max'], 2)} % back to natural", "in_out": f"in {s['name']}'s balance" if both else "on top, in the job balance",
            "settings": " · ".join(bits), "stale": False, "_need": r * st["fill_m3"], "_borrow": 0, "_imp": 0}


def overlap_row(s: dict, lost: dict) -> dict:
    """Ground of section s that a later section covers (the later one wins in the export): taken back off,
    so overlapping ground counts once."""
    r = float((s.get("design") or {}).get("ratio") or 1.4)
    by = ", ".join(lost["by"])
    return {"id": None, "of": s["id"], "by": lost["by_id"], "name": f"{s['name']} under {by}", "kind": "overlap",
            "ha": -round(lost["m2"] / 1e4, 2), "cut_m3": -lost["cut_m3"], "fill_m3": -lost["fill_m3"],
            "net_m3": lost["fill_m3"] - lost["cut_m3"], "ratio": None, "m3_ha": None, "max_cut": None, "max_fill": None,
            "slope": "", "in_out": "", "stale": False,
            "settings": f"{lost['m2']:,.0f} m² of {s['name']} lies under {by}, which wins in the export: counted once",
            "_need": -r * lost["fill_m3"], "_borrow": 0, "_imp": 0}


def build(sections: list[dict], drains: list[dict], project: str = "", blends: dict | None = None,
          skip=()) -> dict:
    """The whole report as plain data: rows + totals. blends: {section id: blend stats} (step 10).
    skip: section / drain ids left out of the totals (a blend goes with its section); their rows get "out"."""
    rows = []
    for s in sections:
        rows.append(section_row(s, (blends or {}).get(s["id"])))
        if (blends or {}).get(s["id"]) and not rows[-1].get("none"):
            rows.append(blend_row(s, blends[s["id"]]))
        if s.get("overlap_lost") and not rows[-1].get("none"):
            rows.append(overlap_row(s, s["overlap_lost"]))
    rows += [drain_row(d) for d in drains]
    skip = set(skip or ())
    for r in rows:
        if (r.get("id") or r.get("of")) in skip or set(r.get("by") or ()) & skip:
            r["out"] = True
    done = [r for r in rows if not r.get("none") and not r.get("out")]
    cut = sum(r["cut_m3"] for r in done)
    fill = sum(r["fill_m3"] for r in done)
    need = sum(r["_need"] for r in done)
    ha = sum(r["ha"] for r in done if r["kind"] in ("section", "overlap"))
    short = need - cut
    if abs(short) < max(10.0, 0.005 * cut):
        short = 0.0
    tot = {"ha": round(ha, 2), "cut_m3": cut, "fill_m3": fill, "net_m3": cut - fill,
           "ratio": round(cut / fill, 3) if fill else None, "m3_ha": round(cut / ha) if ha else 0,
           "bring_in_m3": round(max(short, 0)), "take_away_m3": round(max(-short, 0)),
           "borrow_m3": sum(r["_borrow"] for r in done), "import_m3": round(sum(r["_imp"] for r in done)),
           "sections": sum(r["kind"] == "section" for r in done), "blends": sum(r["kind"] == "blend" for r in done), "drains": sum(r["kind"] == "drain" for r in done),
           "no_design": [r["name"] for r in rows if r.get("none")],
           "stale": [r["name"] for r in rows if r.get("stale")],
           "left_out": [r["name"] for r in rows if r.get("out") and r["kind"] not in ("blend", "overlap")]}
    clean = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
    return {"project": project, "made": time.strftime("%Y-%m-%d %H:%M"), "rows": clean, "totals": tot}


def write_csv(rep: dict, path: Path) -> Path:
    """Same table as the PDF; opens in Excel (UTF-8 with BOM so m³ shows right)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    t = rep["totals"]
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([h for _, h in COLS])
        for r in rep["rows"]:
            w.writerow(["" if r.get(k) is None else r.get(k) for k, _ in COLS])
        bal = (f"bring in {t['bring_in_m3']}" if t["bring_in_m3"] else
               f"take away {t['take_away_m3']}" if t["take_away_m3"] else "in balance")
        w.writerow(["Whole job", "total", t["ha"], t["cut_m3"], t["fill_m3"], t["net_m3"], t["ratio"] or "",
                    t["m3_ha"], "", "", "", bal + (f" · borrow {t['borrow_m3']}" if t["borrow_m3"] else ""), ""])
    tmp.replace(path)
    return path


# ---------- Map page ----------

def ramp(dz: np.ndarray, lim: float) -> np.ndarray:
    """Cut red, fill blue, near zero white. Returns (…, 3) floats 0–1."""
    t = np.clip(dz / lim, -1, 1)[..., None]
    red, blue, white = np.array([0.84, 0.19, 0.15]), np.array([0.17, 0.42, 0.80]), np.ones(3)
    return np.where(t >= 0, white + (red - white) * t, white + (blue - white) * -t)


def hillshade(z: np.ndarray, sp: float, az=315.0, alt=45.0, ex=8.0) -> np.ndarray:
    zz = np.where(np.isnan(z), np.nanmean(z), z) * ex
    gy, gx = np.gradient(zz, sp)              # rows run north here (row 0 = south)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, -gy)
    a, b = np.radians(az), np.radians(alt)
    return np.clip(np.sin(b) * np.cos(slope) + np.cos(b) * np.sin(slope) * np.cos(a - aspect), 0, 1)


def map_layers(g, design: np.ndarray, worked: np.ndarray, flow, lim: float | None = None) -> dict:
    """RGB image (row 0 = north) + flow segments in E/N. g: plain E/N grid, row 0 = south, column 0 = west."""
    dz = g.z - design
    if lim is None:
        a = np.abs(dz[worked]) if worked.any() else np.array([0.1])
        lim = float(max(0.05, np.percentile(a, 98)))
    shade = hillshade(design, g.spacing)[..., None]
    base = 0.80 + 0.20 * shade * np.ones(3)
    col = ramp(dz, lim) * (0.75 + 0.25 * shade)
    rgb = np.where(worked[..., None], col, base)
    rgb = np.where(g.mask[..., None], rgb, 1.0)
    img = (np.clip(rgb, 0, 1) * 255).astype(np.uint8)[::-1]
    return {"img": img, "lim": round(lim, 3), "flow": flow,
            "box": (float(g.e[0, 0] - g.spacing / 2), float(g.n[0, 0] - g.spacing / 2),
                    float(g.e[-1, -1] + g.spacing / 2), float(g.n[-1, -1] + g.spacing / 2))}


# ---------- PDF (hand-written, A4 landscape) ----------

W_PT, H_PT = 842.0, 595.0
_WID = {**{c: 556 for c in "0123456789"}, ",": 278, ".": 278, "-": 333, " ": 278, "%": 889, "–": 556, "+": 584,
        "·": 278, "/": 278, "°": 400, "³": 333, "m": 833, "i": 222, "l": 222, "t": 278, "f": 278, "r": 333,
        "I": 278, "j": 222, "M": 833, "W": 944, "w": 722}


def text_w(s: str, size: float, bold=False) -> float:
    return sum(_WID.get(c, 556 if c.isupper() or c.isdigit() else 500) for c in s) * size / 1000 * (1.05 if bold else 1)


def _esc(s: str) -> bytes:
    b = s.encode("cp1252", "replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Page:
    def __init__(self):
        self.ops: list[bytes] = []
        self.images: list[np.ndarray] = []

    def text(self, x, y, s, size=9, bold=False, color=(0.1, 0.1, 0.1), align="l"):
        if align == "r":
            x -= text_w(s, size, bold)
        elif align == "c":
            x -= text_w(s, size, bold) / 2
        self.ops.append(b"%.3f %.3f %.3f rg BT /%s %.2f Tf %.2f %.2f Td (" % (*color, b"F2" if bold else b"F1", size, x, y)
                        + _esc(s) + b") Tj ET")

    def rect(self, x, y, w, h, fill=None, stroke=None, lw=0.5):
        op = b"%.2f %.2f %.2f %.2f re " % (x, y, w, h)
        if fill:
            self.ops.append(b"%.3f %.3f %.3f rg " % fill + op + b"f")
        if stroke:
            self.ops.append(b"%.3f %.3f %.3f RG %.2f w " % (*stroke, lw) + op + b"S")

    def line(self, pts, color=(0, 0, 0), lw=0.5, close=False, dash=None):
        if len(pts) < 2:
            return
        p = [b"%.2f %.2f m" % tuple(pts[0])] + [b"%.2f %.2f l" % tuple(q) for q in pts[1:]]
        d = b"[%s] 0 d " % b" ".join(b"%.1f" % v for v in dash) if dash else b"[] 0 d "
        self.ops.append(b"%.3f %.3f %.3f RG %.2f w 1 J 1 j " % (*color, lw) + d + b" ".join(p) + (b" h S" if close else b" S"))

    def segs(self, segs, color, lw):
        """Many short separate lines in one go."""
        if not segs:
            return
        body = b" ".join(b"%.2f %.2f m %.2f %.2f l" % (a, b, c, d) for a, b, c, d in segs)
        self.ops.append(b"%.3f %.3f %.3f RG %.2f w 1 J [] 0 d " % (*color, lw) + body + b" S")

    def image(self, img: np.ndarray, x, y, w, h):
        self.images.append(img)
        self.ops.append(b"q %.2f 0 0 %.2f %.2f %.2f cm /Im%d Do Q" % (w, h, x, y, len(self.images) - 1))


def write_pdf(pages: list[Page], path: Path) -> Path:
    objs: list[bytes] = []

    def add(b: bytes) -> int:
        objs.append(b)
        return len(objs)

    add(b"")  # 1: catalog (filled last)
    add(b"")  # 2: pages
    f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    kids = []
    for pg in pages:
        xo = []
        for i, im in enumerate(pg.images):
            data = zlib.compress(np.ascontiguousarray(im).tobytes(), 6)
            n = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                    b"/BitsPerComponent 8 /Filter /FlateDecode /Length %d >>\nstream\n" % (im.shape[1], im.shape[0], len(data))
                    + data + b"\nendstream")
            xo.append(b"/Im%d %d 0 R" % (i, n))
        body = zlib.compress(b"\n".join(pg.ops), 6)
        c = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(body) + body + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R /Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> /XObject << %s >> >> >>"
                        % (W_PT, H_PT, c, f1, f2, b" ".join(xo))))
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(bytes(out))
    tmp.replace(path)
    return path


# ---------- The report pages ----------

INK, GREY, CUT, FILL = (0.10, 0.11, 0.13), (0.45, 0.47, 0.50), (0.78, 0.20, 0.15), (0.17, 0.40, 0.78)
M = 36.0          # page margin


def _num(v, d=0):
    if v is None or v == "":
        return "–"
    return f"{v:,.{d}f}"


def _header(pg: Page, rep: dict, title: str, n: int, of: int):
    pg.text(M, H_PT - 44, "GRDX", 18, True)
    pg.text(M + 58, H_PT - 44, f"{rep['project']} · {title}", 13, False, GREY)
    pg.text(W_PT - M, H_PT - 44, f"{rep['made']} · page {n} of {of}", 8, False, GREY, "r")
    pg.line([(M, H_PT - 54), (W_PT - M, H_PT - 54)], (0.8, 0.8, 0.8), 0.6)


def table_pages(rep: dict) -> list[Page]:
    t = rep["totals"]
    # numeric columns: (key, header, width, decimals)
    cols = [("ha", "Area ha", 46, 2), ("cut_m3", "Cut m³", 58, 0), ("fill_m3", "Fill m³", 58, 0), ("net_m3", "Net m³", 54, 0),
            ("ratio", "Ratio", 38, 2), ("m3_ha", "m³/ha", 42, 0), ("max_cut", "Max cut", 44, 2), ("max_fill", "Max fill", 44, 2)]
    name_w, slope_w = 120, 150
    rows = rep["rows"]
    per_first, per = 13, 17
    chunks = [rows[:per_first]] + [rows[i:i + per] for i in range(per_first, len(rows), per)] if rows else [[]]
    pages = []
    for ci, chunk in enumerate(chunks):
        pg = Page()
        y = H_PT - 80
        if ci == 0:          # totals boxes
            bal = (("Bring in", t["bring_in_m3"], FILL) if t["bring_in_m3"] else
                   ("Take away", t["take_away_m3"], CUT) if t["take_away_m3"] else ("Balance", None, INK))
            boxes = [("Area", f"{t['ha']:,.2f} ha", INK), ("Total cut", f"{t['cut_m3']:,} m³", CUT),
                     ("Total fill", f"{t['fill_m3']:,} m³", FILL), ("Net", f"{t['net_m3']:+,} m³", INK),
                     ("Ratio", f"{t['ratio']:.2f}" if t["ratio"] else "–", INK), ("Cut per ha", f"{t['m3_ha']:,} m³", INK),
                     (bal[0], f"{bal[1]:,} m³" if bal[1] is not None else "in balance", bal[2])]
            if t["borrow_m3"]:
                boxes.append(("Borrow", f"{t['borrow_m3']:,} m³", INK))
            bw = (W_PT - 2 * M) / len(boxes)
            for i, (k, v, c) in enumerate(boxes):
                x = M + i * bw
                pg.rect(x + 2, y - 40, bw - 4, 46, fill=(0.96, 0.96, 0.97))
                pg.text(x + 10, y - 10, k.upper(), 7, True, GREY)
                pg.text(x + 10, y - 29, v, 13, True, c)
            y -= 62
            note = f"{t['sections']} section{'s' * (t['sections'] != 1)} and {t['drains']} drain{'s' * (t['drains'] != 1)}. " \
                   "Volumes are bank m³. Balance = total cut against each line's ratio × its fill; " \
                   "drains with spoil on banks keep their dirt to themselves."
            pg.text(M, y, note, 7.5, False, GREY)
            for k, lab in (("no_design", "No design yet: "), ("stale", "Out of date: "), ("left_out", "Not counted: ")):
                if t.get(k):
                    y -= 11
                    pg.text(M, y, lab + ", ".join(t[k]), 7.5, True, CUT)
            y -= 18
        # header row
        x = M
        pg.rect(M, y - 5, W_PT - 2 * M, 17, fill=(0.93, 0.94, 0.95))
        pg.text(x + 4, y, "Name", 7.5, True, GREY)
        x += name_w
        for k, h, w, _ in cols:
            pg.text(x + w - 4, y, h, 7.5, True, GREY, "r")
            x += w
        pg.text(x + 8, y, "Slope % (main · cross, or drain grade)", 7.5, True, GREY)
        pg.text(x + 8 + slope_w, y, "Borrow / import / export m³", 7.5, True, GREY)
        y -= 21
        for r in chunk:
            x = M
            tag = f" ({r['kind']})" if r["kind"] in ("drain", "blend", "overlap") else ""
            pg.text(x + 4, y, r["name"][:24], 8.5, True, INK)
            if tag:
                pg.text(x + 4 + text_w(r["name"][:24], 8.5, True) + 2, y, tag, 7, False, GREY)
            x += name_w
            for k, h, w, d in cols:
                v = r.get(k)
                c = CUT if k == "cut_m3" else FILL if k == "fill_m3" else INK
                pg.text(x + w - 4, y, "–" if v is None else (f"{v:+,.0f}" if k == "net_m3" else _num(v, d)), 8.5, False, c, "r")
                x += w
            pg.text(x + 8, y, r.get("slope") or "–", 8, False, INK)
            pg.text(x + 8 + slope_w, y, (r.get("in_out") or "–")[:48], 8, False, INK)
            pg.text(M + 4, y - 10, r.get("settings", "")[:170], 6.8, False, GREY)
            pg.line([(M, y - 15), (W_PT - M, y - 15)], (0.88, 0.88, 0.88), 0.4)
            y -= 27
        if ci == len(chunks) - 1 and rows:     # totals line
            x = M
            pg.text(x + 4, y, "Whole job", 8.5, True, INK)
            x += name_w
            vals = {"ha": t["ha"], "cut_m3": t["cut_m3"], "fill_m3": t["fill_m3"], "net_m3": t["net_m3"],
                    "ratio": t["ratio"], "m3_ha": t["m3_ha"]}
            for k, h, w, d in cols:
                v = vals.get(k)
                if v is not None:
                    pg.text(x + w - 4, y, f"{v:+,.0f}" if k == "net_m3" else _num(v, d), 8.5, True, INK, "r")
                x += w
        pages.append(pg)
    return pages


def map_page(rep: dict, lay: dict, sections: list[dict], drains: list[dict]) -> Page:
    pg = Page()
    e0, n0, e1, n1 = lay["box"]
    top, bot = H_PT - 66, 52
    aw, ah = W_PT - 2 * M, top - bot
    k = min(aw / (e1 - e0), ah / (n1 - n0))
    w, h = (e1 - e0) * k, (n1 - n0) * k
    ox, oy = M + (aw - w) / 2, bot + (ah - h) / 2
    P = lambda e, n: (ox + (e - e0) * k, oy + (n - n0) * k)
    pg.image(lay["img"], ox, oy, w, h)
    pg.rect(ox, oy, w, h, stroke=(0.7, 0.7, 0.7), lw=0.5)
    fl = lay["flow"]
    if fl:
        amax = max(a for *_, a in fl)
        for lo, hi, lw in ((0.0, 0.15, 0.35), (0.15, 0.45, 0.8), (0.45, 9.0, 1.4)):
            band = [(*P(a, b), *P(c, d)) for a, b, c, d, acc in fl if lo <= np.sqrt(acc / amax) < hi]
            pg.segs(band, (0.10, 0.45, 0.85), lw)
    for s in sections:
        pts = [P(e, n) for e, n in s["coords"]]
        pg.line(pts, (0.05, 0.05, 0.05), 1.0, close=True, dash=(3, 2) if not s.get("design") else None)
        c = np.mean(np.asarray(s["coords"], float), axis=0)
        x, y = P(*c)
        lab = s["name"]
        pg.rect(x - text_w(lab, 8, True) / 2 - 3, y - 3.5, text_w(lab, 8, True) + 6, 12, fill=(1, 1, 1))
        pg.text(x, y, lab, 8, True, INK, "c")
    for d in drains:
        pts = [P(e, n) for e, n in d["path"]]
        pg.line(pts, (0.35, 0.18, 0.05), 1.6)
        x, y = pts[len(pts) // 2]
        pg.text(x + 4, y + 4, d["name"], 7.5, True, (0.35, 0.18, 0.05))
    # legend
    y = 30
    lim = lay["lim"]
    for i in range(41):
        t = (i - 20) / 20
        c = tuple(ramp(np.array([t * lim]), lim)[0])
        pg.rect(M + 40 + i * 4, y, 4, 9, fill=c)
    pg.text(M, y + 1, "Fill", 8, True, FILL)
    pg.text(M + 40 + 41 * 4 + 6, y + 1, "Cut", 8, True, CUT)
    pg.text(M + 40, y - 9, f"{lim:.2f} m", 6.5, False, GREY)
    pg.text(M + 40 + 41 * 4, y - 9, f"{lim:.2f} m", 6.5, False, GREY, "r")
    pg.segs([(M + 260, y + 4, M + 285, y + 4)], (0.10, 0.45, 0.85), 1.2)
    pg.text(M + 290, y + 1, "Flow on the finished design (thicker = more water)", 7.5, False, INK)
    pg.segs([(M + 510, y + 4, M + 535, y + 4)], (0.35, 0.18, 0.05), 1.6)
    pg.text(M + 540, y + 1, "Drain", 7.5, False, INK)
    # scale bar (a round number of metres near 1/5 of the width)
    want = (e1 - e0) / 5
    step = 10 ** np.floor(np.log10(want))
    sb = max(v for v in (step, 2 * step, 5 * step) if v <= want)
    x0 = W_PT - M - sb * k
    pg.rect(x0, y + 2, sb * k, 4, fill=INK)
    pg.text(x0 + sb * k / 2, y - 9, f"{sb:,.0f} m", 7, False, INK, "c")
    nx = x0 - 30
    pg.line([(nx, y), (nx, y + 12)], INK, 1.0)
    pg.line([(nx - 3, y + 8), (nx, y + 12), (nx + 3, y + 8)], INK, 1.0)
    pg.text(nx - 6, y + 1, "N", 9, True, INK, "r")
    return pg


def write_report_pdf(rep: dict, lay: dict | None, sections, drains, path: Path) -> Path:
    pages = table_pages(rep)
    if lay is not None:
        pages.append(map_page(rep, lay, sections, drains))
    n = len(pages)
    for i, pg in enumerate(pages):
        _header(pg, rep, "Cut/fill map" if (lay is not None and i == n - 1) else "Job report", i + 1, n)
    return write_pdf(pages, path)
