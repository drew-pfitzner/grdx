# GRDX — plan 5 (from the audit, 2026-12-10)

Plans 1–4 are done: `docs/archive/PLAN-v1.md` … `PLAN-v4.md` (v1 holds **what the files tell us**; v4 is
the side bar clean-up). Their decisions still hold. Don't re-read them unless the step needs it.

Same way of working: one step per session. Do the next unticked step, test it on WPN, tick it, write a
handover note (5 lines or fewer), stop. End with a 2–3 line summary for Drew and a ready-to-paste prompt
for the next step in a code block.

## The audit in short (WPN, 21 sections, 1 drain, 650 events)

**Is it right in the field? Mostly yes.** Checked against the real job:
- The `.ezigrade` surface matches the solved design. Away from drains and overlaps the TIN is within
  3–12 mm of the design grid, and 99 % of the ground is within 3 mm. Near D5 the TIN is lower: that is
  the drain cut in, as it should be.
- The exported design drains. Every section resampled from the export at 1 m: no ponds over 2 cm.
- Balances hit their target within 10 m³. 94 tests pass (the old `lpx` one left out).
- The LP holds up: slope limits hold between knots (bilinear), and the two-stage solve gives the true
  best answer when the knot band isn't pressed.

**What could cost money:**
1. **Overlapping sections.** 5 pairs overlap: S22/S23 899 m², S12/S15 465 m², S8/S17 157, S12/S17 130,
   S15/S16 21. That ground counts twice in volumes, the later section silently wins in the export, and
   where the two designs disagree there's a step at the seam (up to ~5 cm in S22).
2. **Mixed cut : fill ratios.** S12, S13, S14, S15 are at 1.4; every other section is at 1.3. Probably
   not meant. Ratio is a soil property, so it should be one job number.
3. **Falls finer than the machine.** Min fall 0.02 % is 4 mm over 20 m. A 2 cm build error (normal RTK
   plus blade) undoes 100 m of fall. The design drains on paper, but flat parts may hold water on the day.
4. **Volumes from 5 m points.** The report counts each 5 m cell as flat. On the 1 m TIN, volumes read
   1–5 % lower (S17 fill 86 vs 82 m³). Fine for planning; worth saying, or counting off the TIN.
5. **Small sections and the balance.** The 10 m³ tolerance is too loose for tiny sections: S31 (0.3 ha)
   balanced at 1.79 against a 1.3 target.
6. **Grid edge.** Past the last cell centre the design is held flat (nearest cell), so a strip up to
   half a cell wide along the outline has no fall. Small (2–4 mm), but it is where drain sections let
   water out.
7. **Unknown: does the controller grade the blend band?** The band lies outside the `#Field` outlines.
   If the controller only uses design heights inside fields, the blend is ignored on the day.

**Code.** Each action replays the event log ~9 times and deep-copies the whole job per event: 1.8 s of a
4.4 s S3 preview and 1.3 s of `sections()`, and it grows with history. In `ui/app.html`, `draw` is
wrapped 5 times, `renderDesign` 5, `load` and `renderList` twice each. The u/v turn to the bearing is
written out in 6 places, and there are 6 separate per-event caches in `app.py`.

**Speed** (now): sections() 0.9 s · S3 (22.6 ha Drain) preview 4.4 s, 9 HiGHS runs · S12 2.3 s ·
water on design 0.9 s · relief 1.2 s · job surface 2.3 s. The preview target (< 1 s) is missed on big
Variable/Drain sections. Without the blend balance S3 is 3.0 s; at 10 m with no balance 0.7 s.

**UX / UI.** The side bar is in good shape after plan 4. What's left is mostly showing numbers as
pictures in the same colours as the map (cut/fill, limits, achieved range), a pre-flight before
export, one-click re-solve of everything out of date, and contours (Drew, 2026-12-10).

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

Order: things that could cost money in the field first, then speed (makes every later step quicker to
test), then the screen. **Rule for every step:** a design that was right stays the same unless the step
is about changing it. Say in the handover note which saved designs changed and by how much.

