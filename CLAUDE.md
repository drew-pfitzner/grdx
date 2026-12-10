# GRDX — session rules

Drew's own EziGrade replacement (app name GRDX; the folder is still `Landform/`, the package is `grdx/`). **The plan is `docs/PLAN.md`** (plan 5, from the Dec 2026 audit; plans 1–4 are done, in `docs/archive/`). Build one step per session.

## Each session
1. Read `docs/PLAN.md`. Skim "Where things are". Read closely only the next unticked step and the
   **last** handover note.
2. Do **only that step**. Don't start the next one, and don't refactor earlier steps unless this
   step needs it.
3. Test it. Use real data where the step says so. Speed targets: preview < 1 s, full 5 m solve
   < 10 s on 50 ha.
4. Tick the step. Add a handover note of **5 lines or fewer**: what was built, what's left, any gotcha,
   and the files touched.
5. Stop. End with a 2–3 line summary for Drew and what he should check.

For a bug report instead of a step: skip PLAN.md and the handover note. Fix it, test on WPN, commit.

**Reload the app after every code change** (step or bug fix, any `.py` or `ui/` file). The app carries
its own copy of the code, so Drew sees nothing new until it's rebuilt:
`./build_app.sh && ~/Applications/GRDX.app/Contents/MacOS/GRDX selftest && open ~/Applications/GRDX.app`
(the build quits the running app first). Tell Drew it has reloaded.

## Keep context low
- Don't re-research the manuals or re-decode the file formats. The findings are in `docs/archive/PLAN-v1.md`
  ("What the files tell us").
- Read code files only when you need them. Use grep and read line ranges, not whole files.
- Don't print large data. Summarise it with counts, min/max and a few rows.
- The screen is all in `ui/app.html` (~3,000 lines); everything it calls is `class Api` in `app.py`. Grep these, never read them whole.
- Real data in Python: `.venv/bin/python` then `import app; a = app.Api(); a._open_project("WPN")`, then
  `a.design(sid, settings, commit=False)`, `a.water(...)` etc. Nothing is saved unless `commit=True`.
- `tests/test_lp.py::test_ezigrade_lpx_matches_ezigrade` already fails. Don't chase it.
- macOS + zsh: there is no `timeout`; quote globs (`grep --include='*.py'`). Don't `git stash`: it upsets staged renames.

## Facts
- Survey data (read-only, never write here): the folder named in `survey_dir.txt` (git-ignored).
  Never commit that path, `projects/`, `history/` or `docs/mockup/wpn.json` — the repo is public.
- `.path` (scraper-bucket survey) is the main input. `.ezigrade` is the only export the controller needs.
- MGA zone 55, metres. Python venv at `.venv/` (create it in step 1). pywebview app, packaged like
  `../Magic_Formula/build_app.sh`. Copy from Magic_Formula, never import from it.
- Every edit goes through the event log (`history/`). Nothing overwrites design state directly.
- No Claude API at runtime. Plain files you can open without the app.
- Plain, short words in the UI and notes. "Travel", not "tram", for machines moving.
