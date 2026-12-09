# GRDX — plan 2

Plan 1 (steps 1–9d: readers, surface, water, plane/LP/drain designs, why-not, drains, workflow,
pond fix, report, export, app, map views) is done and archived in `docs/archive/PLAN-v1.md`.
Go there for the decisions, **what the files tell us** (formats, EziGrade's LP) and the old
handover notes. Don't re-read it unless the step needs it.

Same way of working: one step per session. Do the next unticked step, test it, tick it, write a
handover note (5 lines or fewer), stop.

## Where things are

| File | What it does |
|---|---|
| `app.py` | `Api` for the UI. `_ground(on)` natural / sections over natural; `_finished()` the finished ground (sections + drains, cached per event); `_job_surface()` the export TIN |
| `grdx/surface.py` | TIN `Surface`, `make_grid`, `survey_grid`, `tin_view` (map triangles) |
| `grdx/design.py`, `lpgrid.py` | Plane / best-fit / Variable (LP, HiGHS) on a knot grid; `rebuild` a saved design |
| `grdx/drain.py` | Drain to exit: flow tree, exits, `check`; a drawn drain as a line exit (`line`, `band_rows`); its floor in the LP (`floor_lp`) |
| `grdx/channel.py` | Drains: path, best-fit invert, cross sections, `burn` into a surface, `carve` into a water grid |
| `grdx/workflow.py` | Locks, hinges (shared edge within 2 cm of a locked neighbour), features |
| `grdx/pondfix.py` | Pond fix (natural or design) |
| `grdx/water.py` | Priority-flood, flow, ponds |
| `grdx/inflow.py` | Water from outside a section: entries on its edge, rows to take it in, where it goes |
| `grdx/report.py`, `export.py` | Job report (PDF/CSV); .ezigrade + others |
| `ui/app.html` | Whole front end (3 `<script>` blocks, later ones wrap earlier functions) |

Test the UI with headless Chrome against the real `Api`. Use a tiny HTTP bridge that serves
`ui/app.html` with a `window.pywebview.api` shim (fetch → `Api` method), on a **copy** of `projects/WPN`
in the scratchpad, with `project.PROJECTS` and `project.PREFS` pointed at the copy.
After any code change, run `./build_app.sh` (GRDX.app) and `GRDX selftest`.

## Decided (Drew, 2026-12-09)

- **No** ponding allowance: designs drain fully or say why not.
- **No** automatic exit search: Drew picks exits, or uses the natural ones.
- Sections stay one at a time. They must work with their neighbours (step 11).

## Steps

- [x] **10. Edge blend.** Each section gets a **blend distance** (m, default 20) and a **max blend
      grade** (%). Outside the outline, the design eases back to natural over that band, so there is
      no cliff at the edge. Where the band meets another designed section, skip it (the hinge joins
      them). The blend is part of the section: its cut and fill count in the section's totals and the
      job report (its own line too). It shows in the Design and Difference maps, the profile, ponding
      and the `.ezigrade` export. It's a setting in the design panel and saved with the design (one
      event). **Test on WPN:** S1 with 20 m: the step at the outline < 2 cm; blend grade ≤ the max;
      meets natural at the outer edge; time. Check for any new ponds the blend makes outside the section.

- [x] **11. Water from neighbours.** When a section is solved with Drain to exit, look at the water
      that arrives at its edge from outside: from finished neighbours (locked or not, using their
      current designs) and from natural ground uphill. The design must take that water in where it
      arrives (the edge sits low enough for it to enter) and carry it to an exit, or the why-not report
      says it can't. The panel says what it takes in: "takes 12 ha from outside, sends it to exit 2".
      **Test on WPN:** two touching sections, the upper one done first. Ponding on Design shows no
      new ponds along the shared edge; compare against solving without it.

- [x] **12. Drains and surface together.** In Drain to exit, a drain line can be an exit along its
      whole length, not just a point. One solve shapes the surface **and** the drain floor (min grade,
      max depth, its outlet), and trades drain depth against surface dirt. The result saves as one
      event: the section design + the drain. Split it if it's big:
      **Test on WPN:** a field with a natural low line: compare surface alone vs. drain + surface
      (m³, time); Ponding on Design is clear.
  - [x] **12a.** An existing drain as a line exit at its current floor.
  - [x] **12b.** The drain floor solved in the same LP (min grade, max depth, outlet); one event for both.

## Open

- **Drew test:** load an `.ezigrade` from GRDX onto the tractor controller (from plan 1, step 8).

## Handover notes

