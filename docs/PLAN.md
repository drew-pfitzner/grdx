# GRDX — plan 4

Plans 1–3 are done: `docs/archive/PLAN-v1.md` (readers → map views, and **what the files tell us**),
`PLAN-v2.md` (edge blend, water from neighbours, drains + surface in one solve) and `PLAN-v3.md`
(design as triangles, settings, 3D view, cut:fill with the blend, water chips, rain in 3D). Their
decisions still hold. Don't re-read them unless the step needs it.

Same way of working: one step per session. Do the next unticked step, test it, tick it, write a
handover note (5 lines or fewer), stop.

## Where things are


| File | What it does |
|---|---|
| `app.py` | `Api` for the UI. `_ground(on)` natural / sections over natural; `_finished()` the finished ground (sections + drains, cached per event); `_job_surface()` the export TIN; `view3d()` the 3D height grid |
| `grdx/surface.py` | TIN `Surface`, `make_grid`, `survey_grid`, `tin_view` (map triangles) |
| `grdx/design.py`, `lpgrid.py` | Plane / best-fit / Variable (LP, HiGHS) on a knot grid; `rebuild` a saved design |
| `grdx/drain.py` | Drain to exit: flow tree, exits, `check`; a drawn drain as a line exit (`line`, `band_rows`); its floor in the LP (`floor_lp`) |
| `grdx/channel.py` | Drains: path, best-fit invert, cross sections, `burn` into a surface, `carve` into a water grid |
| `grdx/workflow.py` | Locks, hinges (shared edge within 2 cm of a locked neighbour), features |
| `grdx/pondfix.py` | Pond fix (natural or design) |
| `grdx/water.py` | Priority-flood, flow, ponds |
| `grdx/inflow.py` | Water from outside a section: entries on its edge, rows to take it in, where it goes |
| `grdx/report.py`, `export.py` | Job report (PDF/CSV); .ezigrade + others |
| `ui/app.html` | Whole front end (4 `<script>` blocks, later ones wrap earlier functions; the 4th is the 3D view). `draw()` is one per frame (`drawNow` is the real one); heavy map layers go through `layer()` |

Test the UI with headless Chrome against the real `Api`. Use a tiny HTTP bridge that serves
`ui/app.html` with a `window.pywebview.api` shim (fetch → `Api` method), on a **copy** of `projects/WPN`
in the scratchpad, with `project.PROJECTS` and `project.PREFS` pointed at the copy.
After any code change, run `./build_app.sh` (GRDX.app) and `GRDX selftest`.

## Steps

(None yet. Drew adds the next ones.)

## Open

- **Drew test:** load an `.ezigrade` from GRDX onto the tractor controller (from plan 1, step 8).
- **Drew check:** is the "Show grid" button (section heights before a design) still wanted?
- **Drew check:** map pan and zoom feel smooth now (see the note below)?

## Handover notes

**Smooth pan and zoom (2026-12-10).** Each pan step used to redraw every surface triangle (44k, ~23 ms) or survey dot (22k, ~27 ms) once per mouse event. Now `layer()` paints a heavy layer (surface, design patch, dots) into a canvas 20 % bigger than the screen each side; while moving (`moved()`, from drag and wheel) it is only shifted and scaled, and painted sharp 150 ms after it stops or when it runs off its edge. `draw()` is coalesced to one per frame (`drawNow` is the sync one).
WPN copy, headless Chrome: a moving frame 1.3–1.8 ms (was 24–28); moving and settled pictures line up. Tests 91 pass (`lpx` old); selftest OK.
Gotcha: while moving, layers look a touch soft and line widths scale; they sharpen on stop. `tinPaint(R, g, …)` now paints into a given canvas; use `tinBlit(R, alpha)` to draw.
Files: ui/app.html (`layer`, `moved`, `tinBlit`, draw coalescing, dots), docs/.
