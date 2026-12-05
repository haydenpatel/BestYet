import json
import re
from datetime import date

import pytest
from fake_grist import KEY

from bestyet import dates
from bestyet.grist import REQUEST_TIMEOUT

MEETS = "/api/docs/DOC_ID_HERE/tables/Meets/records"


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(dates, "today", lambda tz: date(2026, 12, 1))


def values(html):
    """The form's fields as {name: value}."""
    return dict(re.findall(r'<input id="\w+" name="(\w+)"(?: type="date")? value="([^"]*)"', html))


def suggested(html):
    """The locations the form suggests, in order."""
    datalist = re.search(r'<datalist id="locations">(.*?)</datalist>', html, re.DOTALL)[1]
    return re.findall(r'<option value="([^"]*)"></option>', datalist)


def field_errors(html):
    return re.findall(r'<p class="field-error" id="(\w+)-error">([^<]*)</p>', html)


def meet(fake, row_id):
    return next(r["fields"] for r in fake.rows["Meets"] if r["id"] == row_id)


def test_a_new_meet_is_for_today_with_no_location(fake, web):
    html = web.get("/meets/new").text
    assert "<title>New meet - BestYet</title>" in html
    assert "<h1>New meet</h1>" in html
    assert values(html) == {"name": "", "date": "2026-12-01", "location": ""}
    assert '<form class="form" method="post"\n      action="/meets/new"' in html
    assert 'href="/meets" class="current" hx-replace-url="true" data-up>Meets</a>' in html
    assert ">Add meet</button>" in html
    assert fake.writes == []


def test_past_locations_are_suggested_once_each_most_recent_first(fake, web):
    fake.rows["Meets"] += [
        {"id": 3, "fields": {"Name": "A", "Date": None, "Location": "Undated Park"}},
        {
            "id": 4,
            "fields": {
                "Name": "B",
                "Date": dates.to_grist(date(2026, 5, 2)),
                "Location": " demo field ",
            },
        },
        {
            "id": 5,
            "fields": {"Name": "C", "Date": dates.to_grist(date(2026, 5, 9)), "Location": "  "},
        },
        {  # a meet with no name is not listed, but its location counts
            "id": 6,
            "fields": {"Name": " ", "Date": None, "Location": "Unnamed Track"},
        },
    ]
    html = web.get("/meets/new").text
    assert 'value="" list="locations"' in html
    assert suggested(html) == ["demo field", "Demo Stadium", "Unnamed Track", "Undated Park"]
    assert suggested(web.get("/meets/2/edit").text) == suggested(html)
    fake.rows["Meets"] = []
    assert suggested(web.get("/meets/new").text) == []


@pytest.mark.parametrize(
    ("path", "back"), [("/meets/new", "/meets"), ("/meets/2/edit", "/meets/2")]
)
def test_cancel_goes_up_to_where_the_form_was_opened_from(web, path, back):
    html = web.get(path).text
    assert (
        f'<a class="button secondary" href="{back}" hx-replace-url="true" data-up>Cancel</a>'
        in html
    )


def test_adding_a_meet_stores_what_was_entered_and_opens_it(fake, web):
    sent = {"name": "  Invented \t Meet ", "date": "2026-11-01", "location": " Invented Oval "}
    response = web.post("/meets/new", data=sent)
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/3"
    assert fake.writes == [("POST", MEETS)]
    # raw inputs only, and the date entered is the date stored (UTC midnight)
    assert meet(fake, 3) == {
        "Name": "Invented Meet",
        "Date": 1793491200,
        "Location": "Invented Oval",
    }
    assert "<h1>Invented Meet</h1>" in web.get("/meets/3").text


def test_a_location_is_optional(fake, web):
    response = web.post("/meets/new", data={"name": "M", "date": "2026-11-01", "location": ""})
    assert response.status_code == 303
    assert meet(fake, 3)["Location"] == ""


@pytest.mark.parametrize(
    ("sent", "errors"),
    [
        ({"name": " ", "date": "2026-11-01"}, [("name", "Enter a name.")]),
        ({"name": "M", "date": ""}, [("date", "Enter a date.")]),
        ({"name": "M", "date": "2026-02-30"}, [("date", "Enter a date.")]),
        ({"name": "M", "date": "1 Nov"}, [("date", "Enter a date.")]),
        ({}, [("name", "Enter a name."), ("date", "Enter a date.")]),
    ],
)
def test_a_name_and_a_real_date_are_needed(fake, web, sent, errors):
    response = web.post("/meets/new", data={**sent, "location": "Kept"})
    assert response.status_code == 422
    assert field_errors(response.text) == errors
    assert values(response.text)["location"] == "Kept"
    assert response.text.count("autofocus") == 1
    assert fake.writes == []