**Step 10 (2026-12-09).** `grdx/blend.py`: outside the outline design = natural + Δ·(1 − d/W), Δ = edge step, W = blend m, widened so |Δ|/W ≤ max % (≤ 5×). Stops inside any designed section. In `Api._ground` (so maps, water, profile, export, report map), `_layers()` cached per event; band cells in the design preview, export points, and a "<name> blend" report line. UI: Blend m / max % in the design panel; changing it on a saved design = one event (`set_blend`), no re-solve.
WPN S1 20 m / 1 %: step at outline ≤ 7.5 mm, lean ≤ 1.00 %, 7 mm at the outer edge, 169/57 m³, 0.02 s; no new ponds outside S1.
Gotcha: cell-to-cell grade in the band reaches 1.85 % (p99 0.99): the section's own kinks along the edge fan out and fade. Designs from before step 10 have no blend (box shows 0). Headless Chrome on a WPN copy: boxes → one event, panel + report lines right, no JS errors; the older Paddock block still leaves blends out. Selftest OK.
Files: grdx/blend.py (new), app.py, grdx/report.py, grdx/sections.py (`set_blend`), grdx/workflow.py (fingerprint skips blend), ui/app.html.

**Step 11 (2026-12-10).** `grdx/inflow.py`: water run over the whole survey on the finished ground without the section (`Api._arrivals`, cached per event); where it reaches the rim with nowhere lower to go is an entry. Drain to exit gets one row per entry: nearest edge cell ≤ entry height − min fall (tag "inflow", why-not offers "Leave that water out"). `rec["inflow"]` = ha in, ha per exit, stuck. UI: "Take water from outside" box (on by default) and a "Takes 145 ha from outside…" line.
WPN copy: S2 drawn on S1's north edge, solved first with an exit 0.3 m below natural on the shared edge. S1 without: a 9 m³ pond (13 cm) on the shared edge; with: none, +39/+28 m³. Arrivals 0.45 s, S1 solve 0.5 s. The ~2,150 m³ pond at S1's exit 1 is there both ways (it straddles the exit, not the join).
Gotcha: the preview solves on 20 m, so its ha differs (179 vs 145 at 5 m). A design isn't flagged when a neighbour changes later, so re-solve it by hand. S1 takes 134 ha at one entry right by its exit 1. Headless Chrome: panel text and the tick box work, no JS errors. Selftest OK.
Files: grdx/inflow.py (new), app.py (`_ground` skip, `_arrivals`), grdx/workflow.py, grdx/lpgrid.py, grdx/whynot.py, ui/app.html, tests/test_inflow.py.

**Step 12a (2026-12-10).** A drawn drain is now the exit along its line, not as 20 m squares: `drain.line` = cells it crosses, each held ≥ floor + the drain's min depth (exit points carry `floor`/`depth` from `channel.as_exits`). Inside the knot squares it runs through, cells (and the corner knot cells, and the line cells) get their own height (`free_cells`, extra LP columns), and `band_rows` makes them fall to the line (8 ways). Side cells fall into the square, and each corner knot sits ≥ its cell. `check`/`outlets_ks` count only the line.
WPN copy: S1 + a drain on its low line: the old 6c answer said OK but left a 208 m³ pond on Design; now 687/528 m³ (surface alone 682/524) + 302 m³ drain, 0.6 s, no ponds. 50 ha test section + 919 m drain: alone 2,787/1,991 m³ in 5.4 s; with the drain 2,631/1,879 + 739 m³ drain in 6.2 s; no ponds either way.
Gotcha: a bilinear square can't make a V, which is why the free cells are there. The 4-way band tree left a square that touched the drain only at a corner cut off. The drain's own report is on station centres, so its min depth can read 0.29 m. Old 6c designs are now checked on the line, so they may show stuck cells.
Files: grdx/drain.py, grdx/lpgrid.py (free columns, `always` in stage 1, floor tags), grdx/channel.py (`as_exits` floor), grdx/whynot.py ("floor"), ui/app.html (exit text), tests/test_channel.py.

**Step 12b (2026-12-10).** "Shape the drain floor too" (on by default with a drain as the exit): `channel.floor_spec` (stations, ground without the section, limits; new `max_depth`) → `drain.floor_lp`: floor + cut-area columns, rows for grade, outlet/inlet/pins, min/max depth (on Design: the section's own cells), area tangents (cost m³ like field dirt), line cells ≥ floor + min depth. `design.set` carries `_drain`; replay sets the drain's invert + stats (one event). UI: tick box, result line, Max depth box on the drain.
WPN copy, 12a's setups (field cut/fill + drain cut): S1 alone 682/524; 12a 736/566 + 338 = 1,640 m³; 12b 313/241 + 454 = 1,008 m³, 0.8 s. Big 50 ha + 919 m drain: alone 2,787/1,991 (5.3 s); 12a 2,623/1,874 + 740 = 5,237; 12b 2,608/1,863 + 717 = 5,188, 7.7 s. Every cell drains, no ponds on Design. 12a with outside water had no answer on a fresh low-line drain; 12b does.
Gotcha: the 20 m preview can't make the V (no free cells), so it can show "can't reach" (the panel says so); 12a there had no answer at all. The drain's timeline lane gets no dot (the event is the section's); restoring only the section leaves the drain floor. Another section using the same drain isn't flagged. Drain spoil isn't in the section balance. test_lp `lpx_matches_ezigrade` fails before and after (the survey .lpx has no grade vars; not this step).
Files: grdx/channel.py, grdx/drain.py, grdx/lpgrid.py (`xc` column cost/bounds), grdx/sections.py, grdx/whynot.py, app.py, ui/app.html, tests/test_channel.py.
