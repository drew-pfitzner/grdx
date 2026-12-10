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

### A cleaner side bar (Drew OK'd the clickable mock-up, 2026-12-10)

**The problem.** The side bar shows everything at once, top to bottom: sections, water, the section's
name/lock/grid, four design methods, presets, slopes, blend, limits, more limits, exits, reset to
natural, drains and their profile, features, fix a pond, report, export. You scroll past settings for
methods you aren't using, and tools for making things (draw, import, fix a pond) sit among the settings
for editing them. Values left over from one section can leak into the next (the S12 Drain bug).

**The idea.** One rule: *the map makes things, the side bar edits what you picked.*
- **Making** lives on a map toolbar: + Section · + Drain · + Feature ▾ · Measure | Import ▾ | Water ▾ · 3D.
- **The side bar has two states.** Nothing picked → the *job* (what's here, what's left, export).
  Something picked → *that thing only* (a section, a drain or a feature), with ← Job at the top.
  The panel is rebuilt each time you pick, so nothing carries over between sections.
- **A section shows only its method's settings.** Advanced settings sit folded under one heading.
- **One status line, one button.** Saved / Preview, let go to save / Out of date → Re-solve /
  No design fits → Why not?

```
 Nothing picked (Job)              A section picked
 ┌──────────────────────────┐     ┌──────────────────────────┐
 │ WPN · 6 sections · 2 drn │     │ ← Job    S12  14.4 ha ⋯  │
 │ ● S3   Drain     ✓       │     │ [Best fit|Slopes|Var|Drn]│
 │ ● S12  Plane  out of date│     │ Start from: Preset ▾     │
 │ ● S7   Drain     ✓       │     │ Min fall %   ──●── 0.02  │
 │ ─ Drain 1   0.4 m deep   │     │ Exits  Natural · Place   │
 │ ▢ Borrow 1               │     │        or into Drain 1 ▾ │
 │ Water: 3 ponds left      │     │ Cut : fill   ──●── 1.4   │
 │   (click one to fix it)  │     │ ▸ Limits (2 on)          │
 │ Cut 41k / Fill 30k m³    │     │ ▸ Edges & grid           │
 │ Ready: 5 of 6 ✓          │     │ ✓ Saved · 1.7 s          │
 │ [Report PDF] [.ezigrade] │     │ [Cut/fill map]           │
 └──────────────────────────┘     └──────────────────────────┘
```
`⋯` holds Lock, Rename, Reset to natural (all / draw / brush), Delete. Under the status line: cut, fill,
max cut, and "Show cut/fill on the map". The method buttons read Best fit · Slopes · Variable · Drain,
with one line under them saying what the method does. A picked feature gets its own small panel too
(type, what it does, Delete).

**What each method shows** (everything else folds away or hides):
| Method | Shown | Under "Limits" |
|---|---|---|
| Best fit | Cut : fill | – |
| Set slopes | Main, Cross, Bearing, Cut : fill | – |
| Variable | Cut : fill | Main/Cross range, Smooth, Max cut/fill, Height, Import, Knots, Hold |
| Drain | Min fall, Exits / into drain, Water from outside, Cut : fill | as Variable (no Main/Cross min) |

"Edges & grid" (all methods): Blend distance and max %, Balance with the blend, Grid m.

**Rules for every step.** Nothing changes what a design *does*, only where its controls live. Each
setting still saves through the event log as now. Test on a WPN copy in headless Chrome: same designs,
same events as before. Keep `ui/app.html` ids where they still fit, so the step stays small.
**End every step with the prompt for the next one.** After the summary for Drew, give a ready-to-paste
prompt in a code block for him to use after `/clear`, e.g. "Do step U2 of docs/PLAN.md (side bar
cleanup). Read the last handover note first." Name the step and anything it must know that isn't
in the handover note. After U7, the prompt is for whatever Drew adds next, or says the plan is done.

- [ ] **U1. Map toolbar for making things.** Move Draw section, Import ▾ (EziGrade sections, survey), Draw
  drain, Feature ▾ (the four types, each with a one-line help) and Measure into one toolbar on the map. Take them out of the side bar. Escape still
  stops any tool; the mode card says what the next click does.
- [ ] **U2. Job view and picked view.** Nothing picked: one list of sections, drains and features (with
  method, state and a tick when saved), plus job totals. Click a row or the map to pick it; ← Job or
  Escape goes back. Rebuild the picked panel on every pick, and clear exits, drain pick, why-not and
  preview state (`EXITS`, `exDrain`, `WHY`, `DZ`) so nothing leaks between sections.
- [ ] **U3. Section panel by method.** Show only the method's settings (table above). Presets become
  "Start from ▾" under the method. Fold Limits and Edges & grid (show "2 on" when any limit is set).
  Lock, Reset to natural and Delete go in `⋯`. The corner-drag hint shows in the mode card when the
  mouse is on the outline, not as a line in the panel.
- [ ] **U4. One status line.** Merge `dState`, `whyBox`, `dWork` and Re-solve into one line with at most
  one button. Also: a slider lets go of keyboard focus when you let go of it, so arrow keys pan the map
  and don't nudge Main % and save a design each press (seen in the S12 history).
- [ ] **U5. Water and ponds on the map.** Water settings (lines ≥ ha, ponds ≥ cm, survey/section) go in
  the toolbar's Water ▾ pop-up, with Flow and Ponds on/off. Fix a pond starts by clicking a pond on the map: a pop-up beside it
  with Suggest / Fit to my limits, the method and its few limits, then click where the water goes.
  The Job view shows "3 ponds left" as a link to them.
- [ ] **U6. Finish in the Job view.** Ready list: each section designed and not out of date, ponds
  left, drains solved. Then Report (PDF, CSV) and Export (.ezigrade, all files), with what will be
  left out said beside the button. Drain panel gets the same tidy: Profile, Cross section and Report
  as folds, `⋯` for CSV and Delete.
- [ ] **U7. Help that stays out of the way.** Drop the ⓘ Explain lines. Each label shows its help on
  hover. An empty Job view says the three first moves: import or draw a section, pick it, pick a
  method. Drew tries a whole job from scratch on WPN and lists anything that still makes him hunt.

## Open

- **Drew test:** load an `.ezigrade` from GRDX onto the tractor controller (from plan 1, step 8).
- **Drew check:** is the "Show grid" button (section heights before a design) still wanted?
- **Drew check:** map pan and zoom feel smooth now (see the note below)?

## Handover notes

**Smooth pan and zoom (2026-12-10).** Each pan step used to redraw every surface triangle (44k, ~23 ms) or survey dot (22k, ~27 ms) once per mouse event. Now `layer()` paints a heavy layer (surface, design patch, dots) into a canvas 20 % bigger than the screen each side; while moving (`moved()`, from drag and wheel) it is only shifted and scaled, and painted sharp 150 ms after it stops or when it runs off its edge. `draw()` is coalesced to one per frame (`drawNow` is the sync one).
WPN copy, headless Chrome: a moving frame 1.3–1.8 ms (was 24–28); moving and settled pictures line up. Tests 91 pass (`lpx` old); selftest OK.
Gotcha: while moving, layers look a touch soft and line widths scale; they sharpen on stop. `tinPaint(R, g, …)` now paints into a given canvas; use `tinBlit(R, alpha)` to draw.
Files: ui/app.html (`layer`, `moved`, `tinBlit`, draw coalescing, dots), docs/.