def test_the_same_name_and_date_as_another_meet_is_refused(fake, web):
    meet(fake, 2)["Name"] = "Demo  Meet 2 "  # as typed in Grist
    sent = {"name": " demo meet   2 ", "date": "2026-04-18", "location": "Elsewhere"}
    response = web.post("/meets/new", data=sent)
    assert response.status_code == 422
    assert (
        "There is already a meet called “Demo  Meet 2” on 18 Apr. "
        '<a href="/meets/2">Open it</a>' in response.text
    )
    assert values(response.text) == {
        "name": "demo meet 2",
        "date": "2026-04-18",
        "location": "Elsewhere",
    }
    assert fake.writes == []


def test_the_same_name_on_another_date_is_allowed(fake, web):
    response = web.post("/meets/new", data={"name": "Demo Meet 2", "date": "2026-04-19"})
    assert response.status_code == 303
    assert meet(fake, 3)["Name"] == "Demo Meet 2"


def test_the_meet_header_leads_to_edit(web):
    html = web.get("/meets/2").text
    assert '<a class="edit" href="/meets/2/edit" aria-label="Edit meet">Edit</a>' in html


def test_editing_shows_the_meet(fake, web):
    html = web.get("/meets/2/edit").text
    assert "<h1>Edit meet</h1>" in html
    assert values(html) == {"name": "Demo Meet 2", "date": "2026-04-18", "location": "Demo Stadium"}
    assert 'action="/meets/2/edit"' in html
    assert ">Save</button>" in html
    meet(fake, 2).update(Date=None, Location=None)
    assert values(web.get("/meets/2/edit").text) == {
        "name": "Demo Meet 2",
        "date": "",
        "location": "",
    }
    assert fake.writes == []


def test_editing_saves_and_opens_the_meet(fake, web):
    sent = {"name": "Demo Meet 2b", "date": "2026-04-19", "location": ""}
    response = web.post("/meets/2/edit", data=sent)
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2"
    assert fake.writes == [("PATCH", MEETS)]
    assert meet(fake, 2) == {
        "Name": "Demo Meet 2b",
        "Date": dates.to_grist(date(2026, 4, 19)),
        "Location": "",
        "ResultCount": 5,
    }


def test_an_edited_meet_may_keep_its_name_and_date_but_not_take_anothers(fake, web):
    same = {"name": "Demo Meet 2", "date": "2026-04-18", "location": "New place"}
    assert web.post("/meets/2/edit", data=same).status_code == 303
    other = {"name": "Demo Meet 1", "date": "2026-03-07"}
    response = web.post("/meets/2/edit", data=other)
    assert response.status_code == 422
    assert 'already a meet called “Demo Meet 1” on 7 Mar. <a href="/meets/1">' in response.text
    assert 'action="/meets/2/edit"' in response.text
    assert fake.writes == [("PATCH", MEETS)]


@pytest.mark.parametrize("path", ["/meets/99/edit", "/meets/0/edit"])
def test_an_unknown_meet_cannot_be_edited(fake, web, path):
    meet(fake, 1)["Name"] = " "  # hidden, so not editable either
    for unknown in (path, "/meets/1/edit"):
        assert web.get(unknown).status_code == 404
        assert web.post(unknown, data={"name": "M", "date": "2026-11-01"}).status_code == 404
    assert fake.writes == []


