"""After an update an open page loads the next one whole, so it gets the new script and styles."""

import re
import shutil

import pytest

from bestyet import assets

HTMX = {"HX-Request": "true"}


def version(web):
    return re.search(r'hx-headers=\'\{"BestYet-Assets": "([0-9a-f]{12})"\}\'', web.get("/").text)[1]


def current(web):
    return {**HTMX, assets.HEADER: version(web)}


def stale():
    return {**HTMX, assets.HEADER: "0" * 12}


def test_static_addresses_carry_the_version_the_page_sends(web):
    html = web.get("/").text
    addresses = re.findall(r'(?:href|src)="(/static/[^"]*)"', html)
    assert addresses == [
        f"/static/{name}?v={version(web)}" for name in ("app.css", "htmx.min.js", "app.js")
    ]
    for address in addresses:
        with web.get(address, headers=HTMX) as response:
            assert response.status_code == 200
            assert "HX-Redirect" not in response.headers


@pytest.mark.parametrize("name", ["static/app.js", "static/app.css", "templates/base.html"])
def test_the_version_follows_the_files(app, tmp_path, name):
    before = assets.version_of(app)
    for folder in ("static", "templates"):
        shutil.copytree(f"{app.root_path}/{folder}", tmp_path / folder)
    app.root_path, app.static_folder = str(tmp_path), str(tmp_path / "static")
    assert assets.version_of(app) == before  # by content, not by place or time
    with (tmp_path / name).open("a") as changed:
        changed.write("\n")
    assert assets.version_of(app) != before


@pytest.mark.parametrize("headers", [stale(), HTMX], ids=["older", "from before versions"])
@pytest.mark.parametrize("path", ["/", "/?athlete=1", "/meets", "/meets/1?saved=2", "/nope"])
def test_a_load_by_an_out_of_date_page_is_made_whole(fake, web, headers, path):
    fake.fail_on = "/api/"  # the whole page load reads Grist, not this one
    response = web.get(path, headers=headers)
    assert (response.status_code, response.text) == (200, "")
    assert response.headers["HX-Redirect"] == path


def test_the_address_to_load_keeps_a_path_prefix_and_the_message(web):
    response = web.get(
        "/meets/1?deleted=100m%3A+13.20+s",
        headers=stale(),
        environ_overrides={"SCRIPT_NAME": "/bestyet"},
    )
    assert response.headers["HX-Redirect"] == "/bestyet/meets/1?deleted=100m%3A+13.20+s"


def test_up_to_date_and_whole_page_loads_are_answered_as_before(web):
    for headers in (current(web), {}):
        response = web.get("/meets", headers=headers)
        assert "HX-Redirect" not in response.headers
        assert "<h1>Meets</h1>" in response.text


def test_pages_are_never_stored_so_back_loads_them_from_the_server(web):
    for path, headers in (
        ("/meets", {}),
        ("/meets", current(web)),
        ("/meets", stale()),
        ("/x", {}),
    ):
        assert web.get(path, headers=headers).headers["Cache-Control"] == "no-store"
    with web.get("/static/app.js") as response:
        assert "no-store" not in response.headers.get("Cache-Control", "")


def test_a_saved_form_is_taken_once_and_its_confirmation_is_loaded_whole(fake, web):
    before = len(fake.rows["Results"])
    sent = web.post("/meets/1/add?athlete=1", data={"event": "1", "mark": "13.10"}, headers=stale())
    assert sent.status_code == 303  # not held back
    assert len(fake.rows["Results"]) == before + 1
    # htmx follows the redirect with the same headers, from the page the form is on
    shown = {**stale(), "HX-Current-URL": "http://localhost/meets/1/add?athlete=1"}
    target = web.get(sent.location, headers=shown).headers["HX-Redirect"]
    assert target == sent.location
    assert "Added " in web.get(target).text
    assert len(fake.rows["Results"]) == before + 1


def test_a_form_shown_again_is_not_replaced_by_a_whole_load(web):
    response = web.post("/meets/new", data={"name": "Typed", "date": ""}, headers=stale())
    assert response.status_code == 422
    assert "HX-Redirect" not in response.headers
    assert 'value="Typed"' in response.text


def test_choosing_an_athlete_in_add_result_keeps_the_page_and_what_was_typed(web):
    shown = {**stale(), "HX-Current-URL": "http://localhost/meets/1/add?athlete=1"}
    assert "HX-Redirect" not in web.get("/meets/1/add?athlete=2", headers=shown).headers
    # opening the panel from the meet, or closing it, is a whole load
    opened = {**stale(), "HX-Current-URL": "http://localhost/meets/1"}
    assert "HX-Redirect" in web.get("/meets/1/add", headers=opened).headers
    assert "HX-Redirect" in web.get("/meets/1", headers=shown).headers


def test_the_script_keeps_the_history_when_it_loads_a_page_whole(web):
    with web.get("/static/app.js") as response:
        script = response.text
    handler = script[script.index('"htmx:beforeOnLoad"') :]
    handler = handler[: handler.index("\n  });")]
    assert 'getResponseHeader("HX-Redirect")' in handler
    assert "!elt.closest('[hx-replace-url=\"true\"]') && !samePlace(path)) return;" in handler
    assert "event.detail.keepIndicators = true;" in handler
    assert "history.back();" in handler and "location.replace(path);" in handler
    assert "outOfDate = true;" in handler
    # an old page brought back from the browser's page cache is loaded again
    assert "if (outOfDate) return location.reload();" in script
    # the bar and the dimming stay while the whole page is on its way
    assert "if (event.detail.xhr !== request || outOfDate) return;\n    done();" in script
