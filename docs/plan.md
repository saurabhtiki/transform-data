# Phase 4 — smarter steps: many calculations, date-aware rank / sort / filter, AND / OR (done)

Goal: fix five limits found in testing — one calculation per Group / Pivot, a false warning when ranking dates, one sort direction, and a filter that took one test and couldn't compare dates.

## Decisions (agreed)
- Filter: one switch **all tests (AND) / any one test (OR)**; mixed logic = two filter steps.
- Pivot with several calculations names columns `North · sum of Total`; with one, plain `North` (as before).
- Rank: numbers and dates only; a text column is refused with a message pointing to Sort rows.
- All five in one phase, sharing one new "rows" box.

## What was built
- **Rows box** (`partials/rows_field.html`, Alpine.js): + Add, ✕, ↑ ↓; each row = column + a second box that lists only what fits the column's kind. Posts `p_<param>__<key>` lists; `step_form._read_rows` zips them back. Kinds `COLUMN_AGGREGATIONS`, `COLUMN_ORDER`, `CONDITIONS` (`engine/params.ROW_KINDS`).
- `ops_common.column_kind` / `column_kinds` / `as_kind`: number / date / text (text that all reads as numbers or dates counts as those). `AGGREGATIONS_BY_KIND` = what each kind may calculate.
- Group and total / Pivot: `calculations` = [{column, calc}]. Number-like text is read as numbers, date-like text as dates, so "largest" and "earliest" are right.
- Rank: dates rank as dates, no warning; `ParamSpec.column_kinds` hides text columns in the form.
- Sort: `order` = [{column, direction}]; dates sort as dates.
- Filter: `conditions` = [{column, comparison, value, value2}] + `match`. Number tests (= ≠ > ≥ < ≤ between) and date tests (on, before, after, between dates — typed `31-12-2008`). The old "is less than" also works on a date column (also helps Conditional column).
- Old recipes still run: `read_calculations`, `read_sort_order`, `read_conditions` read the old params; `step_form.upgrade_rows` shows them as rows when editing.
- CSS rebuilt (`tools/build_css.ps1`) for the new classes. User guide examples updated.
- Tests: `tests/test_phase4_steps.py` (26).

## How to check
Group and total → add Price → smallest, Price → largest, Total → sum. Filter rows → Date "is before" `31-12-2008` OR City "is" Pune. Sort rows → City A→Z then Date newest first.

# Phase 3 — clearer source picker, check rows before loading, fix odd values, recipe needs (done)

Goal: fewer failed or wrong uploads, and recipes that say exactly what they need. Uses data-core's `preview_file`, `load_file(header_row=, skip_bottom=)` and `fixes` (`bad_values`, `convert_column`).

## Decisions (agreed)
- Source picker: 3 clickable cards on the first visit; pill buttons ("Add from:") in the small "Add more data" box.
- Every CSV / Excel upload shows **Check your rows** (first 10 + last 5 rows, header row guessed, "skip last N rows"). JSON skips it.
- Columns that are mostly numbers / dates / yes-no with a few odd values: **blank** (default), **0** (numbers only) or **keep as text**.
- Header / skip choices and fixes are not saved in recipes (the user loads data first, as before).

