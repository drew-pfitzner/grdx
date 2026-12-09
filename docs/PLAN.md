# GRDX — plan 3

Plans 1 and 2 are done: `docs/archive/PLAN-v1.md` (readers → map views, and **what the files tell us**)
and `docs/archive/PLAN-v2.md` (edge blend, water from neighbours, drains + surface in one solve; its
decisions still hold). Don't re-read them unless the step needs it.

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
| `ui/app.html` | Whole front end (4 `<script>` blocks, later ones wrap earlier functions; the 4th is the 3D view) |

Test the UI with headless Chrome against the real `Api`. Use a tiny HTTP bridge that serves
`ui/app.html` with a `window.pywebview.api` shim (fetch → `Api` method), on a **copy** of `projects/WPN`
in the scratchpad, with `project.PROJECTS` and `project.PREFS` pointed at the copy.
After any code change, run `./build_app.sh` (GRDX.app) and `GRDX selftest`.

## Steps

- [x] **13. Design as triangles, and an easy delete** (Drew, 2026-12-10). A section's design shows as
      triangles joined to the ground round it, not as grid squares, so a shelf or step between design
      and natural shows in the shading. Coloured by height like the map (cut/fill in the Difference view).
      A section can be deleted from its row in the list (✕) or with the Delete key.

- [x] **14. Settings you can understand** (Drew, 2026-12-10). Found: S3 went "no design fits" because
      Smooth sat at 0 (grade may never change, so no plane drains to the exit), and the slider has
      no way back to "off". Make each limit slider read "off" at its loose end, so dragging back
      turns it off. Add a "Reset limits" button. Use plain names and a one-line "what this does" under
      each control (hover or ⓘ). When no design fits, name the limit that blocks it ("Smooth is too
      tight"), not "try more smoothing". Hide the rarely used limits (Height, Import, Knots, Hold)
      under "More".
- [x] **15. 3D view** (Drew, 2026-12-10). A 3D button: the finished ground (or natural, or both),
      with the camera free to drop low and look across it. Height can be stretched (×1–×50) so a
      10 cm step shows. Cut/fill colours, the section outline and drains on it. Bundle any library
      (no web at runtime).

- [x] **16. Cut : fill counts the blend** (Drew, 2026-12-10). Found: S3 balanced at 1.3 inside the outline
      (6,590 / 5,069), but its 40 m blend cut 3,291 and filled 134, so the job had 3,117 m³ to take
      away. By default the section's balance must include its blend: section + blend cut = ratio ×
      (section + blend fill), with Import on top as now. Simple way first: solve, work out the blend,
      move the section's import by the blend's shortfall, solve again (2–4 rounds, stop within
      max(10 m³, 0.5 %)). If that's too slow or doesn't settle, put the blend in the LP: each edge
      cell's step × its share of the band area (linear while the lean cap isn't hit). A tick "Balance
      with the blend" (on) for the old way. Report: S3 + blend at 1.3, "in balance". Re-test the
      speed targets (preview < 1 s, full 5 m solve < 10 s). Works for every method, not just Drain.
- [x] **17. Water always on, as map chips** (Drew, 2026-12-10). Flow lines and ponds on by default,
      on whatever ground the map shows (natural or design). Two small chips on the map (top bar or
      a corner): 💧 Flow, ◯ Ponds, to turn each off. Move the water settings (lines ≥ ha, ponds ≥ cm,
      scope) and the pond list up the side panel, above Sections' detail; Fix a pond stays below.
      Think about the side panel's order generally: what's used most goes first. Keep it quick:
      water must not slow the map (reuse the 3D water fetch; one request per event).
- [x] **18. Rain in 3D** (Drew, 2026-12-10). Set a storm (mm per hour and how long it rains, or total
      mm; a soak-in loss, mm/h) and watch it run off the ground shown, in the 3D view: play, pause,
      a time slider, speed. A 2D shallow-water model on a grid (local inertial, numba), solved in
      Python first, then the frames sent to the view (water depth per cell every minute or so).
      Show depth on the ground, and where it leaves the survey. Say how much runs off, how much
      stands where, and for how long. Target: a 1 h storm plus 3 h of draining on 50 ha in < 10 s;
      whole survey on a coarser grid.

## Open

- **Drew test:** load an `.ezigrade` from GRDX onto the tractor controller (from plan 1, step 8).
- **Drew check:** is the "Show grid" button (section heights before a design) still wanted?

## Handover notes

**Step 18 (2026-12-10).** `grdx/rain.py`: local-inertial shallow water (numba, parallel, 4 fused loops a step), edges let water out, soak-in as a loss; frames one byte a cell (depth 2 m·(b/255)²), ~150 a storm. `Api.rain(sid, storm)` runs on the 3D view's area (~60k cells, ≥ 2 m; finished ground has drains carved), cached per event/storm. 3D bar 🌧 Rain: mm/h + hours or total mm, soak-in, hours after; play/pause (space), time slider, ½–4×; water skin on plain earth, posts where it leaves; summary (ran off, soaked, standing, wet ≥ 1 h / 3 h, where it leaves and stands: click to look).
WPN copy: S3 area 71 ha at 4 m, 1 h + 3 h: 5–7 s (40 mm/h 7.2 s); whole survey 624 ha at 12 m: 2.2 s; water in = out + stands + soaked (0 m³ off). Frame update 3 ms JS. App selftest runs rain: 2.0 s (6 s the first time, numba builds its cache). Tests 91 pass (`lpx` old).
Gotcha: the shader now uses the vertex alpha (ponds a little lighter) and keeps the canvas opaque; the rain is dropped when the ground, area or job changes (Run again). Ids: `rAfter`, not `rDrain` (taken by Min fall).
Files: grdx/rain.py, app.py (`rain`, `_area3d`, selftest), ui/app.html (3D rain), tests/test_rain.py.

