# Phase 5 — Transform with AI (done: A, B and C)

Goal: a second way to add steps. The user types plain English ("total salary = basic + DA + HRA"); an AI proposes steps from the existing 35 step types; the user reviews and accepts. The AI never runs code.

## Decisions (agreed)
- AI output = existing step types only (same shape as a recipe step). Nothing changes until **Accept**; each proposed step can be edited / removed. AI only adds steps at the end.
- Sent to the AI: column names, types, a few sample rows ("Send sample rows", on by default), existing steps.
- Provider, key, model: in memory per session only. Never in the database, logs or pages (shown as `••••`).
- Providers: Claude, Gemini, OpenAI-compatible (cloud, local Ollama / LM Studio, company URLs). No address blocking (a host can drop providers with `AI_PROVIDERS`).
- Chat keeps the last ~10 messages; cleared with the session. Bad answer: check each step against the real columns, AI retries once, then a plain message.
- Not in v1: column notes, editing / deleting old steps.

## Phase A — setup (done)
- **✨ Transform with AI** button next to "+ Add a step"; wide dialog (`partials/ai_dialog.html`).
- Provider → Base URL (OpenAI-compatible only) → API key (password box) → **Test connection** lists the models (`partials/ai_test_result.html`) → pick one → **Save**. Afterwards: provider, model, key `••••••••`, **Change** / **Forget key**. A blank key on Change keeps the saved key when provider and address are the same.
- `transform_data/ai/providers.py` (Django-free, stdlib `urllib`): `AiSettings`, `list_models`, `AiFailed` with plain messages ("Claude says the key is not valid…", "did not answer within 60 seconds", "Could not reach …"). Key sent in a header, never logged or put in a message, hidden from `repr`. One function `send_request` does the I/O (tests replace it).
- Store: `ai_settings` + a tested `AiCandidate` (10 minutes); `test_ai`, `choose_ai_model`, `forget_ai`; cleared in `close()` (Start over, session expiry).
- Views / URLs: `ai/`, `ai/test/`, `ai/model/`, `ai/forget/`. Settings: `AI_PROVIDERS`, `AI_TIMEOUT`.
- CSS rebuilt. Tests: `tests/test_ai_setup.py` (34, fake HTTP). Review fixes: redirects are never followed (the key would go along), a malformed Base URL gives a message not a crash, a provider switched off can't be saved.

## Phase B — one request → proposed steps → Accept (done)
- **Request box** (`partials/ai_work.html`, under the settings bar): plain English; `@` lists columns and inserts `[Column]`; 📌 Pin columns (grouped by table); "Send the first 5 rows of each table" toggle (on); a line saying what the AI sees. **✨ Suggest steps** → "Thinking…" with **Cancel** (stops waiting).
- **What is sent** (`ai/prompt.py`, `ai/catalogue.py`): rules + every step type written out from `OPERATION_REGISTRY` (no hand-written list) + formula functions; then tables (columns, number / date / text, sample rows), existing steps, pinned columns, the request. Reply must be JSON: `{"steps": […], "explain"}` or `{"question", "choices"}`.
- **Reading the answer** (`ai/proposal.py`): tolerates ```json fences and extra words. Each step is filled in like the step form does (defaults, types, a column given as text becomes a list …). Then checked **in order on a copy** of the tables (`validate_step` + dry run + every named column must exist), so step 2 may use a column step 1 makes. Nothing real changes.
- **Review**: each step with its line, the AI's explanation, "Uses: Basic, DA, HRA", a dropdown for each single column (wrong column → pick the right one), red message if it can't run, **Edit** (the usual step form, inside the AI dialog), **Remove**. **Accept N steps** adds them through `store.add_step` — all or none (a refused step names itself: "Suggested step 2: …"). **← Change request** brings the text back.
- An AI question is shown with its choices; clicking a choice adds "Answer: …" to the request (full chat comes in C).
- `providers.chat` for Claude (`/messages`), Gemini (`:generateContent`, JSON mode), OpenAI-compatible (`/chat/completions`). Cut-off and empty answers, a missing model (404) and the provider's own error words (e.g. "credit balance is too low", key scrubbed) give plain messages.
- Store: `ai_proposal` + `ask_ai`, `ai_tables`, `remove_ai_step`, `change_ai_setting`, `replace_ai_step`, `accept_ai`, `discard_ai`; cleared in `close()`. Views / URLs: `ai/ask/`, `ai/discard/`, `ai/step/remove/`, `ai/step/setting/`, `ai/step/form/`, `ai/step/save/`, `ai/accept/`. The step form takes a `ui` block (form id, target, URLs) so it works in both dialogs. Setting: `AI_SAMPLE_ROWS` (5).
- Tests: `tests/test_ai_proposals.py` (52, fake AI). Review fixes: the dry run is reused until the steps or tables change (not redone on every formula keystroke); Accept runs all steps once; every AI page obeys the off switch; a model list from an older connection test (another tab) is refused; removing every step keeps the request text.

## Phase C — chat, questions, retry (done)
- **Chat**: the store keeps the last 10 messages (`AI_CHAT_MESSAGES`), shown as chat bubbles above the work area. Only your request words and the AI's JSON answer are kept; tables, samples and steps are sent fresh each time. **New chat** clears it; Start over / session end clears it too.
- **Questions**: the AI's choices are buttons; a click sends the answer straight away ("Which salary? [Basic] [Gross]" → click Gross → new suggestion). A question never throws away suggested steps waiting for review.
- **One automatic retry**: if the answer is not readable JSON, or a step can't run ("Table sales has no column Revenue"), the app tells the AI what was wrong once and uses its second answer. Still wrong → the steps are shown in red (or a plain message), and the chat is kept.
- **Follow-ups**: under the suggested steps a box "Change something?" (e.g. "use only DA and HRA"). The current suggestion (with your edits) is sent along, and the AI's new list replaces it. Accepted steps are always sent as "existing steps".
- Built in: `store.ai_chat` (`ChatTurn`), `ask_ai` (history + retry), `new_ai_chat`, `ai_ask_options` (pins / samples go along with a follow-up); `prompt.fix_message`, "Current suggestion" in the user message; view `ai_new_chat` (`ai/chat/new/`); template `partials/ai_request_form.html` (shared by the first request and the follow-up). Setting `AI_CHAT_MESSAGES` (10).
- Review fixes: the dry run's tables count towards the memory limit; a suggestion made while another tab changed the tables lets the old tables go; the "Added steps X–Y" numbers come from the run itself; Accept with no steps left says so; the column dropdown refuses a column that isn't there; two missing log lines.
- Tests: `tests/test_ai_chat.py` (20) + 5 in `test_ai_proposals.py`.

## How to check
- A: Load a table → ✨ Transform with AI → Claude + a wrong key → Test connection shows "Claude says the key is not valid". Right key → models list → Save → key shows `••••••••`. Start over → the settings are gone.
- B: Load sales.csv → type "margin = @Sales minus @Cost" → Suggest steps → one step "Margin = [Sales] - [Cost]" → Accept → new column in the preview, step in the list. Ask for a column that isn't there → the step is red and Accept is off.
- C: Ask "margin = sales - cost" → under the steps type "call it Profit" → Send → the step now makes Profit. Ask "total salary" with two salary columns → the AI asks → click a choice → steps come. New chat → the bubbles are gone, the settings stay.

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