### A. Right in the field
- [x] **F1. Overlaps.** `sections()` finds overlapping pairs (area m²). Job list and the section panel
  show "Overlaps S23 by 899 m²". `⋯` gets "Trim to neighbours" (cut this outline back by the neighbours'
  outlines, one `section.edit` event). Drawing or importing a section that overlaps says so in the mode
  card. Volumes in the report count overlap ground once (the section that wins in the export). Test:
  WPN copy, trim S23, export has no seam step, S22+S23 volumes stop double counting.
- [x] **F2. One cut : fill ratio for the job.** A job ratio (in the Job view, under the totals; saved in
  `project.json` through an event). Sections use it unless their own is set; a section that differs shows
  "1.4 (job 1.3)" with a reset. Opening WPN says "4 sections use 1.4, the job uses 1.3" once. Don't
  re-solve anything on its own: mark the differing sections out of date only when Drew presses "Use job
  ratio".
- [x] **F3. Field tolerance check.** A job setting "Build within ± cm" (default 2). For each designed
  section, the check finds ground where the design's fall to its exit over 20 m is less than the
  tolerance (risky flats), and runs water on design + a fixed pattern of ± tolerance bumps (seeded, so
  it repeats) to report the ponds that could form. Show as a hatched layer and "Risky: 0.6 ha" in the
  status. Not a limit on the solve, just a warning. Speed: < 1 s on S3.
- [x] **F4. Small fixes in the maths.** (a) Balance tolerance `max(10, 0.5 %)` → `max(2 m³, 0.5 %)`
  and test S31 lands near 1.3. (b) `grid_sampler` past the last cell centre: carry the grade on
  (linear from the two nearest inside cells) instead of holding it flat; plane methods use
  `design.heights` exactly. Re-export WPN: the change is only along outlines, ≤ 1 cm.
- [x] **F5. Pre-flight before export.** In Finish, before the Export buttons: overlaps, mixed ratios,
  risky flats, out-of-date sections, drains that can't solve, cells off the survey (`edge_cells`), and
  "Volumes from the finished surface: cut x, fill y (grid said x′, y′)" counted on a 1 m sample of the
  export TIN. Each line links to what it is about. Export still works with warnings.
