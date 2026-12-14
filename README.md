# GRDX

A land-forming design app for farm paddocks. Load a survey, draw sections, and design a finished
surface that drains: plane, variable slope or drain-to-exit, with cut/fill balanced to a ratio.
Built as a home-made replacement for EziGrade.

- Reads `.path` (scraper-bucket survey), `.ezigrade` and `.cdsdat` files.
- Shows where water flows and ponds on the natural surface, and helps fix each pond.
- Variable-slope designs solved as a linear program (HiGHS), with min/max grades, smoothing,
  max cut/fill and exits. If no design fits, it says which limit to stretch.
- Drains with real cross sections, locked sections, no-go / cut-only / borrow / fixed areas.
- Every edit is an event in an append-only log, so any earlier state can be restored.
- Plain files: a project is a folder of CSV, GeoJSON and JSON you can open without the app.

Coordinates are metres in a projected grid (MGA zone 55 so far).

## Download and install

Get the latest zip from the [Releases](../../releases) page:

- **Mac** (Apple Silicon: M1 or newer): `GRDX-mac.zip`. Unzip it and drag `GRDX.app` into Applications.
  The app isn't signed yet, so the first time **right-click GRDX → Open → Open**. (If macOS says it is
  "damaged", run `xattr -dr com.apple.quarantine /Applications/GRDX.app` in Terminal, then open it again.)
- **Windows** (10 or 11, 64-bit): `GRDX-windows.zip`. Right-click → Extract All, open the `GRDX` folder and
  run `GRDX.exe`. Windows SmartScreen will warn about an unknown app: **More info → Run anyway**. Keep the
  whole folder together; you can pin `GRDX.exe` to the taskbar. It uses Microsoft Edge WebView2, which
  Windows 10/11 already has.

Your projects are kept in `Documents/GRDX/projects` (one plain folder per project).

## First steps

1. **Project ▾ → New project from a survey file**, and pick a `.path`, `.ezigrade` or `.cdsdat` survey.
2. Draw a section (or import the fields from an `.ezigrade`), pick a method (Plane, Best fit, Variable or Drain), check the preview and press Accept.
3. Check the water and the field check, then **Finish → Export** writes the `.ezigrade` for the controller.

Every change is saved as you go and can be undone (⌘Z / Ctrl+Z) or restored from the timeline.

## Run from source

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

A pywebview window (macOS or Windows). Tests: `.venv/bin/python -m pytest -q`. Tests that need a real survey
skip unless you point `GRDX_SURVEY` (or a one-line `survey_dir.txt`) at a folder of survey files.

Release build: `python packaging/build_release.py` (also run by `.github/workflows/release.yml` on a `v*` tag).

## Status

Work in progress; see `docs/PLAN.md`. Not affiliated with, or endorsed by, EziGrade or its makers. EziGrade is
named only to say which files GRDX reads and writes.

## Licence

MIT. No warranty: check every design before you move dirt.
