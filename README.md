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

## Run

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

macOS window via pywebview. Tests: `.venv/bin/python -m pytest -q`. Tests that need a real survey
skip unless you point `GRDX_SURVEY` (or a one-line `survey_dir.txt`) at a folder of survey files.

## Status

Work in progress. Export to `.ezigrade` and job reports are still to come; see `docs/PLAN.md`.

## Licence

MIT. No warranty: check every design before you move dirt.
