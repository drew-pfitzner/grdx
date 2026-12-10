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

- [x] **U1. Map toolbar for making things.** Move Draw section, Import ▾ (EziGrade sections, survey), Draw
  drain, Feature ▾ (the four types, each with a one-line help) and Measure into one toolbar on the map. Take them out of the side bar. Escape still
  stops any tool; the mode card says what the next click does.
- [x] **U2. Job view and picked view.** Nothing picked: one list of sections, drains and features (with
  method, state and a tick when saved), plus job totals. Click a row or the map to pick it; ← Job or
  Escape goes back. Rebuild the picked panel on every pick, and clear exits, drain pick, why-not and
  preview state (`EXITS`, `exDrain`, `WHY`, `DZ`) so nothing leaks between sections.
- [x] **U3. Section panel by method.** Show only the method's settings (table above). Presets become
  "Start from ▾" under the method. Fold Limits and Edges & grid (show "2 on" when any limit is set).
  Lock, Reset to natural and Delete go in `⋯`. The corner-drag hint shows in the mode card when the
  mouse is on the outline, not as a line in the panel.
- [x] **U4. One status line.** Merge `dState`, `whyBox`, `dWork` and Re-solve into one line with at most
  one button. Also: a slider lets go of keyboard focus when you let go of it, so arrow keys pan the map
  and don't nudge Main % and save a design each press (seen in the S12 history).
- [x] **U5. Water and ponds on the map.** Water settings (lines ≥ ha, ponds ≥ cm, survey/section) go in
  the toolbar's Water ▾ pop-up, with Flow and Ponds on/off. Fix a pond starts by clicking a pond on the map: a pop-up beside it
  with Suggest / Fit to my limits, the method and its few limits, then click where the water goes.
  The Job view shows "3 ponds left" as a link to them.
- [x] **U6. Finish in the Job view.** Ready list: each section designed and not out of date, ponds
  left, drains solved. Then Report (PDF, CSV) and Export (.ezigrade, all files), with what will be
  left out said beside the button. Drain panel gets the same tidy: Profile, Cross section and Report
  as folds, `⋯` for CSV and Delete.
- [x] **U7. Help that stays out of the way.** Drop the ⓘ Explain lines. Each label shows its help on
  hover. An empty Job view says the three first moves: import or draw a section, pick it, pick a
  method. Drew tries a whole job from scratch on WPN and lists anything that still makes him hunt.

## Open

- **Drew test:** load an `.ezigrade` from GRDX onto the tractor controller (from plan 1, step 8).
- **Drew check:** is the "Show grid" button (section heights before a design) still wanted?
- **Drew check:** map pan and zoom feel smooth now (see the note below)?
- **Drew test (U7):** try a whole job from scratch on WPN and list anything that still makes you hunt.

## Handover notes

**Smooth pan and zoom (2026-12-10).** Each pan step used to redraw every surface triangle (44k, ~23 ms) or survey dot (22k, ~27 ms) once per mouse event. Now `layer()` paints a heavy layer (surface, design patch, dots) into a canvas 20 % bigger than the screen each side; while moving (`moved()`, from drag and wheel) it is only shifted and scaled, and painted sharp 150 ms after it stops or when it runs off its edge. `draw()` is coalesced to one per frame (`drawNow` is the sync one).
WPN copy, headless Chrome: a moving frame 1.3–1.8 ms (was 24–28); moving and settled pictures line up. Tests 91 pass (`lpx` old); selftest OK.
Gotcha: while moving, layers look a touch soft and line widths scale; they sharpen on stop. `tinPaint(R, g, …)` now paints into a given canvas; use `tinBlit(R, alpha)` to draw.
Files: ui/app.html (`layer`, `moved`, `tinBlit`, draw coalescing, dots), docs/.

