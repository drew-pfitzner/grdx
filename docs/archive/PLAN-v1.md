# Landform — build plan

Drew's own land-forming design app, to replace EziGrade (Windows-only, $300/yr, clunky).
Same way of working as Magic Formula: one step per session. Do the next unticked step, tick it,
write a handover note, stop.

## Decisions (draft 2026-12-09, confirm with Drew)

- **App = pywebview** (native Mac window, Python backend, HTML/JS front end), packaged like
  `../Magic_Formula/build_app.sh`. Runs locally. No Claude API, no cloud.
- **Plain data.** A project is a folder: survey points (CSV), section polygons (GeoJSON), design
  settings (JSON), results (`.npz`). You can open every file without the app.
- **Section by section.** The polygon is the unit of work. You draw a section, design it, then lock it.
  Locked neighbours hold their shared edge, so the next section joins on with no step.
- **Grid solver, not triangles.** Each section is put on a regular grid (default 5 m) that follows
  the main-slope bearing. This is fast, matches what the controller wants, and makes slopes easy to
  constrain. The surveyed points stay as the "natural" truth for volumes and export.
- **Solver = linear programming with HiGHS** (`scipy.optimize.linprog`, free). It does the same job as
  EziGrade's lp_solve, but is much faster.
- **Coordinates: MGA zone 55 (GDA2020/94), metres.** This is what the survey files are already in.

## What the files tell us (`WPN - Survey/`)

