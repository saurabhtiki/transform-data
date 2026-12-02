"""A host app's use: run a recipe without the page, and open the page to send one table back."""

import json

import pandas as pd
import pytest
from django.test import RequestFactory, override_settings

from tests.conftest import store_of
from transform_data.host import HostRefused, open_for_host
from transform_data.recipes import RecipeFailed, input_names, output_name, run_recipe

pytestmark = pytest.mark.django_db

# Join sales to customers, then keep the joined table as the one output.
RECIPE = {
    "kind": "transform-data recipe",
    "name": "Monthly",
    "version": 1,
    "tables": [
        {"name": "Sales", "file_name": "april.csv", "columns": ["Customer ID", "Sales"]},
        {"name": "Customers", "file_name": "cust.csv", "columns": ["Customer ID", "Name"]},
    ],
    "steps": [
        {
            "operation": "merge",
            "inputs": {"left": "Sales", "right": "Customers"},
            "params": {
                "left_on": ["Customer ID"],
                "join_type": "keep all rows from the left table",
            },
            "output": {"mode": "new", "name": "Sales with names"},
        }
    ],
    "outputs": ["Sales with names"],
}
SALES = pd.DataFrame({"Customer ID": ["C1", "C2"], "Sales": [10, 20]})
CUSTOMERS = pd.DataFrame({"Customer ID": ["C1", "C2"], "Name": ["Asha", "Ravi"]})
CALLS = []


def take_output(request, recipe, table, context):
    CALLS.append((recipe, table, context))
    if context.get("refuse"):
        raise HostRefused("FinData says no.")
    return "/done/"


HOOK = {"RETURN_HOOK": "tests.test_host.take_output"}


# ---------- run_recipe ----------


def test_run_matches_inputs_by_table_name_not_file_name():
    # labels in other capitals and spacing still match
    output = run_recipe(RECIPE, {"sales": SALES, " CUSTOMERS ": CUSTOMERS})
    assert list(output["Name"]) == ["Asha", "Ravi"]
    assert input_names(RECIPE) == ["Sales", "Customers"]
    assert output_name(RECIPE) == "Sales with names"


def test_a_missing_input_is_named():
    with pytest.raises(RecipeFailed, match="needs these tables: Customers"):
        run_recipe(RECIPE, {"Sales": SALES})


def test_a_failed_step_names_its_number():
    no_key = CUSTOMERS.rename(columns={"Customer ID": "Code"})
    with pytest.raises(RecipeFailed, match="Step 1 stopped") as caught:
        run_recipe(RECIPE, {"Sales": SALES, "Customers": no_key})
    assert caught.value.step == 1


@pytest.mark.parametrize("outputs", [[], ["Sales", "Sales with names"]])
def test_exactly_one_output_is_needed(outputs):
    with pytest.raises(RecipeFailed, match="exactly one output"):
        run_recipe({**RECIPE, "outputs": outputs}, {"Sales": SALES, "Customers": CUSTOMERS})


def test_an_unreadable_recipe_says_so():
    with pytest.raises(RecipeFailed, match="can't be read"):
        run_recipe({**RECIPE, "version": 99}, {})


# ---------- the page opened by a host ----------


def open_page(client, recipe=RECIPE, context=None):
    session = client.session
    request = RequestFactory().get("/")
    request.session = session
    url = open_for_host(
        request,
        {"Sales": SALES, "Customers": CUSTOMERS},
        recipe,
        host_name="FinData",
        context=context or {"upload": 7},
        cancel_url="/back/",
    )
    session.save()
    return url


def test_host_page_shows_the_send_bar_and_hides_adding_tables(client):
    url = open_page(client)
    assert "table=Sales+with+names" in url
    page = client.get(url).content.decode()
    assert "Use this table in FinData" in page
    assert "Add more data" not in page and "Start over" not in page
    assert store_of(client).steps  # the recipe's steps ran


@override_settings(TRANSFORM_DATA=HOOK)
def test_use_this_table_calls_the_hook_with_one_output(client):
    CALLS.clear()
    open_page(client)
    response = client.post("/transform/host/return/", {"output": "Sales with names"})
    assert response.status_code == 302 and response.url == "/done/"
    recipe, table, context = CALLS[0]
    assert recipe["outputs"] == ["Sales with names"]
    assert [t["name"] for t in recipe["tables"]] == ["Sales", "Customers"]
    assert context == {"upload": 7}
    assert list(table.columns) == ["Customer ID", "Sales", "Name"]
    assert store_of(client) is None  # cleared once sent
    # the saved recipe replays next month
    assert (
        len(run_recipe(json.loads(json.dumps(recipe)), {"Sales": SALES, "Customers": CUSTOMERS}))
        == 2
    )


@override_settings(TRANSFORM_DATA=HOOK)
def test_a_failed_step_blocks_sending(client):
    CALLS.clear()
    session = client.session
    request = RequestFactory().get("/")
    request.session = session
    no_key = CUSTOMERS.rename(columns={"Customer ID": "Code"})
    open_for_host(
        request,
        {"Sales": SALES, "Customers": no_key},
        RECIPE,
        host_name="FinData",
        context={},
        cancel_url="/back/",
    )
    session.save()
    page = client.get("/transform/").content.decode()
    assert "Step 1 stops" in page
    response = client.post("/transform/host/return/", {"output": "Sales"}, follow=True)
    assert "Fix or undo it first" in response.content.decode()
    assert not CALLS


@override_settings(TRANSFORM_DATA=HOOK)
def test_a_host_refusal_keeps_the_user_on_the_page(client):
    open_page(client, context={"refuse": True})
    response = client.post("/transform/host/return/", {"output": "Sales"}, follow=True)
    assert "FinData says no." in response.content.decode()
    assert store_of(client) is not None


def test_cancel_goes_back_and_clears(client):
    open_page(client, recipe=None)
    response = client.post("/transform/host/cancel/")
    assert response.url == "/back/"
    assert store_of(client) is None


def test_return_without_a_host_is_refused(client):
    response = client.post("/transform/host/return/", {"output": "x"}, follow=True)
    assert "not opened from another app" in response.content.decode()