- [ ] **Drew test (with F5).** Load an export on the tractor and drive into a blend band outside a
  section. Does the controller show design (not natural) there? If not, export the blend band as its own
  `#Field` (one ring round each section's band) and test again.

### B. Speed and tidy code (no change to any design)
- [x] **S1. Replay once per event.** `Log.events()` cached on the log file's size/mtime; `replay_all`
  cached on the event count, and applying a new event copies only the touched item, not the whole job.
  `all()`, `features()`, `drains()` share one replay. Targets on WPN: `sections()` < 0.15 s, S3
  preview ≤ 2.7 s. Timeline / restore / undo tests unchanged.
- [x] **S2. Quick drag preview for big Variable/Drain sections.** While a slider is held on a section
  with more than ~5,000 cells: solve at 10 m, balance from the saved blend shares (no extra rounds),
  shown as "Preview (10 m)". Let go → the full 5 m solve as now, and the status says when it is done.
  Also skip the 20 m width pass when the saved design's blend field can be reused (outline unchanged).
  Target: drag preview < 1 s on S3; full solve unchanged to the mm.
- [x] **S3. Tidy.** No behaviour change. Fold the wrapper chains in `ui/app.html` (`draw`,
  `renderDesign`, `load`, `renderList`, `renderDrains`, …) back into one function each. One `uv(e, n,
  origin, bearing)` in `surface.py`, used by design, grid_sampler, make_grid and the KML. One per-event
  cache helper in `app.py` for `_lay`, `_bnd`, `_fin`, `_arr`, `_samplers`, `_relief`. Test: headless
  Chrome run of the U1–U7 checks, same events; all tests pass; selftest.

### C. Screen
- [x] **C1. Contours (Drew, 2026-12-10).** A Contours button in the view group with a step picker
  (0.05 · 0.1 · 0.25 · 0.5 · 1 m, or type one) and a heavier line every 5th, labelled with the height.
  Follows Natural / Design / Difference (Difference = cut/fill lines, 0 drawn bold). Api sends one height
  grid per view (cached per event, from the same ground as the relief); the lines are worked out in the
  page (marching squares), so changing the step is instant. Painted through `layer()` like the surface.
  Also in the 3D view, and as a folder in the KML export. Test: WPN, 0.1 m on natural matches the
  relief shading; step change < 100 ms.
- [x] **C2. Numbers as pictures.** In the section panel, all in the map's cut/fill colours:
  (a) Cut : fill as one bar (cut | fill widths in m³) with a tick at the target ratio, in place of the
  bare numbers in `#dSum`. (b) Under Limits, a small depth histogram of cut and fill with the max cut /
  max fill lines on it, so you can see how much ground sits on a limit. (c) Main % and Cross % min/max
  as a bar with the achieved range (`lGot`) drawn inside it. (d) Smooth said in words beside the box:
  "grade may change 0.1 % per 100 m".
- [x] **C3. Re-solve what's out of date, and one set of state marks.** Job view: "Re-solve 3 out of
  date" runs them in order (locked neighbours first) with a progress line, one event each. One mark per
  state used everywhere (job list, ready list, map label): ✓ saved · ◐ preview · ↻ out of date ·
  ✕ no design fits · ○ no design, coloured the same way each time.

### D. Release on GitHub for Mac and Windows (Drew, 2026-12-14)
Goal: anyone can download GRDX from the repo's Releases page and try it on their own survey. Unsigned is
fine for now (Mac: right-click → Open the first time; Windows: SmartScreen → More info → Run anyway).
Mac build is Apple Silicon only. **Drew's own app must keep working:** `build_app.sh` still points at this
folder's `projects/` and `survey_dir.txt`.
- [x] **R1. No path baked in.** Installed copies keep projects in a per-user folder: `~/Documents/GRDX`
  on both Mac and Windows (create on first run). Order: `GRDX_HOME` env → `home.txt` if present (Drew's
  build) → `~/Documents/GRDX`. A missing or unset survey folder is fine (survey_dir only matters for
  Drew's dev setup). Startup must not assume WPN: with no projects, show an empty screen with
  "New project from survey file" (the Projects menu already does this, see `615c07f`); otherwise open
  the last project. Test: run with `GRDX_HOME` set to an empty scratch folder → clean start, make a
  project from a `.path`, reopen → it comes back. WPN dev flow unchanged.
- [x] **R2. Works on Windows.** Replace the Mac-only bits: `subprocess ["open", …]` (`app.py` show in
  Finder, open export) → `os.startfile` on Windows, `open` on Mac; numba cache dir → `%LOCALAPPDATA%\GRDX\numba`
  on Windows; "Show in Finder" says "Show in Explorer" on Windows. Icon: make `packaging/icon.png`
  (commit it) and build `.ico` from it with Pillow, so Windows builds don't need AppKit (`make_icon.py`
  stays Mac-only for the `.icns`). Grep for any other `darwin`/`AppKit`/`~/Library` and POSIX-only paths.
  Test what you can on Mac (`selftest`, pytest); the real Windows run is in R4.
- [x] **R3. Release build on GitHub.** `packaging/build_release.py` (one PyInstaller call that works on
  both OSes; same `--collect-*` flags as `build_app.sh`, no `home.txt`, no install to ~/Applications).
  `.github/workflows/release.yml`: on a tag `v*` (and manual run), jobs on `macos-14` and `windows-latest`,
  Python 3.12, `pip install -r requirements.txt pyinstaller pillow`, build, run `GRDX selftest` (make it
  work without any survey data), zip (`GRDX-mac.zip` via `ditto -c -k --keepParent`, `GRDX-windows.zip`),
  attach to a **draft** release. README: Download / install (incl. the unsigned warnings), first steps,
  "not affiliated with EziGrade". Check nothing private goes in (no `projects/`, `history/`,
  `survey_dir.txt`, `home.txt`, `docs/mockup/wpn.json`). Test: push a branch, run the workflow manually,
  both jobs green, download the Mac zip and open it on a clean folder.
- [ ] **R4. Drew test on Windows.** Drew (or a friend) downloads the Windows zip, makes a project from a
  `.path`, solves a section, exports `.ezigrade`, checks the screen draws right (Edge, not Safari).
  Fix what comes up. Then tag `v0.1.0` and publish the draft release.

## Open
- **Drew test:** load an `.ezigrade` from GRDX onto the tractor controller (from plan 1, step 8). Do it
  with the blend test in step F5.
- **Drew check:** is the "Show grid" button (section heights before a design) still wanted?
- **Drew test (U7):** try a whole job from scratch on WPN and list anything that still makes you hunt.
- **Drew decide (F4b):** carry the design's grade past the last cell centre to the outline? It is more true to the design, but moves outline heights up to 17 cm and blend volumes a lot (S3 blend cut 1,613 → 850 m³), so every section with a blend would need a re-solve. The flat strip it replaces makes no ponds.
- **Drew check:** were the 1.4 ratios on S12–S15 meant? (F2 asks once, but worth knowing first.)

## Handover notes

**Audit (2026-12-10).** No code changed. Checks were run on WPN with scripts in the scratchpad: export
TIN vs design grid at 1 m, ponds on the exported design, overlap areas, saved ratios, timings with
cProfile. Findings are at the top of this file; plan 4 is now `docs/archive/PLAN-v4.md`.
Files: docs/PLAN.md, docs/archive/PLAN-v4.md.

**S1 replay once per event (2026-12-10).** `Log.events()` re-reads the file only when its size/mtime changed (returns a list copy). `replay_all(events, start)` carries on from a cached replay, and states share unchanged items: `_apply` copies an item before changing it (copy on write), not the whole job per event. `Sections._replay()` keeps it on `log.replays`; `all/features/drains/state_at` return deep copies, so callers may still change what they get.
WPN: `sections()` 0.91 → 0.27 s cold, 0.012 s warm; S3 preview 4.35 → 2.43 s; state identical to a full replay (22 items). Tests 94 pass (`lpx` old).
Gotcha: states from `_replay()` are shared; never change them in place. Files: grdx/history.py, grdx/sections.py, docs/PLAN.md.

**S3 tidy (2026-12-10).** UI: `draw` is one function again (`drawNow` lists every layer, `draw()` = one per frame); `endDraw` stops every tool; `finishDraw` hands off to `FINISH[drawFor]` (drain, feature, profile, measure); `renderDesign` = `renderDesignBase` + `RENDER_DESIGN` parts (work, defaults, method, status); `setSecs` = `setSecsBase` + `AFTER_SECS` (drains, totals, report, panel, 3D); `selectDrain` folded. 22 one- or two-deep wrappers left (select, renderList, load…). Python: `surface.uv()` used by design, heights and `grid_sampler`; `app.py` has one per-event cache (`_ev`, `_hit`, `_keep`); `load()`/`_open_project` clear it (before, `_lay`, `_bnd`, `_v3`, `_rain` could outlive a project switch).
Tested: headless Chrome, same results old vs new (picks, method panels, tools + Esc, feature/drain/profile finishers, events); job surface, S12 design and water byte-identical to S1. Tests 94 pass.
Harness (scratchpad, not in repo): `bridge.py` serves ui/app.html on a WPN copy, `run.mjs` drives headless Chrome over CDP with Node's WebSocket.
Files: ui/app.html, app.py, grdx/surface.py, grdx/design.py, grdx/channel.py, docs/PLAN.md.

**F4 small maths fixes (2026-12-10). Half done.** (a) Done: the blend balance stops within max(2 m³, 0.5 %) (was 10 m³). On a WPN copy, re-solving S31 gives 1.317 (saved 1.794, target 1.3) and S19 1.306 (saved 1.263); no other saved design is off by more than the new tolerance. Nothing saved was re-solved.
(b) Not done: carrying the grade past the last cell centre. Edge grades on WPN reach ~4.7 % between cells (not the 2–4 mm the audit guessed), so outline heights moved up to 17 cm and every blend band changed (S3 blend cut 1,613 → 850 m³), which would leave every saved design off balance until re-solved. The flat half-cell strip makes no ponds on the export (audit check), so it stays. Drew to decide (see Open).
Files: app.py, docs/PLAN.md.

**F1 (2026-12-10).** `Api._overlaps()` (shapely, cached per event) gives each section its overlap pairs and the
designed ground a later section covers (`overlap_lost`); report + totals take it off as an "S22 under S23" line.
Job list, panel and add/import say "overlaps"; ⋯ → ✂ Trim to neighbours (one `section.edit`). WPN now has 5 pairs
(S25/S33 1,027 m² is new; S22/S23 909); double count was small (−41 cut, −8 fill m³). Trims not done on WPN: Drew's call.
Files: app.py, grdx/report.py, grdx/workflow.py, ui/app.html, tests/test_report.py, requirements.txt, build_app.sh.

**F2 (2026-12-10).** Job cut : fill is a `job.set` event (item "JOB", kind "job"; also written to project.json).
Unset, it is the ratio most sections use (WPN: 1.3). Finish shows "Job cut : fill" + the sections that differ;
"Use job ratio" = one `design.ratio` event each (ratio changed, design out of date, locked ones skipped). The ratio
row says "job 1.3 ↺" when a section differs; opening a mixed job flashes it once. Nothing re-solved on WPN.
Files: grdx/sections.py, app.py, ui/app.html, tests/test_sections.py.

**F3 (2026-12-10).** `grdx/fieldcheck.py`: risky = fall × 20 m < tolerance; ponds = water on design + seeded ± tol
bumps every 20 m (bilinear). `Api.field_check(sid)` on the saved design, cached per event: S3 0.11 s. Panel line
under the volumes ("Field check ± 2 cm: risky 7.91 ha · 16 ponds could form") with Show = hatched layer. "Build
within ± cm" in Finish is a `job.set` event (default 2). WPN at ± 2 cm: S3 7.9 ha risky, S12 2.2, S22 1.2, Pond fix 1 all.
Files: grdx/fieldcheck.py, grdx/sections.py, app.py, ui/app.html, tests/test_fieldcheck.py.

**F5 (2026-12-10).** "Before you export" in Finish: overlaps, cut : fill not the job's, cells past the survey edge
(from SECS), then `Api.preflight()` (cached per event, 4.7 s cold on WPN, only asked in the job view): field check
of every section + volumes on a 1 m sample of the export TIN vs the 5 m grid (WPN: 18,166 / 16,239 vs 18,220 / 16,502
m³). Names link to the section. Out-of-date / drain lines stay in `#expLeft` below. Drew test (tractor blend) still open.
Files: app.py, ui/app.html.

**S2 (2026-12-10), partly.** Drag previews (Variable/Drain) balance in one solve + a lift (`_quick`), saved solves
unchanged. S3 has no design on the 20 m (or 10 m) preview grid, so dragging there said "No design fits": now it
falls back to its own grid (`FINE_PREV`), 3.8 s. Target < 1 s on S3 missed: one 5 m HiGHS solve is 2.1 s. Others
0.1–0.25 s. Skipping the 20 m width pass was tried and dropped: it moves full designs up to 10 cm for 0.1 s.
Files: app.py, ui/app.html.

**C1 (2026-12-10).** "〰 Contours ▾" pop (Off · 0.05 · 0.1 · 0.25 · 0.5 · 1 m, or type one). `Api.contours()` = the
3D view's whole-survey grid (~5 m, nat + finished, cached per event, 0.6 s); `ctLevel` (marching squares) in the
page, painted with `layer()`: step change 4–21 ms. Every 5th line heavier + labelled; Difference = red cut / blue fill,
0 bold (|dz| < 5 mm counts as 0). Also in 3D (on the ground shown) and a KML folder (`grdx/contour.py`, the export step).
Files: grdx/contour.py, grdx/export.py, app.py, ui/app.html, tests/test_contour.py.

**C2 (2026-12-10).** Section panel: `cfBar` (cut | fill m³ in the map colours, white tick where the cut ends at the
target ratio, then the numbers incl. achieved ratio and max fill) replaces the bare `#dSum`; under Limits `rngBar` for
Main % / Cross % (allowed range edged blue, the design's `got` range yellow) and `histSvg` (depth histogram, dashed
max cut / fill lines, "26 cells on a limit"); Smooth said in words (`#smWords`). All in `renderPics`. No API change.
Files: ui/app.html.

**C3 (2026-12-11).** `MARKS` + `stateOf(s)` + `markHtml`: ✓ saved · ◐ preview · ↻ out of date · ✕ no design fits ·
○ no design, used in the job list, the ready list and beside the map label. Finish: "↻ Re-solve n out of date" solves
each with its saved settings (one event each; ones joined to a locked section first) with "2 of 4: S13…" and lists
what failed. Copy test: after "Use job ratio", 3 of 4 re-solved in 8.2 s; S12 at 1.3 has no design within its limits.
Files: ui/app.html.

**R1 (2026-12-14).** `project._home()`: `GRDX_HOME` → `home.txt` in the bundle (Drew's build) → repo folder when run
from source → `~/Documents/GRDX` for an installed copy; projects in `<home>/projects/` (made on start). `sources()` lists
real projects (no WPN baked in); WPN auto-make only if its `.path` exists. UI empty start was already there.
Tested: empty `GRDX_HOME` → "No projects yet", new from WPN `.path`, reopen → last project back (Python + headless Chrome). WPN app unchanged.
Files: grdx/project.py, app.py, tests/test_home.py, docs/PLAN.md.

**R2 (2026-12-14).** `app._open_path` (os.startfile on Windows, `open` on Mac) for Show in Finder and the report PDF;
numba cache in `%LOCALAPPDATA%\GRDX\numba` on Windows; dark title bar only on Mac; project names drop `*?"<>|` too.
UI: on Windows every "Finder" → "Explorer" and ⌘ → Ctrl+ (one MutationObserver at the top of the 1st script).
`packaging/icon.png` (1024², committed; `make_icon.py` writes it). Gotcha: Windows reads files as cp1252, so R3 builds with `-X utf8`.
Tested: headless Chrome with an Edge user agent (Explorer/Ctrl+ shown, no errors), Mac unchanged, 100 pass. Files: app.py, ui/app.html, packaging/*.

**R3 (2026-12-14).** `packaging/build_release.py` = build (as build_app.sh, no home.txt, `-X utf8`, .ico from icon.png) → selftest in an empty home → zip. `selftest [log]` uses WPN, else the first project, else a made-up paddock (LP solve + .ezigrade export); exit 1 on any fail. Windowed .exe logs to `%LOCALAPPDATA%\GRDX\grdx.log`.
`release.yml`: macos-latest (macos-14 runners are retired) + windows-latest, Py 3.12, both green (run 49204595202); draft `v0.1.0` has both zips, no tag made. Mac zip downloaded and run on a clean folder: OK.
Gotcha: a manual run needs the workflow on main; it was registered with a one-off branch trigger (since removed), so `gh workflow run release.yml --ref release-build` works now. Branch `release-build` pushed; main not pushed.
Files: packaging/build_release.py, .github/workflows/release.yml, app.py, build_app.sh, README.md, docs/PLAN.md.
