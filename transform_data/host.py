"""Open this page from a host app (e.g. FinData) and hand one table back.

    from transform_data.host import open_for_host
    url = open_for_host(
        request,
        {"Salary master": master_df, "Attendance": attendance_df},
        recipe,                       # a saved recipe dict, or None to start with no steps
        host_name="FinData",
        context={"upload": 12},       # given back to RETURN_HOOK unchanged
        cancel_url="/findata/...",
    )
    return redirect(url)

The user cleans the tables, picks one table and clicks "Use this table in FinData". The page
then calls the host's hook (settings.TRANSFORM_DATA["RETURN_HOOK"]):

    def take_output(request, recipe: dict, table: pandas.DataFrame, context: dict) -> str:
        ...                           # save the recipe, use the table
        return "/findata/..."         # where the user goes next

`recipe["outputs"]` is always that one table. Raise HostRefused("plain message") to keep
the user on the page with that message.
"""

import logging
from urllib.parse import urlencode

import pandas as pd
from django.urls import reverse

from .recipes import read
from .state import HostLink, registry

logger = logging.getLogger(__name__)


class HostRefused(Exception):
    """Raised by a host's RETURN_HOOK: the message is shown and the user stays on the page."""


def open_for_host(
    request,
    tables: dict[str, pd.DataFrame],
    recipe: dict | None,
    *,
    host_name: str,
    context: dict,
    cancel_url: str,
) -> str:
    """Load the host's tables (and recipe) into a fresh store; returns the page's URL.

    Raises RecipeFailed for an unreadable recipe, ServerBusy when memory is full.
    """
    pipeline = read(recipe) if recipe else None
    registry.check_capacity()
    registry.clear(request)  # the user's earlier work on this page is replaced
    store, _ = registry.for_request(request, create=True)
    link = HostLink(
        name=host_name,
        context=dict(context),
        cancel_url=cancel_url,
        recipe_name=pipeline.name if pipeline else "",
        output=pipeline.outputs[0] if pipeline and len(pipeline.outputs) == 1 else "",
    )
    store.start_for_host(tables, pipeline.steps if pipeline else [], link)
    logger.info("Opened for %s with %s table(s)", host_name, len(tables))
    output = link.output if link.output and store.table(link.output) else ""
    url = reverse("transform_data:home")
    return f"{url}?{urlencode({'table': output})}" if output else url