**U1 map toolbar (2026-12-10).** `#top` is now + Section · + Drain · + Feature ▾ · Measure | Import ▾ | Water ▾ · 3D, then the view group (Natural/Design/Difference, Profile, Surface, Satellite), which wraps to a 2nd row on narrow windows. Pop-ups `#ftPop` (4 types + help), `#impPop` (`ezSel`, `src`), `#watPop` (`bFlow`, `bPond`); `popClose()`, Esc or a click outside closes them. Side bar lost Draw section, the EziGrade select, Draw drain and the feature buttons (lists stay).
Mode card is `#toolc` via `toolCard(text|null)` with Stop (Esc); `#mode` is now only the `flash()` toast. Both, and `#meas`, stack in `#tops`; it and `#hover`/`#v3bar` sit at `var(--below)`, set in `size()` from the toolbar's height.
Tested on a WPN copy, headless Chrome: draw section, No-go, drain, EziGrade import all make their events; Esc/Stop/outside click; no JS errors. Tests 91 pass (`lpx` old); selftest OK.
Gotcha: water line/pond settings are still in the side bar; U5 moves them into `#watPop`. Files: ui/app.html, docs/PLAN.md.

**U2 job / picked view (2026-12-10).** `#panel` gets class `pk` + `pk-sec|pk-drn|pk-ft` from `renderPanel()` (end of script 2); `.jobv` blocks (list, totals, water, fix a pond, report) hide when picked, and `#pkBar` shows ← Job, name, kind. One `#jobList` holds `#secs`, `#drList`, `#ftList`; section rows show method, state, ✓ when saved (no ✕ any more: Delete stays in the panel). Features are pickable now (`ftSel`, `pickFeature`, `hitFeature`; map click inside an area or near a line, on top of sections) with their own `#ftDetail` (help, depth/height, Delete).
Every pick runs `clearPick()`: `EXITS`, `EXFOR`, `placeExit`, `WHY`, `DZ`, `queued`, `exDrain`, brush, and the state boxes. `toJob()` is ← Job, Esc and an empty map click.
Tested on a WPN copy, headless Chrome: S12 exits + drain + why-not planted, then S7 picked shows only S7's own exit; pick/Esc/← Job/map clicks for section, drain, feature; picks made no events (348 → 351 = the 3 things I made); no JS errors. Tests 91 pass (`lpx` old); selftest OK.
Gotcha: hidden rows still answer `.click()`, and their `innerText` starts with ✓. Files: ui/app.html, docs/PLAN.md.

**U3 section panel by method (2026-12-10).** `#design` gets `m-none|bestfit|plane|lp|drain` (wrapper at the end of script 3; follows `WHY`'s method when no design fits) and CSS hides the rest: `.pl` rows (Main, Cross) only for Slopes; `#bearBox` for Slopes, and moved into `#bearSlot` under Limits for Variable (it still sets the grid's bearing); Drain hides the main/cross min boxes. `#mWhat` says what the method does; the preset select reads "Start from…".
Folds: `#limF` (all limits, old More limits merged in, `#limOn` = "(n on)" vs `BASE_DEF`) inside `#lpBox`, and `#edgeF` (blend, balance, Grid m + Show grid). `⋯` (`#bMenu` → `#dMenu`) holds Lock, Reset to natural, Delete; it closes on every pick. Corner/mid-dot hint now in the mode card via `hintCard()` (class `hintc`, no Stop), only when no tool is on.
Tested on a WPN copy, headless Chrome: drain/best fit/slopes/variable/no design/locked each show only their rows; picks made 0 events, 3 edits made 3; the ★ preset's max cut shows as "(1 on)"; hint on/off/← Job; no JS errors. Tests 91 pass (`lpx` old); selftest OK.
Gotcha: `getClientRects()` says a closed `<details>`'s contents are visible; test with `checkVisibility()`. Files: ui/app.html, docs/PLAN.md.

