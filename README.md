# Transform Data

Reusable Django add-on: upload CSV / Excel / JSON, change it step by step (join, filter, formulas, group, pivot, clean up…), then download Excel or JSON. Data stays in memory only.

## Add it to a project
```
uv add "transform-data @ git+https://github.com/saurabhtiki/transform-data"
```
This also installs `data-core` from https://github.com/saurabhtiki/data-core.
To change both packages together locally, run `uv add --editable ../data-core` (don't commit that).

```python
INSTALLED_APPS += ["django.contrib.messages", "django_datatable", "transform_data"]
DATA_CORE = {"MAX_FILE_MB": 20, "SESSION_MEMORY_MB": 150}
TRANSFORM_DATA = {"BASE_TEMPLATE": "base.html"}  # your page frame (htmx 2, Alpine 3, DaisyUI 5)
# urls.py
path("transform/", include("transform_data.urls")),
```
Your Tailwind build must scan `transform_data/templates` and `transform_data/*.py`.

The server must run as **one process** (threads are fine): each user's data lives in that process's memory.

## Use it from another app (host)
A host app can run a saved recipe without the page, or open the page with its own tables
and get one cleaned table back (FinData does both):
```python
from transform_data.recipes import run_recipe, RecipeFailed
table = run_recipe(recipe, {"Salary master": df1, "Attendance": df2})  # matched by table name

from transform_data.host import open_for_host
return redirect(open_for_host(request, tables, recipe, host_name="FinData",
                              context={"upload": 12}, cancel_url="/back/"))
# settings: TRANSFORM_DATA["RETURN_HOOK"] = "myapp.recipes.take_output"
#   take_output(request, recipe, table, context) -> next URL  (raise host.HostRefused to refuse)
```

A recipe also remembers **where each input came from**: a file's header row, the rows skipped at
the bottom and the choice made for odd values (e.g. `N/A` → blank); a database's server and SQL;
a web API's address and headers. A host can read next month's data the same way and run every step:
```python
from transform_data.inputs import read_inputs, InputFailed
result = read_inputs(store, recipe, {"sales.xlsx": ("sales_dec.xlsx", data)})  # databases / APIs fetched again
if not result.problems:                       # e.g. new odd values in a column
    tables = run_recipe_tables(recipe, result.tables)   # {"sales_clean": df, "customers": df}
```
A moved header (a title line added above it) is found in the first 20 rows. `open_for_host(...,
sources=result.sources, notice="…")` opens the page with what was read when something needs a person.

Secrets: `TRANSFORM_DATA["RECIPE_KEEP_SECRETS"]` (default `False`) saves the database password and
key-like headers / address parts **empty** in a downloaded or saved recipe. A host gets them kept and decides itself.

## Run the demo
```
uv sync
uv run python manage.py migrate
uv run python manage.py runserver 8020
```
Open http://localhost:8020/transform/. Environments: `DJANGO_ENV=development | test | production` (reads `.env.<env>`).

## Tests
```
uv run pytest
```

## CSS
After changing classes: `.\tools\build_css.ps1` (uses `tools\tailwindcss.exe`, or My Insights' copy next door).