| File | What it is | Readable? |
|---|---|---|
| `WPN Survey.path` | Raw survey: E, N, Z, run-flag (0 = new run), 22,341 pts, 6 runs | Yes, CSV |
| `*.ezigrade` | Export, "Version 2.1.2", LevelGuide heritage. `#Grid1` (origin, bearing, spacing), `#Field` polygons (E,N vertex list), `#Points` (index, pt#, E, N, natural, **design**, code), `#Surface` (TIN triangles). 34,145 pts | Yes, text. Fully decoded |
| `*.cdsdat` | EziGrade job: an OLE compound file (like an old .doc). `database` stream = 123-byte records (int index, int pt#, float64 E, N, float32 Z, …). Also holds `gradingfieldssmooth` (section polygons), surfaces and contours | Points yes. Rest partly |
| `*.lpx` | **The linear program EziGrade hands to lp_solve.** It shows exactly how EziGrade designs (below) | Yes, text |
| `*.kml` | 35k coloured polygons + 5.5k contour lines, for Google Earth | Yes |
| `.U03`, `_mark.path` | Empty | – |

**EziGrade's maths, read straight out of `wpn - design 1.lpx`:**
- Each point gets two variables: cut `X` and fill `Y`. Design = natural − X + Y.
- Objective: minimise Σ (triangle area × (X + Y)). In other words, the least dirt moved.
- Each triangle has a grade variable `C`, bounded between 0.0002 and 0.2 (min and max grade).
- `X ≤ 0.300`: a 0.3 m max cut at each point.
- One balance row: Σ area·cut·48.0 − Σ area·fill·67.2 ≥ 0, which is a **cut/fill ratio of 1.4**.
  (Confirmed in step 5: X is cut, Y is fill. The objective is Σ area·X, cut only; a second row
  asks cut ≥ 1.2 × fill. The bearing comes out of the triangle rows.)

So we know exactly what to match. Our version will be the same idea on a grid, with extra features added.

## Features (from the EziGrade + OptiSurface manuals, plus your list)

**Design methods (per section)**
1. **Plane, set slopes.** You type the main and cross grade. Height is auto-set to balance cut/fill.
2. **Best-fit plane.** Least squares, then balanced. It reports the natural fall so you can see it.
3. **Variable slope (optimised surface).** The LP minimises dirt subject to: main slope min/max,
   cross slope min/max, smoothing (max change in grade per metre, like OptiSurface's "m/%"),
   max cut, max fill, min/max elevation, and cut/fill ratio. This is the OptiSurface "1Way" and
   EziGrade "Constrained Surface of Best Fit" in one.
4. **Drain-to-exit ("all-way").** No set bearing. Every cell must fall to an exit at a minimum
   grade. Method: find the flow tree to the exit (priority-flood). Add "this cell ≥ downstream
   cell + min fall" as LP rows, then solve. Re-route the tree on the result and solve again
   (2–3 rounds). This guarantees no ponding by construction. It comes in two modes (Drew, 2026-12-09):
   - **4a. Where it wants to go.** The exits are found from the natural surface, at the low points
     where water already leaves. The design just tidies the fall.
   - **4b. Divert.** You place the exit somewhere new. The solver tries to make all the water go
     there within your limits.

**When it can't be done ("why not" report).** Sometimes 4b, or any tight design, has no answer. In
that case the solver does not just fail. It solves again with each limit allowed to stretch, at a
penalty for every bit of stretch. It then reports the cheapest fixes it found, for example:
- "Max cut needs to be 0.42 m (not 0.30) in the shaded strip", or
- "Min grade needs to drop to 0.01 %", or
- "Bring in ~850 m³ (or borrow it from here)", or "~600 m³ has to go out", or
- "Move the exit 40 m north".

Each fix is a button that applies it and solves again. This is standard LP "elastic" constraints,
so it costs one extra solve.

**Controls**
- **Exit points.** Click a point on the edge and fix its height (or "natural − x m"). There can be several.
- **Max cut / max fill** for the whole section, plus **no-go polygons** (zero cut, e.g. shallow topsoil,
  trees, pipes) and **cut-only polygons**.
- **Borrow areas.** A polygon where extra cut is allowed and counted outside the balance. The section
  then imports that volume. You can also set "import X m³" or "export X m³" directly (OptiSurface style).
- **Cut/fill ratio** (default 1.4, the figure in your file).
- **Hinge to locked neighbours.** Shared-edge heights are fixed from the locked section.
- **Fixed points / fixed lines.** Hold a gateway, a channel bank, or a road at its height.

**Water**
- **Flow lines ("tributaries").** Flow accumulation drawn as blue lines, thicker for more catchment.
  Shown on natural and design, so you can see where the water goes before and after.
- **Ponding map.** Depth and volume of every hollow (fill-to-spill). You can click one to see its depth,
  area and spill point.
- **Catchment to the exit.** The area that drains to each exit point. Cells that do not drain there
  are flagged red.

**Reports and views**
- Map: cut/fill colours, contours, flow, ponding, satellite background (when online).
- Live stats panel: area, cut m³, fill m³, ratio, m³/ha, max cut/fill, slope range.
- Profile tool: draw a line and see natural vs design.
- Haul arrows (later): an approximate direction of earth movement.

**Drains (Drew, 2026-12-09)**
- **Path.** Draw the drain as a line on the map and drag its points to edit it.
- **Profile (long section).** Natural ground and design invert are shown along the drain. Set the
  inlet and outlet heights, min and max grade, min depth, and smoothing. "Best fit" chooses the
  cheapest invert, and you can drag the profile points by hand.
- **Shape (cross section).** V, flat-bottom (trapezoid) or box. Set the base width, the depth, and the
  batter for each side separately (as 1:x or %). Choose banks on or off for each side, with height,
  top width and batter. The edge can be "batter to field" (run the batter out until it meets the
  design or natural surface), or set by a fixed width.
- **Shape can change along the drain.** The cross section can differ between chainages, for
  example wider near the outlet.
- **Merge.** The drain is cut into the design surface (or the natural surface, if it is on its own).
  Spoil can go to the banks or into the section balance.
- **Drain as an exit.** A section can use a drain as its exit line, so the paddock falls into the
  drain and the drain carries the water to the outlet.
- **Report.** Cut and fill for the drain alone, its length, and a chainage table (CSV).

**Job report (Drew, 2026-12-09)**
- **One line for each section and each drain:** area (ha), cut m³, fill m³, net, ratio, m³/ha,
  max cut, max fill, slope range, borrow/import/export, and the settings used.
- **Whole-job totals:** total cut, total fill and net. Any imbalance is shown as dirt to bring in
  or take away.
- **Map page:** the cut/fill map of the whole job with section and drain labels, and the flow lines on
  the finished design.
- **Output:** a printable PDF and a CSV of the same table, so it opens in Excel. The report
  updates live in the app as sections change.

**Look and speed (Drew, 2026-12-09): beautiful, clean, very visual, and iterate fast.**
- **Layout.** A big map fills the window. The settings panel sits on the right, with sliders and a
  box to type a number. A small live-stats strip runs along the bottom (cut, fill, ratio, ponding,
  "drains ✓"). There are no pop-up dialogs and no menus to dig through.
- **Visuals.**
  - A smooth cut/fill colour ramp (red = cut, blue = fill), hill-shade, and contours.
  - Animated flow lines, so water visibly runs to the exit.
  - Ponding shown as a translucent blue.
  - A 3D view you can tilt, with a vertical-exaggeration slider.
  - A before/after swipe slider, natural vs design.
  - Click anywhere to see the natural height, design height, cut/fill and slope at that spot.
- **Live updates.** Moving a slider or dragging an exit re-solves straight away on a coarse preview
  grid (about 20 m), which should take well under a second. When you stop, it refines to the full
  grid in the background, and the map sharpens. Only the section you're working on re-solves.
- **Compare.** Pin two points from the timeline to see their numbers and maps side by side.

**Timeline: going back (Drew, 2026-12-09)**
- **Everything is logged.** Every action is saved as a numbered event: drawing or editing a polygon,
  changing a setting, a solve, adding a drain, a merge or a lock. Each event stores the settings and
  the design heights of the section it changed. The log is never edited, only added to. It lives in
  the project folder (`history/`), so it survives closing the app or a crash.
- **Timeline strip.** It runs along the bottom of the window, with one lane per section and drain.
  Each event is a dot, labelled with its time, what changed, and cut/fill. Hover over a dot to see a
  ghost of that state on the map. Click it to preview it with the full numbers.
- **Restore is never destructive.**
  - "Restore this section to here" rolls back only that section. Others stay as they are.
  - "Restore whole job to here" rolls back everything.
  - Either way, the restore is added as a new event, so you can undo the undo. Events "in the future"
    of the point you restored to stay visible (greyed), so nothing is lost.
- **Reset to natural.** This copies natural heights to design, for a whole section or for an area
  you brush or draw. It is also just an event, so it shows on the timeline and can be undone.
- **Bookmarks.** Name an event (e.g. "before diverting to NE corner") so it stands out on the strip.
- **Undo/redo** (⌘Z / ⇧⌘Z) steps along the same log.
- **Tech for speed.** The front end uses WebGL map and 3D rendering (MapLibre + deck.gl, bundled so
  it works offline). The backend uses numpy/scipy, HiGHS with warm starts, and numba for the
  flow and ponding code. Rendering stays in the browser. Python only sends grids.
- **Speed is checked in each step, not left to the end.** Step 5 sets the targets: preview < 1 s and
  full 5 m solve < 10 s on a 50 ha section. Later steps must not slow these down.

**Settings change every job.** Every number (ratio, max cut, grades, smoothing, grid) is set per
section. You can save named presets, and each design keeps a record of the settings it was made with.

**Import:** `.path` is the main one: it is the scraper-bucket survey. Also `.ezigrade`, `.cdsdat`
(points), CSV (E,N,Z) and KML boundary.
**Export:** `.ezigrade` is **the one that matters**: the controller reads it directly, so this alone is
enough. It must exactly match the 2.1.2 layout. Optional extras: KML
(cut/fill + contours like EziGrade's), GeoJSON/shapefile, CSV (E,N,natural,design,cut/fill),
LandXML TIN (open standard for Trimble/Topcon office software). Trimble `.gps` and AGD formats
are not published, so they are left out unless needed.

## Build steps

- [x] **1. Read & view.** Project folder layout, readers for `.path`, `.ezigrade`, `.cdsdat` points.
      pywebview window with a map of the WPN survey points coloured by height. Test: point counts
      match (22,341 / 34,145).
- [x] **1b. Look & feel mockup.** A clickable mockup of the main screen (map, settings panel, stats
      strip, timeline strip, 3D, swipe) using the WPN data, published as an Artifact. **Drew signs off the look**
      before more is built on it.
- [x] **2. Surface + sections.** TIN from points (scipy Delaunay), grid sampling at bearing. Draw,
      edit and save section polygons on the map. Import EziGrade's `#Field` polygons. **Every edit goes
      through the event log from day one**, so the step 4b timeline has nothing to retrofit.
- [x] **3. Water on natural.** Priority-flood fill, flow direction, accumulation lines, ponding
      map + table. Test against a synthetic bowl.
- [x] **4. Plane designs.** Set-slope plane and best-fit plane, with cut/fill balance at a set
      ratio. Cut/fill map + stats panel.
- [x] **4b. Timeline.** The event log under `history/` (started in step 2: every edit goes through it),
      the timeline strip with lanes for each section, hover ghost, restore for one section or the
      whole job, reset to natural (whole section or a brushed area), bookmarks, and ⌘Z.
- [x] **5. LP designer.** Variable slope with min/max main and cross slope, smoothing, max cut/fill,
      ratio, import/export. **Check:** load `wpn - design 1.lpx`, solve it with HiGHS, and confirm it
      gives the same volumes as EziGrade on that section. Then run our grid version on the same
      polygon and compare.
- [x] **6. Exit points + drain-to-exit.** Flow-tree constraints, iterate, 4a (natural exits) and
      4b (divert), and show "every cell drains" or flag the cells that don't. Ponding check on the design.
- [x] **6b. "Why not" report.** Elastic re-solve when there is no answer. Rank the fixes (cut, grade,
      import/export, exit), with apply-and-resolve buttons.
- [x] **6c. Drains.** Draw the path, add a profile view with best-fit invert, set cross sections
      (V / trapezoid / box, batters, banks), merge into the surface, use a drain as an exit, and
      report volumes plus a chainage table.
- [x] **7. Section workflow.** Lock a section, hinge the next one to it, no-go / borrow / fixed
      features, and whole-paddock totals.
- [x] **7a. Pond fix (Drew, 2026-12-09).** Click a pond, click where it should drain to. Two ways:
      (1) **Suggest:** you pick the mode (plane / variable / drain) and limits (e.g. max cut 0.1 m). The
      app checks the cheap way first (can the water run along the existing flow line, maybe with a
      small drain cut?), and only if not, grows a polygon out from the pond along the flow path to the
      exit until the design fits. (2) **Fit to my limits:** you set the limits and it works out how
      much surrounding area is needed, or says it can't be done (6b "why not"). Output = a suggested
      section outline + settings, shown as a preview you accept (one event) or discard. Must be quick:
      grow on the 20 m preview grid, a full solve only on accept.
- [x] **7n. Name + git (Drew, 2026-12-09).** Pick a real name for the app ("Landform" is a working
      name). Put the project in git as a **public** repo (Drew is happy with public): `.gitignore` the
      `.venv/`, `projects/` (farm survey data stays private), `history/` and caches; add a README and a
      licence. Check no farm data or paths to the OneDrive survey folder get committed.
- [x] **7b. Job report.** A table for each section and drain, whole-job totals with import/export,
      a map page, and PDF + CSV output.
- [x] **8. Export.** `.ezigrade` writer (round-trip test: our file → EziGrade re-opens it identically),
      KML, CSV, GeoJSON, LandXML. **Drew test:** load an export onto the controller in the tractor.
- [x] **9. Polish + app.** Profile tool, satellite background, undo, saved defaults, build `.app`
      for the Dock.
- [x] **9b. Surface view (Drew, 2026-12-09).** ⛰ Surface button: the whole survey filled by height
      from the triangles, with hill-shade, in place of the dots.
- [x] **9c. Natural / Design / Difference maps (Drew, 2026-12-09).** Three map views; ponds follow the
      chosen ground and redraw after every change. Surface drawn as the survey's own triangles, not a grid.
- [x] **9d. Pond fix on the design (Drew, 2026-12-09).** On Design/Difference, pond fix works on the
      ponds left on the finished ground.

## Answered (Drew, 2026-12-09)

1. The controller reads `.ezigrade` directly, so that export alone is enough.
2. `.path` comes from surveying with the scraper bucket. It is the main input.
3. Settings change all the time, so every one is adjustable per section (with presets).
4. Variable slope means both: water goes where it wants to (4a), or it is diverted to a new exit (4b).
   If a diversion can't be done, the app says why and suggests fixes (6b).

## Handover notes

**Step 1 (2026-12-09).** Built `landform/readers.py` (.path, .ezigrade incl. `#Field`, .cdsdat points), `landform/project.py`
(folder layout, `projects/WPN/` made from the .path), `app.py` + `ui/app.html` (canvas map coloured by height, hover, zoom), `tests/test_readers.py` (4 pass).
Gotcha: .cdsdat record = pt# @20, E @24, N @32, Z f32 @40, design f32 @118 (not the layout guessed in the table). `wpn - design 1.cdsdat` doesn't exist, only `_archive`/`temp`.
Gotcha: .path has a 1-point run at the start (two 0-flags in a row), so "6 runs" includes it. Map is plain canvas for now; MapLibre/deck.gl comes later.
Run: `.venv/bin/python app.py` (or `app.py selftest` for counts). Next: 1b mockup.

**Step 1b (2026-12-09).** Mockup Artifact: https://claude.ai/artifact/EyPZW7YhU18rH5biyurFBg (source `docs/mockup/landform.html` + `wpn.json`, made by `prep_mockup.py`; run from Landform/).
Real WPN natural on an 8 m grid (585 ha) + EziGrade's test-design cut/fill on its 3 `#Field`s (33.7 ha, 7,378 cut / 4,959 fill, max cut 0.30). Flow + ponding precomputed (priority-flood + D8, 2.7 s in plain Python).
Mock "solver" only shifts each section up/down to hit the ratio and caps max cut; slope sliders are dead. Timeline events are sample, but restore/undo really replay settings.
Gotcha: mapwide 3D is canvas-2D painter's quads (fine for a mockup; real app uses deck.gl). Drew signed off the look 2026-12-09, no changes.

**Step 2 (2026-12-09).** `landform/history.py` (append-only `history/events.jsonl`, fsync, ignores a torn last line), `sections.py` (state = log replay; `sections.geojson` is only a snapshot), `surface.py` (Delaunay TIN, best-fit downhill bearing, 5 m grid turned to it). App: Sections panel, draw / drag corner / add / alt-click remove, rename, delete, import `#Field`s, grid view. `tests/test_sections.py` (4 new, 8 pass).
WPN: TIN 0.08 s; 3 EziGrade fields = 34.2 ha, grid < 0.04 s each. Field 3 runs past the survey edge (202 cells): those take the nearest point's height and show amber (`Grid.edge`).
Gotcha: `project.create(root=…)` default is bound at import, so pass `root=project.PROJECTS` (done in app.py). Draw/drag checked only by a headless render, not by hand in the pywebview window.
Not done: section lanes/timeline UI and restore (4b); real WPN project has no events yet (nothing imported). Next: step 3, water on natural.

**Step 3 (2026-12-09).** `landform/water.py` (numba priority-flood fill, D8 on filled with flat cells following the flood back to the spill, accumulation, ponds via `ndimage.label` with area/volume/max depth/level/spill), `surface.survey_grid` (north-up over the hull, cells > 30 m from a point dropped), `Api.water()`, UI Water block (Flow / Ponding toggles, whole survey or this section, pond table, click row to centre, hover shows depth + spill). `tests/test_water.py`: bowl volume within 2 %, notch sets spill, plane has no ponds, mask edge is the outlet (12 pass).
WPN natural, whole 583 ha at 5 m: 0.08 s solve, 0.46 s call, 156 ponds, 52,858 m³ over 47 ha. Sections 2–5 ms. numba added to requirements; first call after launch ~0.1 s extra (JIT cache).
Gotcha: a perfectly symmetric hollow spills over every equal low side at once; that's right, not a bug. Water is computed on demand, not saved or logged (it's derived from natural).
Checked by headless Chrome render with the real API output stubbed in, not by hand in the window. Lines are static (animation later). Next: step 4, plane designs.

**Step 4 (2026-12-09).** `landform/design.py` (plane = h − main·u − cross·v; best fit = least squares on the grid; h by brentq so cut = ratio × fill; `heights(rec)` rebuilds any height). `design.set` event holds the whole design (ref E/N, h, bearing, grades, stats); `section.edit` marks it `stale` on replay; `results/<id>.npz` snapshot. `Api.design(sid, settings, commit)`. UI: Design block (Best fit / Set slopes, main/cross/ratio sliders, bearing Auto or typed), cut/fill map, hover cut/fill, design stats strip. Drag = preview, let go / Enter = one event.
WPN fields best fit (ratio 1.40 exact): F1 10.8 ha 11,738/8,384 m³; F2 7.5 ha 20,569/14,692 (3 m rise, max cut 1.75: needs step 5's max cut); F3 15.9 ha 9,670/6,907. Solve 5–45 ms; 49 ha square 3 ms. `tests/test_design.py` (7 new, 19 pass).
Sign rule: positive main falls along the bearing, positive cross falls to the right facing downhill. Ratio = cut ÷ fill (bank m³, per the .lpx). Edge cells past the survey count in volumes.
Checked on a temp copy of WPN + headless Chrome render with real API output, not by hand in the window. The real `projects/WPN` still has no events. Files: design.py, sections.py, app.py, ui/app.html, tests/test_design.py. Next: 4b timeline.

**Step 4b (2026-12-09).** `sections.replay_all` keeps the state + greyed set after every event; new kinds `restore.section`, `restore.job`, `undo`/`redo` (job restores to the undo stack's target), `design.reset` (`{}` = whole section natural, else the record with `resets`), `bookmark`. `design.rebuild/with_reset/area_mask` (drawn polygon or brushed line + radius). App: timeline strip (lane per section + "Whole job"), hover ghost, click to pin with restore / bookmark buttons, ⌘Z/⇧⌘Z, Reset to natural (Section / Draw / Brush) in the Design block.
WPN copy: restore 3 ms, ghost 6 ms, timeline 1 ms; 313 events replay in 43 ms. `tests/test_timeline.py` (5 new, 24 pass). Checked by headless Chrome render with real API output, not by hand in the window.
Gotcha: a reset area is stored in the design record, so a fresh solve drops it, and resets don't rebalance (ratio drifts; the stats show it). `api.design(sid)` with no settings now rebuilds the saved record instead of re-solving.
Not done: "Compare" two pinned states side by side (left for later). Files: sections.py, design.py, app.py, ui/app.html, tests/test_timeline.py. Next: step 5, LP designer.

**Step 5 (2026-12-09).** `landform/lpx.py` reads EziGrade's `.lpx` and solves it with HiGHS in 24 ms. Its design is our answer lowered 3 mm and rounded to the mm (6,972/4,980 m³, or 7,134/4,936 after the 3 mm drop, vs EziGrade's 7,143/4,932). `landform/lpgrid.py` is the variable-slope designer: heights on a 20 m knot lattice, cells blend 4 knots, cut/fill per 5 m cell, with main/cross min/max, smoothing (% per 100 m), max cut/fill, min/max height, ratio and import/export. UI: "Variable" button + limits block, 20 m preview while dragging, full grid on let go.
Same 7 ha `.lpx` polygon and limits on our grid: 6,066 m³ cut (20 m knots), 5,490 (10 m), 5,359 (5 m) vs EziGrade's 6,972 on ~11 m triangles. WPN fields at a 0.3 m max cut: 8,462 / 6,365 / 5,641 m³ vs best fit 11,741 / 20,642 / 9,667. 50 ha at 5 m: 2.5–7 s (target 10), 5 or 10 m knots included. The 20 m preview takes 0.04–0.4 s. Tests: `tests/test_lp.py` (9 new, 33 pass).
Speed trick: stage 1 solves every 2nd cell. Stage 2 lets knots move only ±5 cm, ×4 each time a priced knot presses the band, then a full solve after 3 rounds (or at once if 95 % of cells are near grade). Cells further than that from grade have a fixed cut/fill side, so they need no variables. It's exact (two-stage = one solve, tested). Plain scipy linprog took 17–26 s. `highspy` added to requirements.
Gotchas: defaults copy EziGrade (only a 0.02 % min main fall, the rest off), so grades can run steep until Drew sets limits. A variable design's heights live in `history/grids/<hash>.npy` (content-named, never overwritten), and the event names the file. Tight limits give a plain "No design fits" (6b adds the why). The grid origin follows the outline's corner mean, so an imported outline missing its closing corner gives a slightly different grid.
Files: lpx.py, lpgrid.py (new), design.py, sections.py, app.py, ui/app.html, requirements.txt, tests/test_lp.py. Checked by a headless Chrome render against the live API on a temp copy of WPN, not by hand in the window. Next: step 6, exit points + drain-to-exit.

**Step 6 (2026-12-09).** `landform/drain.py` + "Drain" method: exits found on natural (4a: where ≥ 5 % of the water leaves) or placed by click (4b, each can hold a height or "m below natural"). Knot flow tree (4 ways, only along knot edges that stay in the field), knot ≥ downstream + min fall, 3 re-route rounds on the quick grid, then one full solve; `check` floods from the exits only and flags cells that can't get there (red), plus a ponding check on every design. `Water(outlets=…)` added.
WPN fields 4a: 616–1,400 m³ to drain each (natural had 3–14 ponds); 126 placed exits round all 3 outlines all drain; 50 ha 4.2 s natural / 7.4 s divert to the high corner; 20 m preview 0.2–0.3 s. `tests/test_drain.py` (8 new, 41 pass). Checked by headless Chrome render against the live API on a temp copy of WPN.
Gotchas: an exit is a gap 1–2 knots wide (the knot square's corners past the edge are the roots; else knots on the edge; else one ring out). Knots past the edge get fixed "fall inward" rows. Drain mode starts the stage-2 band at 0.2 m (0.05 wasted a round: 11.3 s). Main/cross min are off in Drain; max still holds both ways. `repair_rows` (cell-level tree in squares with no inside corner) is a safety net that no test case needed.
Not done: exit catchment colours, animated flow on the design; infeasible diverts just say "No design fits" (6b). Files: drain.py (new), water.py, lpgrid.py, design.py, sections.py, app.py, ui/app.html, tests/test_drain.py. Next: 6b "why not" report.

**Step 6b (2026-12-09).** `landform/whynot.py`: on "No design fits", the LP the solver tried (`NoAnswer.ctx`, knot rows tagged by limit) is re-solved with one limit at a time allowed to stretch (grades, smoothing, min fall, exit heights, max cut/fill, min/max height, import). Each that works alone is a fix, ranked by stretch ÷ a "small change"; if none, all stretch together (on every 2nd cell, then checked by a real solve and widened). Placed exits also try a move along the edge. `Api.whynot`; UI: red "Why not" panel, one button per fix (click = apply + save), max-cut strip shaded amber, moved exit ringed; a failed commit asks at once, a failed preview shows a "Why not?" button.
WPN F1 (main 0.3–0.35, cut 0.2): 3 fixes in 2.8 s (cut 0.79 m / min fall −0.06 % / bring in ~83,000 m³), all apply. 50 ha: 7 s (LP), 7.8 s (divert, together); 20 m preview 0.3–0.9 s. `tests/test_whynot.py` (5 new, 46 pass). Checked by headless Chrome against the live API on a temp WPN copy (fix click → saved, every cell drains).
Gotchas: the stretch LP on every cell is slow for "together" (29 s at 50 ha), hence the sample + check. A min-fall fix never goes below 0.01 %. Fixed in step 6: a re-routed tree with no answer now keeps the best tree so far (`drain.route`), else fixes failed on round 2.
Files: whynot.py (new), lpgrid.py (row tags, ctx), drain.py, app.py, ui/app.html, tests/test_whynot.py. Next: 6c drains.

**Step 6c (2026-12-09).** `landform/channel.py` (named so it doesn't clash with step 6's drain.py): best-fit invert = HiGHS LP on 2 m stations (least cut by cross-section area; min/max grade, min depth, smoothing, inlet/outlet heights, profile points dragged by hand held as pins), V / flat-bottom / box shapes with left/right batters, banks each side, batter-to-field or set width, shapes blend between chainages, true cross sections every station (0.25 m across) for volumes, `burn` cuts it into any grid, chainage CSV to `<project>/drains/`. Drains share the event log (`drain.add/set/delete`), so they get a timeline lane, restore and ⌘Z for free. UI: Drains block, draw/drag/alt-click points, profile + cross-section card, "or into [drain]" in the Drain design.
WPN copy: 310 m drain over S1 37 ms a change; S1 falling into it: 534 m³ vs 1,731 to its own natural exit, every cell drains, no ponds. 2 km drain < 1 s. `tests/test_channel.py` (9 new, 55 pass). Checked by headless Chrome against the live API on a temp WPN copy (draw, banks, shape change, profile drag, drain as exit).
Gotchas: exits along a drain are `sink` exits (their own knot square; `drain.py` `_roots`/`outlets_ks`/`check` now honour it). "Cut into design" reads the saved section design, so re-solving a section leaves the drain's invert put but changes its depths. Spoil "Section" only changes the report line; burning drains into the section grid and adding their m³ to section totals is left for 7b. Map/stat strip don't show the drain merged into the cut/fill colours.
Files: channel.py (new), sections.py, drain.py, app.py, ui/app.html, tests/test_channel.py. Next: step 7, section workflow.

**Step 7 (2026-12-09).** `landform/workflow.py`: lock (`section.lock` event; a locked section refuses edit/solve/reset/delete), hinge = cells within ¾ cell of a locked neighbour held within `hinge_tol` (2 cm) of its design, features for the whole job (`feature.add/set/delete`, `features.geojson`): no-go (no cut), cut-only (no fill), borrow (dig to `depth`, 1 m, no fill, m³ reported), fixed point/line/area (natural or typed height ± `fixed_tol`). Hinge + fixed are tagged rows (why-not can loosen them, and offers half-size knots); the rest are per-cell max cut/fill. Paddock totals block (cut/fill, ratio, bring in / take away, borrow). UI: Lock button, gold dotted outline, "join out of date" flag, Features block with draw buttons, "Hold ± m" boxes.
WPN copy: S2 hinged to locked S1; S3 to both: 0.9 s at 10 m knots with all 4 feature types. `tests/test_workflow.py` (6 new, 61 pass). Checked by headless Chrome against the live API on a temp WPN copy.
Gotchas: a no-go 5 m from a hinge edge can't fit inside one 20 m knot square, so why-not suggests 10 m knots. Planes ignore hinges/features (a note says so). Saved designs aren't marked stale when a feature changes; re-solve by hand. Section overlaps are counted twice in totals.
Files: workflow.py (new), lpgrid.py (per-cell limits, work rows), whynot.py, sections.py, app.py, ui/app.html, tests/test_workflow.py. Plan: added 7a (pond fix) and 7n (name + public git) from Drew. Next: 7a.

**Step 7a (2026-12-09).** `landform/pondfix.py`: click a pond (found on natural, 5 m), click the exit. Least-dig path (Dijkstra, ground above the pond floor costs 20×). Suggest tries a drain cut first (best-fit invert from the pond floor, ≤ "Drain" m deep, must come out at the ground unless the exit is on a drawn drain); else (and always for Fit) grows a section out from pond + path, 20 m rings to "Grow ≤", solved on the 20 m grid, Variable / Drain-to-exit / Plane (best fit along pond→exit). Accept = one event (`drain.add`, or `section.add` carrying its design via `Sections.add_designed`), solved at 5 m, growing up to 3 more rings; can't fit = why-not fixes as buttons that re-run.
WPN ponds 9–12: drain cuts 0.25–0.30 m deep; ponds 5–8 sections 5–20 ha; preview 0.02–0.6 s, accept 0.1–1.9 s (failing accept + why-not ~7 s). `tests/test_pondfix.py` (8 new, 69 pass). Checked by headless Chrome against the live API on a temp WPN copy (preview drawn, accept saved S1).
Gotchas: the 20 m preview hides high spots, so 5 m can need more cut (pond 4: 0.14 vs 0.10 m), and accept then shows fixes instead. The 3 biggest WPN ponds (0.5 m deep, up to 7 ha) don't fit max cut 0.1 within 200 m: that's honest, not a bug. A drain cut only drains from the deepest cell; a pond with two hollows may keep the other one.
Files: pondfix.py (new), sections.py (add_designed, _write_result), app.py (pond_fix/accept/discard), ui/app.html (Fix a pond block under Water), tests/test_pondfix.py. Next: 7n (name + public git).

**Step 7n (2026-12-09).** Named **GRDX**. Package `landform/` → `grdx/`, window + page title GRDX; the folder is still `Landform/` (keeps `.venv` working). Public repo https://github.com/drew-pfitzner/grdx, MIT licence, README.
Survey path no longer in code: `project.SURVEY_DIR` reads `GRDX_SURVEY` or a one-line `survey_dir.txt` (git-ignored, set on this Mac). `.gitignore` keeps out `.venv`, `projects/`, `history/`, survey files, `docs/mockup/wpn.json`, caches.
Gotcha: commits use the GitHub noreply email (repo-local git config), not his Gmail. Older notes above still say `landform/…` for files now in `grdx/`. 69 tests pass.
Files: grdx/ (renamed), grdx/project.py, app.py, ui/app.html, docs/mockup/prep_mockup.py, CLAUDE.md, .gitignore, README.md, LICENSE. Next: 7b (job report).

**Step 7b (2026-12-09).** `grdx/report.py`: one line per section + drain (ha, cut, fill, net, ratio, m³/ha, max cut/fill, slope range, borrow/import/export, settings in words), whole-job totals with bring in / take away (drain spoil on banks keeps to itself; spoil "Section" counts in the balance), CSV (UTF-8 BOM for Excel) and a hand-written PDF (no new library): table page(s) + map page (design with drains burned in, cut/fill + hill-shade, labels, flow on the finished design, legend, scale, N). Saved to `<project>/reports/` and opened. UI: Job report block, live, hover a line for its settings.
WPN copy: table 2 ms; PDF 0.04 s for 3 fields + drain, 0.47 s for a 702 ha section. `tests/test_report.py` (2 new, 71 pass). Checked the PDF by rendering it (pdftoppm) and the panel by headless Chrome.
Gotcha (fixed): step 7a's `let PF` clashed with the drain profile's `let PF` in the 2nd script, which killed that whole script (drains, lock/features, report) in the real app. Drain one renamed `PRF`. The older Paddock totals block still leaves drains out; the Job report counts them.
Files: grdx/report.py (new), app.py (report, report_save, _report_map), ui/app.html, tests/test_report.py. Next: step 8, export.

**Step 8 (2026-12-09).** `grdx/export.py`: `.ezigrade` writer (rewriting EziGrade's own `test design export.ezigrade` gives the **same bytes**, tested), plus CSV, LandXML 1.2 (natural + design TINs), KML (cut/fill squares by class, outlines, drains) and GeoJSON (outlines + drains with report lines, lon/lat via own MGA55 Krüger maths, no pyproj). `Api.export(kinds)` → `<project>/exports/`; UI: ".ezigrade" and "All files" under Job report.
What goes in: every survey point (natural + design), each section's 5 m grid points, outline points every 2.5 m, drain points every 0.5 m across × 2 m along; Delaunay, triangles over 150 m dropped (like EziGrade). WPN copy, 3 fields + a drain: 38,890 points, 0.7 s, 3 MB. Exported TIN vs our design inside sections: p99 2–6 mm, max 27 mm; near drain banks p99 33 mm.
Gotchas: sections with an out-of-date design go out as natural (listed in the hint). Fields are named field0, field1… like EziGrade (controller unknown with spaces). A TIN can't hold the vertical step at an outline, so the edge batters over the gap to the next survey point outside. KML has no contours yet. A 585 ha section at 5 m ≈ 230k points / ~20 MB: untested on the controller.
Not done: the **Drew test** (open the file in EziGrade, then load it on the tractor controller). Files: grdx/export.py (new), app.py (`_job_surface`, `export`, `self.pts`), ui/app.html, tests/test_export.py (6 new, 77 pass). Next: step 9.

**Step 9 (2026-12-09).** 📈 Profile (top bar): click a line, Enter → natural vs design (sections + drains cut in) with cut/fill shading, hover reads a point and rings it on the map, refreshes after any design change/undo (`grdx/profile.py`, `Api.profile`, 0.03 s for 5.6 km). 🛰 Satellite: Esri World Imagery tiles under the dots (dots at 55 %), one canvas affine per tile from a Mercator→MGA fit (`sat_frame`, 0.6 m worst misfit on WPN; lines up with fences in the screenshot), parent tile stretched while loading. Presets: Design block row (pick = one event, ⌘Z undoes; Save…, ★ = start new sections from it) in `projects/prefs.json` (`grdx/prefs.py`, exits/bearing left out). Undo was already done in 4b.
`build_app.sh` → ~/Applications/GRDX.app + Dock; code in the bundle, data from the repo folder via git-ignored `packaging/home.txt`. `GRDX selftest` in the bundle checks numba, HiGHS, satellite, profile. Gotchas: numba `cache=True` needs grdx/*.py in the bundle (added as data) and `NUMBA_CACHE_DIR` = ~/Library/Caches/GRDX; first launch asks for OneDrive access (survey folder). Rebuild after any code change.
Files: grdx/profile.py, grdx/prefs.py (new), app.py, grdx/project.py (frozen paths), ui/app.html (3rd script), build_app.sh, packaging/make_icon.py + icon.icns, tests/test_polish.py (3 new, 80 pass). All plan steps done; open: Drew test of .ezigrade on the controller.

**Step 9b (2026-12-09).** ⛰ Surface (top bar, remembered in prefs): whole survey as a 3 m north-up raster from the TIN (cells > 30 m from a point left blank), hill-shade lit from the NW, height stretched so the steepest 10 % reads (×34 on WPN). Drawn instead of the dots, 70 % over satellite. Ponds now one smooth picture: aqua (shallow) → blue → violet (60 cm+), bright rim; picked pond warm with an amber rim (`pondImage`). WPN: 1014×894 cells, 0.4 s, 3.5 MB sent once and cached.
Gotcha: shows natural only, not the design. Not seen in the live app yet (checked with a test render that uses the same colours). Rebuild GRDX.app to get it.
Pond fix (Drew's test): the grown section and the drain path now stay on surveyed ground (`on_survey`: inside the TIN and ≤ 30 m from a point; all 4 cell corners); an exit off the survey is refused. Files: grdx/surface.py (`relief`), grdx/prefs.py (`surface` flag), app.py (`Api.relief`, selftest), ui/app.html. 80 tests pass.

**Step 9c (2026-12-09).** Top bar Natural | Design | Difference. Design = finished ground (the export TIN: survey + section 5 m points + drains, `Api._finished` cached per event); Difference = cut red / fill blue / grey untouched. All three (and ⛰ Surface) are flat-shaded triangles (`surface.tin_view`, ≤ 80 m edges), painted to an off-screen canvas per view. Ponding/Flow run on the finished ground when on Design/Difference ("Water on design").
Any saved change (solve, drain, pond fix, undo) → `loadTimeline` hook sees a new event count → map + ponds rebuild. WPN: natural 0.01 s, design 0.13 s, water on design 0.24 s; S1's pond gone (156 → 154).
Gotchas: on Natural the ponds never change (it's the raw survey). Edge triangles slope past a section outline (same as the .ezigrade). Pond fix still picks ponds on natural. Old 3 m raster `surface.relief` removed.
Checked in headless Chrome against the real backend (WPN copy): all 3 views, zoom, undo auto-refresh.
Files: app.py (`_finished`, `relief(view)`, `_pack_tin`, `water(on)`), grdx/surface.py (`tin_view`), ui/app.html, tests/test_mapview.py (3 new, 83 pass).

**Step 9d (2026-12-09).** Pond fix follows the map: on Design/Difference it finds the pond and path on the finished ground, fits the drain on the design (`on: design`), and a grown section keeps out of designed sections (any cell corner touching one is out). A pond inside a designed section: Suggest gives a drain, else it says re-design that section.
Fixed (old, also natural): a 2.5 m drain fell between 5 m water cells, so a drained pond still showed. `channel.carve` cuts each drain's floor into the water grid (Ponding and pond fix). WPN copy: the S1 pond (852 m³) gone after a 169 m drain; a pond outside S1 fixed by a section that stops at S1.
Gotcha: a grown section can still leave a small puddle just outside its edge (4 m³ on WPN): fix it again on Design.
Files: grdx/pondfix.py (`ground`, `avoid`, `drains`), grdx/channel.py (`carve`), app.py (`_pond_ground`, water carve), ui/app.html, tests/test_pondfix.py (3 new, 86 pass).