**U4 one status line (2026-12-10).** `#dStatus` = `#dState` + one button `#bStat`, both set only by `renderStatus()` (last `renderDesign` wrapper, script 3; `renderWhy` calls it) via `sayStatus(text, cls, [label, fn])`: Locked · No design fits → Why not? · Working out why… · No design yet · Out of date (outline moved, or a joined section changed) → Re-solve · Click to place an exit · Preview · let go to save · ✓ Saved · 0.3 s. `#whyBox` now holds only the fix buttons. Under it `#dSum` (cut, fill m³ with blend, max cut) and `#bCF` is a "Show cut/fill on the map" checkbox; `#bResolve` is gone (map stats card keeps its own Re-solve).
Slider fix: any `type=range` blurs on `pointerup`; arrow keys (not in a box, not 3D) now pan the map, Shift for bigger steps.
Tested on a WPN copy, headless Chrome: saved/preview/let go/stale → Re-solve (1 event)/hinge/no fit → Why not? → fixes/locked/pick clears it; focus on rMain + release → body, 3 arrows moved the map, 0 events. Tests 91 pass (`lpx` old); selftest OK.
Files: ui/app.html, docs/PLAN.md.

**U5 water and ponds on the map (2026-12-10).** `#watPop` (Water ▾) now holds everything water: Flow/Ponds, Lines ≥ ha, Ponds ≥ cm, survey/section, `#wSum` and the pond list (a row goes to that pond). Side bar `#water` and `#pfSec` are gone; the Job view has `#pondsLeft` ("n ponds left" = ponds on the finished ground with their deepest point in a section, `pondsLeftNow()` via `waterGet('survey','design')`; the link cycles them, switching the map to Design).
Clicking a shown pond (before the section under it) opens `#pondPop` beside it (`openPond`/`closePond`/`goPond`, kept beside the pond in `drawPondFix`), already waiting for the exit click; Drain ≤ hides for Fit. Esc stops the exit pick, and closes it if no exit yet; Discard/✕/empty map click close it.
Tested on a WPN copy, headless Chrome: settings change the water; pond → pop → exit → preview → pan follows → Discard (0 events) → Esc; S6 click still picks; ponds-left link → pond 97 in S12 on Design; Accept → 1 event, S13 picked, pop closed. Tests 91 pass (`lpx` old); selftest OK.
Gotcha: the fix finds its pond on its own coarser window, so a big flat pond can come back smaller than the pop-up says (pond 1: 6.76 ha shown, 1.45 ha fixed). Files: ui/app.html, docs/PLAN.md.

**U6 finish in the Job view (2026-12-10).** `#report` is now "Finish": `#readyN` "Ready: n of m" (✓ only if no ponds left too; `readyHead()`, also called by `pondsLeftNow`), `#readySec` / `#readyDr` (names not ready are links that pick them) and `#pondsLeft` moved inside `#ready`. `renderReady()` runs from `loadReport()` off SECS/DRS, no new Api. Report PDF/CSV row, table folded in `#repF`; Export row with `#expLeft` (left out = out-of-date sections + drains that can't solve; no design = natural; stale drain = last saved floor), `#expHint` only after an export.
Drain panel: name + `⋯` (`#drMenuB` → `#drMenu`: CSV, Delete; closes on every pick), Cut into, Spoil, `#drState`, then folds Report (open), Profile, Cross section.
Tested on a WPN copy (+ a drain, S6 moved, an undesigned section), headless Chrome: ready/left-out text right, links pick, folds/⋯, export skips S6, 0 events, no JS errors. Tests 91 pass (`lpx` old); selftest OK.
Files: ui/app.html, docs/PLAN.md.

**U7 help on hover (2026-12-10).** The 18 `.help` lines and ⓘ Explain (`bHelp`, `setExplain`, `body.explain`) are gone; each line's words are now its label's `title` (exIn and Balance kept their longer titles; Blend got both). Labels/hints with a title show the `help` cursor. Empty Job view `#nosecs` lists the three first moves; Finish hides with no sections or drains.
Tested on a WPN copy and an empty one, headless Chrome: start list shows, Finish hidden; S12/S3 panels fine, 0 events, no JS errors; U6 test still passes. Tests 91 pass (`lpx` old); selftest OK.
Left for Drew: the whole-job try (in Open). Plan 4 side bar steps are done. Files: ui/app.html, docs/PLAN.md.