## What was built
- `partials/add_data.html`: cards / pills. `upload_form.html` posts with htmx to `upload/preview/` (the plain `upload/` stays as the no-JavaScript fallback).
- Store: `preview_upload` → `PendingFiles` (memory only, 10 min, counted in memory) → `load_pending_files` (all or nothing) → `StagedLoad` in DuckDB when a fix is needed → `finish_staged`. Staged tables are dropped on a new upload, expiry, Start over.
- Screens in `upload_dialog`: `partials/upload_preview.html`, `partials/upload_fix.html`.
- Recipe: `store.recipe_tables` (set on load, cleared with the steps); `downloads.recipe_needs` → the "This recipe needs these tables" panel with column badges; `recipe/template/?name=` gives a header-only CSV.
- Fixed on the way: a nested JSON upload (a list inside each record) crashed — `_add_datasets` now reads every table before dropping the DuckDB copies.
- The "Check your rows" grid is a hand-built row picker, not `django-datatable`: it shows 15 raw rows to click a header on, with no filters, sorting or pages (the rule's case).
- Review fixes: Load / Finish / database Load check their waiting id inside the store lock (a double click can't add tables twice); a database host is checked again just before Load (narrows, but can't fully close, a DNS switch: data-core's driver resolves the name itself); capacity checks on load / fix; Blank CSV escapes names starting with = + - @; Undo of the last recipe step drops the "needs" panel; `SOURCES=()` says adding data is off.
- Tests: `tests/test_upload_check.py`.

# Phase 2 — add data from a database or a web API (done)

Goal: besides files, users can add data from SQL and from a JSON web API. Uses data-core's `databases`, `api_fetch` and `load_rows`.

## Decisions (agreed)
- SQL = an uploaded SQLite file **and** live PostgreSQL / MySQL servers. A host can switch servers off (`DB_ALLOW_SERVERS`). Servers inside the network are refused by default (`DB_BLOCK_INTERNAL`) unless listed in `DB_ALLOWED_HOSTS`, the same as APIs.
- The user ticks tables (with row counts) and/or writes one SELECT query (loads as a table called `query`).
- Nothing is saved: password / API key typed each time. After *Connect* the connection waits in memory (never the session) for 10 minutes, and is forgotten after *Load*.
- Recipes still match tables by name; nothing is re-fetched. A missing table says where it came from, e.g. "orders (from a database)".

## What was built
- "Add data" box with tabs **File | Database | Web API** (`partials/add_data.html`, `db_form.html`, `db_tables.html`, `api_form.html`). `SOURCES` setting hides tabs.
- `state.py`: `connect_server`, `connect_sqlite`, `load_from_database` (all or nothing), `add_api`; shared `_add_datasets`. Labels start `sql:` / `api:` (icons 🗄️ / 🌐).
- Views `db_connect`, `db_load`, `api_fetch` (htmx: errors show under the form, success goes home).
- Settings in `conf.py`: `SOURCES`, `DB_*`, `API_*` (internal addresses blocked by default).
- Driver extras: `transform-data[postgres]`, `transform-data[mysql]`.
- Tests: `tests/test_sources.py` (28).

## How to check
Database tab → SQLite file → Open → tick tables → Load. Web API tab → `https://jsonplaceholder.typicode.com/users` → Fetch.

# Phase 1 — thin end-to-end slice (done)

Goal: upload → steps → preview → download Excel/JSON, with recipes. Reuse, don't rewrite.

## Decisions (agreed)
- Shared **data-core** package for loading + formulas (copied from My Insights, `Workspace` replaced by a slim `DataStore`). My Insights is not changed yet (Phase 4).
- Data is loaded through DuckDB, then each table is held as a **pandas** DataFrame; steps run the prototype's pandas operations.
- Recipes: JSON file download/upload + host hooks (`RECIPE_SAVE` / `RECIPE_LOAD`).

## What was built
- `../data-core`: `store.py` (DataStore, StoreRegistry, session glue), `loading.py`, `json_loading.py`, `uploads.py`, `formula.py`, `frames.py` (DuckDB ↔ pandas, formula on a DataFrame). 61 tests.
- `transform_data/engine`: the prototype's `transform` + `cleaner` modules. All 35 operations came along (planned: 10) because they share code and already had tests.
- Calculated column and if/else answers now use the data-core formula (`[Col]`, IF, text, dates) instead of the old number-only `expressions.py`.
- Prototype bugs fixed: rank choices; one number reader everywhere (₹1,200, (300), 300-); join/lookup unmatched counts; lookup key picked twice; append overwriting a "source table" column; pivot duplicate column names; recipe JSON silently turning values into text.
- Screens: `home.html` (tables, steps, preview via django-datatable), step picker with search, step form drawn from each operation's ParamSpecs (redraws on table change), live formula check, Download dialog, Recipe save/load.
- Tests: 889 ported engine tests (adjusted to the new formula syntax) + 28 new view / fix tests = 917.

## How to check
```
uv run pytest            # in data-core and in transform-data
uv run python manage.py runserver 8020   # then open /transform/
```
Upload two CSVs → Join → Add calculated column `[Sales] - [Cost]` → Group by → Download Excel & JSON → Save recipe → Start over → upload again → Load recipe.

## Known limits (next phases)
- Recipe tables are matched by **name** only (Phase 2 adds matching by file and renaming).
- Every step change re-runs the whole step list (fine for ≤ a few hundred thousand rows).
- ~~Only CSV / Excel / JSON sources~~ → database and API sources added in Phase 2.
