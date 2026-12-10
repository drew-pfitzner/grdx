"""Step 7b: job report table, totals with drains, CSV, PDF, map orientation."""
import csv
import re
from types import SimpleNamespace

import numpy as np

from grdx import report

SEC = {"id": "S1", "name": "North", "ha": 10.0, "design": {
    "method": "lp", "ratio": 1.4, "spacing": 5, "bearing": 90, "auto_bearing": True, "main_min": 0.05, "main_max": None,
    "cross_min": None, "cross_max": 0.1, "max_cut": 0.3, "knot": 20, "got": {"main": [0.05, 0.2], "cross": [-0.1, 0.1]},
    "stats": {"ha": 10.0, "cut_m3": 1400, "fill_m3": 1000, "net_m3": 400, "ratio": 1.4, "m3_ha": 140,
              "max_cut": 0.3, "max_fill": 0.2}}}
NODES = {"id": "S2", "name": "South", "ha": 5.0}
DRAIN = {"id": "D1", "name": "Main drain", "spoil": "banks", "shapes": [{"kind": "v", "bank_l": {"on": True}}],
         "stats": {"length_m": 300.0, "cut_m3": 500, "fill_m3": 0, "net_m3": 500, "depth_min": 0.3, "depth_max": 0.6,
                   "grade_min": 0.05, "grade_max": 0.1, "fall_m": 0.2}}


def test_totals_and_drain_spoil():
    r = report.build([SEC, NODES], [DRAIN], "T")
    t = r["totals"]
    assert t["cut_m3"] == 1900 and t["fill_m3"] == 1000 and t["ha"] == 10.0
    assert t["bring_in_m3"] == 0 and t["take_away_m3"] == 0      # drain spoil on banks keeps to itself
    assert t["no_design"] == ["South"]
    row = r["rows"][0]
    assert "main min 0.05 %" in row["settings"] and "cross max 0.1 %" in row["settings"]
    assert row["slope"] == "main 0.050–0.200 · cross -0.100–0.100"
    # spoil into the balance: the drain's 500 m³ is spare dirt for the job
    t2 = report.build([SEC], [{**DRAIN, "spoil": "balance"}])["totals"]
    assert t2["take_away_m3"] == 500


def test_csv_and_pdf(tmp_path):
    r = report.build([SEC, NODES], [DRAIN], "T")
    p = report.write_csv(r, tmp_path / "job.csv")
    rows = list(csv.reader(open(p, encoding="utf-8-sig")))
    assert rows[0][3] == "Cut m³" and len(rows) == 1 + 3 + 1 and rows[-1][0] == "Whole job"
    g = SimpleNamespace(e=None, n=None, spacing=5.0, mask=np.ones((40, 60), bool), z=np.zeros((40, 60)))
    g.e, g.n = np.meshgrid(np.arange(60) * 5.0, np.arange(40) * 5.0)
    d = np.zeros((40, 60))
    d[30:, 45:] = 0.2                                    # fill in the north-east corner only
    lay = report.map_layers(g, d, d != 0, [(0, 0, 50, 50, 1e4)])
    img = lay["img"]
    assert img[0, -1, 2] > img[0, -1, 0] and (img[-1, -1] == img[-1, 0]).all()   # row 0 = north, blue top-right
    pdf = report.write_report_pdf(r, lay, [{"name": "North", "coords": [[0, 0], [100, 0], [100, 100]], "design": 1}],
                                  [{"name": "Main drain", "path": [[0, 0], [200, 150]]}], tmp_path / "job.pdf")
    b = pdf.read_bytes()
    assert b.startswith(b"%PDF-1.4") and b.rstrip().endswith(b"%%EOF")
    xref = int(re.search(rb"startxref\n(\d+)", b).group(1))
    assert b[xref:xref + 4] == b"xref"
    assert b.count(b"/Type /Page ") == 2


def test_overlap_row_counts_ground_once():
    from grdx import report as R
    rec = {"method": "plane", "ratio": 1.3, "spacing": 5, "bearing": 0, "main_pct": 0.1, "cross_pct": 0,
           "stats": {"ha": 1.0, "cut_m3": 100, "fill_m3": 70, "net_m3": 30, "ratio": 1.43, "m3_ha": 100,
                     "max_cut": 0.1, "max_fill": 0.1}}
    a = {"id": "A", "name": "A", "ha": 1.0, "design": rec,
         "overlap_lost": {"m2": 500.0, "cut_m3": 10, "fill_m3": 5, "by": ["B"], "by_id": ["B"]}}
    rep = R.build([a], [])
    ov = [r for r in rep["rows"] if r["kind"] == "overlap"]
    assert len(ov) == 1 and ov[0]["cut_m3"] == -10 and ov[0]["fill_m3"] == -5
    assert rep["totals"]["cut_m3"] == 90 and rep["totals"]["fill_m3"] == 65
    assert R.build([a], [], skip=["B"])["totals"]["cut_m3"] == 100      # the winner left out: A's ground counts