@pytest.mark.parametrize(
    ("fail_on", "path"),
    [
        ("POST " + MEETS, "/meets/new"),
        ("PATCH " + MEETS, "/meets/2/edit"),
        ("GET " + MEETS, "/meets/new"),  # reading the meets to look for a duplicate
        ("GET " + MEETS, "/meets/2/edit"),
    ],
)
def test_a_failed_grist_call_keeps_the_form_and_says_so_readably(fake, web, fail_on, path):
    fake.fail_on = fail_on
    sent = {"name": "Kept name", "date": "2026-11-01", "location": "Kept place"}
    response = web.post(path, data=sent)
    assert response.status_code == 502
    assert (
        '<p class="problem" role="alert">Grist reported a server error (HTTP 500). '
        "Try again in a moment.</p>" in response.text
    )
    assert values(response.text) == {
        "name": "Kept name",
        "date": "2026-11-01",
        "location": "Kept place",
    }
    assert f'action="{path}"' in response.text
    assert "boom" not in response.text and KEY not in response.text


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site", "Origin": "http://localhost"},
        {"Origin": "https://elsewhere.example"},
        {"Origin": "null"},
    ],
)
def test_forms_sent_from_another_site_are_refused(fake, web, headers):
    for path in ("/meets/new", "/meets/2/edit"):
        response = web.post(path, data={"name": "M", "date": "2026-11-01"}, headers=headers)
        assert response.status_code == 403
        assert "That form can only be sent from BestYet itself." in response.text
    assert fake.writes == []


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "same-origin", "Origin": "http://localhost"},
        {"Sec-Fetch-Site": "none"},
        {"Origin": "http://localhost"},
        {"Origin": "https://localhost"},  # behind a proxy that ends TLS
        {},  # no browser
    ],
)
def test_forms_sent_from_the_app_itself_are_taken(fake, web, headers):
    response = web.post("/meets/new", data={"name": "M", "date": "2026-11-01"}, headers=headers)
    assert response.status_code == 303


def test_the_form_works_without_scripting_and_waits_longer_than_grist(web):
    html = web.get("/meets/new").text
    form = re.search(r"<form ([^>]*)>", html)[1]
    assert 'method="post"' in form and 'action="/meets/new"' in form
    assert 'hx-replace-url="true"' in form
    assert 'hx-disabled-elt="find button"' in form
    timeout = json.loads(re.search(r"hx-request='([^']*)'", form)[1])["timeout"]
    assert timeout > 2 * REQUEST_TIMEOUT * 1000  # a read, then the write
    assert re.search(r'<input id="name" name="name" value="" required', html)
    assert re.search(r'<input id="date" name="date" type="date" value="[^"]*" required', html)


def test_a_failed_send_keeps_the_form_and_offers_no_reload(web):
    with web.get("/static/app.js") as response:
        script = response.text
    assert 'warn("Could not save. Check the connection and try again.");' in script
    assert "link.hidden = !path;" in script
    assert 'announce(saving ? "Saving" : "Loading");' in script
    # a reply that is not one of the app's pages (a proxy's error page) is a failed send too
    assert "if (sending(event.detail)) failed(event);\n      else location.assign(" in script


def test_while_a_form_is_sent_nothing_else_takes_taps(web):
    with web.get("/static/app.js") as response:
        script = response.text
    assert 'if (saving) root.classList.add("saving");' in script
    assert 'root.classList.contains("saving")) &&\n        controlFor(control) !== chosen' in script
    assert 'root.classList.remove("loading", "saving");' in script
    with web.get("/static/app.css") as response:
        css = response.text
    assert ".saving a:not(.chosen), .saving .pick:not(.chosen) { opacity: 0.4;" in css


def test_names_are_escaped(fake, web):
    meet(fake, 2).update(Name='"><b>M</b>', Location="<i>L</i>")
    html = web.get("/meets/2/edit").text
    assert "<b>" not in html and "<i>" not in html
    assert 'value="&#34;&gt;&lt;b&gt;M&lt;/b&gt;"' in html
    response = web.post("/meets/new", data={"name": '"><b>m</b>', "date": "2026-04-18"})
    assert "<b>" not in response.text
    assert "“&#34;&gt;&lt;b&gt;M&lt;/b&gt;”" in response.text


def test_a_saved_edit_goes_back_to_the_meet_behind_it(web):
    with web.get("/static/app.js") as response:
        script = response.text
    # the meet the edit was opened from is loaded again, not added a second time
    assert "stepsBackTo(info.responsePath) === 1 // the page right behind" in script
    assert (
        "event.detail.shouldSwap = false;\n      goingUp = true;\n      history.back();" in script
    )
    # a replaced entry keeps the pages behind it
    assert "pending = { behind: notes.behind };" in script


def test_going_up_steps_back_to_the_nearest_entry_however_far(web):
    with web.get("/static/app.js") as response:
        script = response.text
    # Meets -> meet -> Edit meet: the Meets tab goes back two steps, so Back never lands on the meet
    assert "var steps = behind().indexOf(path) + 1;" in script
    assert "return steps && history.length > steps ? steps : 0;" in script
    assert "history.go(-steps);" in script
    assert "pending = { behind: trail.slice(0, MOST_BEHIND) };" in script