**Step 17 (2026-12-10).** 💧 Flow / ◯ Ponds chips in the top bar (`#wChips`, on by default; the old panel buttons are gone). `waterGet(scope, on)` caches one promise per scope/ground/event/settings, shared by the map and 3D (3D water now on by default too); natural over the whole survey is kept across events. Panel order: Sections list → paddock totals → Water (scope, lines ≥, ponds ≥, 5 ponds, ▸ more) → section detail → Drains → Features → Fix a pond → Report.
Also: paddock totals now count each blend (`workflow.totals(blends=)`, as the report does): WPN copy S3 reads 7,075 / 5,433 · in balance. WPN copy: startup 1 water request, Design view +1, back to Natural 0 (0.1 s), 3D 0, an event +1. No JS errors; tests 89 pass (`lpx` old); selftest OK.
Gotcha: `TL` (timeline) gives the event count for the cache key; before it loads, the key has no event part.
Files: ui/app.html (chips, `waterGet`, panel order), app.py (`_blend_stats`), grdx/workflow.py.

**Step 16 (2026-12-10).** `Api._solve`: the blend is in the solve. Each section cell counts (1 + band cells leaning on it) in the balance row and the cost (`blend.edge_share`, `mult` in `lpgrid._stage`, `w` in `design.balance`); then the real band is measured and the leftover goes in as an import (`_blend_m3`). Variable/Drain: a 20 m pass first for the band widths, one fine solve, then a level lift of ≤ 1 cm (`nudge`) instead of a second solve. Saved as `rec["blend_bal"]` (ratio, rounds, lift_mm). Tick "Balance with the blend" (`bBal`); with it on, changing the blend re-solves. Stats bar and report say "S3 + blend at 1.30 · in balance".
WPN copy: S3 now 7,075 / 5,433 = 1.30 with blend (was 9,881 / 5,203, take away 3,117), 3.0 s. Temp 50 ha square: Variable 5 m 8.1 s (old way 7.6), Drain 6.2 s, 20 m previews 0.3 s. Tests 89 pass (`lpx` one still fails, old). Selftest OK.
Gotcha (old, not fixed): S3's own settings (Max cut 0.1) say "no design fits" on the 20 m preview grid; the full 5 m solve is fine. Drew's real S3 keeps its old design until he re-solves it.
Files: app.py (`_solve`, `set_blend`), grdx/blend.py, design.py, lpgrid.py, whynot.py, report.py, ui/app.html, tests/test_design.py.

**Step 14 (2026-12-10).** Smooth / Max cut / Max fill sliders: right end = off (`SL`, `slTo`, `slFrom`). Reset limits button (`bLpReset`, one event). ⓘ Explain shows a `.help` line under each setting (on by default, kept in localStorage). Height, Import, Knots, Hold under "More limits" (opens itself when one is set). Why-not adds "Turn Smooth off" and scrolls into view; lpgrid's no-fit message no longer says "more smoothing".
Drew's S3 "no fit" was Smooth = 0; headless Chrome: Smooth 0 → fixes offered → Turn Smooth off solves; Reset clears max cut 0.01 and solves. Tests 88 pass (`lpx_matches_ezigrade` still fails, old). Files: ui/app.html, grdx/whynot.py, grdx/lpgrid.py.

**Step 15 (2026-12-10).** 🧊 3D button: `Api.view3d(sid)` gives natural + finished heights on one grid (~250k points: S3 at 2 m, whole job at 6 m, 0.2 s, cached per event). Plain WebGL in the 4th script (no library): Finished / Natural / Both (natural as see-through skin), Height or Cut/fill colour, Stretch ×1–50, Section / Whole job, Low / Top, hover reads natural, finished, cut/fill. Reloads after any event and on a new selection; Esc closes.
Gotcha: a canvas needs width/height 100%, not just inset:0 (it stays 300×150). Lines are 1 px (WebGL). Selftest OK. Files: app.py (`view3d`), ui/app.html, docs/.
15b: 💧 Water in the 3D bar: `Api.water` on the ground shown (finished or natural), using the Water panel's line/pond limits. Ponds are flat squares at the pond level, shaded by depth; flow lines are ribbons, wider for bigger catchments; hover gives the depth and the pond's m³. Whole WPN: 153 ponds, 8,164 ribbons, no JS errors.

**Step 13 (2026-12-10).** `Api._patch` (in `_cf`): the section's cells + outline points + blend band + survey points out 40 m past them (heights from the finished ground without the section), one TIN, shaded with natural's k; sent as `patch` with every design/preview. `drawDesign` paints it with `tinPrep`/`tinPaint` (height, or cut/fill in Difference) at the map's alpha; squares only for timeline ghosts. ✕ on each section row and Delete/Backspace call `deleteSection` (one event, ⌘Z undoes; a locked one says why).
WPN copy: S1 patch 2,974 pts / 5,896 triangles, saved 0.17 s, 20 m preview 0.11 s; the step down to exit 1 shows at the NE corner. Headless Chrome: ✕, Delete key and undo work, no JS errors. Selftest OK; tests 88 pass, `lpx_matches_ezigrade` still fails (old).
Gotcha: past the patch the plain natural TIN shows; with Surface off the patch still draws over the dots. Survey points inside the band are dropped (the band cells carry it).
Files: app.py (`_patch`), ui/app.html (drawDesign, legend, section row ✕, Delete key), docs/.
