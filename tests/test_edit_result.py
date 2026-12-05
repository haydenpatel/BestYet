import json
import re

import pytest
from fake_grist import KEY
from test_add_result import field_errors, groups

from bestyet.data import current_data
from bestyet.grist import DEFAULT_TIMEOUT

TABLE = "/api/docs/DOC_ID_HERE/tables/Results"
# Result 2: Athlete A's 100m in Demo Meet 2, "13.20", 1st.
OPENED = {
    "was_athlete": "1",
    "was_event": "3",
    "was_meet": "2",
    "was_mark": "13.20",
    "was_place": "1",
}
SAME = {"athlete": "1", "event": "3", "meet": "2", "mark": "13.20", "place": "1"}


def row(fake, result_id):
    return next(r["fields"] for r in fake.rows["Results"] if r["id"] == result_id)


def edit(web, **changed):
    return web.post("/results/2/edit", data={**OPENED, **SAME, **changed})


def logged(fake):
    """The Grist calls made from now on, as "METHOD table[/rest]"."""
    calls = []
    handle = fake.transport.handler

    def log(request):
        calls.append(f"{request.method} {request.url.path.split('/tables/')[1]}")
        return handle(request)

    fake.transport.handler = log
    return calls


def selected(html, field):
    picker = re.search(rf'<select id="{field}".*?</select>', html, re.DOTALL)[0]
    return re.findall(r"<option [^>]*\bselected\b[^>]*>([^<]*)</option>", picker)


def test_a_meets_results_open_to_be_edited(web):
    html = web.get("/meets/2").text
    links = re.findall(r'<li><a class="row-link" href="([^"]*)">', html)
    assert links == [f"/results/{i}/edit" for i in (2, 3, 5, 8, 7)]


def test_the_form_holds_the_result_as_grist_has_it(fake, web):
    html = web.get("/results/2/edit").text
    assert "<title>Edit result - BestYet</title>" in html and "<h1>Edit result</h1>" in html
    assert 'action="/results/2/edit"' in html
    names = re.findall(r'<(?:input|select) (?:id="\w+" |type="hidden" )?name="(\w+)"', html)
    assert names == [*OPENED, "athlete", "event", "mark", "place", "meet", "meet", "athlete"]
    for name, value in OPENED.items():
        assert f'<input type="hidden" name="{name}" value="{value}">' in html
    assert selected(html, "athlete") == ["Athlete A"]
    assert groups(html)[1] == ["100m"]
    assert groups(html)[0][0] == ("Recent", ["800m", "100m"])
    assert re.search(
        r'<input id="mark" name="mark" value="13.20" required inputmode="decimal"', html
    )
    assert '<input id="place" name="place" value="1"' in html
    assert selected(html, "meet") == ["Demo Meet 2 · 18 Apr"]
    assert re.findall(r'<option value="\d+"[^>]*>(Demo Meet[^<]*)<', html) == [
        "Demo Meet 2 · 18 Apr",
        "Demo Meet 1 · 7 Mar",
    ]
    assert '<a class="button secondary" href="/meets/2">Cancel</a>' in html
    assert 'href="/meets" aria-current="page">Meets</a>' in html
    assert "autofocus" not in html and "confirmed" not in html
    assert fake.writes == []


@pytest.mark.parametrize("path", ["/results/99/edit", "/results/0/edit", "/results/x/edit"])
def test_an_unknown_result_is_not_found(web, path):
    response = web.get(path)
    assert response.status_code == 404
    assert "That page does not exist." in response.text


def test_only_what_was_changed_is_sent_and_nothing_is_read_first(fake, web):
    calls = logged(fake)
    response = edit(web, mark="13.1s", place="")
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?athlete=1&saved=2"
    assert calls == ["PATCH Results/records"]
    assert row(fake, 2)["Mark"] == "13.1" and row(fake, 2)["Place"] is None
    assert row(fake, 2)["Grade"] == "Grade 8"  # left for Grist, not sent


def test_a_changed_athlete_event_or_meet_is_checked_and_sent(fake, web):
    calls = logged(fake)
    response = edit(web, athlete="3", event="4", meet="1")
    assert response.headers["Location"] == "/meets/1?athlete=3&saved=2"
    reads = ["GET Athletes/records", "GET Events/records", "GET Meets/records"]
    assert calls == [*reads, "PATCH Results/records"]
    assert fake.writes == [("PATCH", TABLE + "/records")]
    fields = row(fake, 2)
    assert (fields["Athlete"], fields["Event"], fields["Meet"]) == (3, 4, 1)


def test_the_patch_holds_raw_inputs_only(fake, web):
    bodies = []
    handle = fake.transport.handler

    def keep(request):
        if request.method == "PATCH":
            bodies.append(json.loads(request.content))
        return handle(request)

    fake.transport.handler = keep
    edit(web, athlete="2", mark="13.456", confirmed="13.456", place="3")
    assert bodies == [
        {"records": [{"id": 2, "fields": {"Athlete": 2, "Mark": "13.456", "Place": 3}}]}
    ]


def test_nothing_changed_sends_nothing(fake, web):
    response = edit(web)
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?athlete=1&saved=2"
    assert fake.writes == []


def test_after_saving_the_meet_confirms_the_edit(fake, web):
    edit(web, mark="13.10", place="2")
    row(fake, 2)["Value"] = 13.1  # what Grist computes
    html = web.get("/meets/2?athlete=1&saved=2").text
    assert '<p class="added" role="status">Saved 100m: 13.10 s, 2nd.</p>' in html
    assert 'class="added"' not in web.get("/meets/2?athlete=2&saved=2").text  # not B's


@pytest.mark.parametrize(
    ("changed", "errors"),
    [
        ({"athlete": "99"}, [("athlete-error", "Choose an athlete.")]),
        ({"athlete": ""}, [("athlete-error", "Choose an athlete.")]),
        ({"athlete": "²"}, [("athlete-error", "Choose an athlete.")]),
        ({"event": "99"}, [("event-error", "Choose an event.")]),
        ({"meet": "x"}, [("meet-error", "Choose a meet.")]),
        ({"meet": "99"}, [("meet-error", "Choose a meet.")]),
        (
            {"mark": "fast"},
            [("mark-error", "Not a valid mark. Use a number like 2.98, or minutes like 2:15.30.")],
        ),
        ({"place": "1st"}, [("place-error", "Enter a place as a whole number, like 3.")]),
        (
            {"athlete": "99", "meet": "99"},
            [("athlete-error", "Choose an athlete."), ("meet-error", "Choose a meet.")],
        ),
    ],
)
def test_bad_input_is_shown_inline_and_nothing_is_sent(fake, web, changed, errors):
    response = edit(web, **changed)
    assert response.status_code == 422
    assert field_errors(response.text) == errors
    assert response.text.count("autofocus") == 1
    first = errors[0][0].removesuffix("-error")
    assert re.search(rf'id="{first}"[^>]*autofocus', response.text)
    for name, value in OPENED.items():  # the form still knows how it opened
        assert f'name="{name}" value="{value}"' in response.text
    assert fake.writes == []


def test_more_than_two_decimals_warns_then_saves_when_sent_again(fake, web):
    response = edit(web, mark="13.456")
    assert response.status_code == 422
    assert field_errors(response.text) == [
        (
            "mark-warning",
            "More than two decimals; check the mark is correct. Save it again to keep it.",
        )
    ]
    assert re.search(r'id="mark"[^>]*autofocus', response.text)
    assert fake.writes == []
    assert edit(web, mark="13.456", confirmed="13.456").status_code == 303
    assert row(fake, 2)["Mark"] == "13.456"


def test_a_stored_mark_with_more_decimals_is_not_warned_about_again(fake, web):
    row(fake, 2)["Mark"] = "13.205"
    html = web.get("/results/2/edit").text
    assert '<input type="hidden" name="confirmed" value="13.205">' in html
    sent = {**OPENED, **SAME, "was_mark": "13.205", "mark": "13.205", "confirmed": "13.205"}
    response = web.post("/results/2/edit", data={**sent, "place": "2"})
    assert response.status_code == 303
    assert row(fake, 2)["Place"] == 2


def test_a_failed_save_keeps_the_form_and_says_so_readably(fake, web):
    fake.fail_on = "PATCH " + TABLE
    response = edit(web, mark="13.15", place="4")
    assert response.status_code == 502
    assert (
        '<p class="problem" role="alert">Grist reported a server error (HTTP 500). '
        "Try again in a moment.</p>" in response.text
    )
    assert 'value="13.15"' in response.text and 'value="4"' in response.text
    assert 'name="was_mark" value="13.20"' in response.text
    assert "boom" not in response.text and KEY not in response.text


def test_deleting_asks_first_and_works_without_scripting(web):
    html = web.get("/results/2/edit").text
    folded = re.search(r'<details class="delete">(.*?)</details>', html, re.DOTALL)[1]
    assert '<summary class="button secondary">Delete result</summary>' in folded
    assert "Delete this result? This cannot be undone." in folded
    form = re.search(r"<form ([^>]*)>", folded)[1]
    assert 'method="post" action="/results/2/delete"' in form
    assert 'hx-replace-url="true"' in form and 'hx-disabled-elt="find button"' in form
    assert '<input type="hidden" name="meet" value="2">' in folded
    assert '<input type="hidden" name="athlete" value="1">' in folded


def test_deleting_removes_the_row_and_opens_its_meet(fake, web):
    calls = logged(fake)
    response = web.post("/results/2/delete", data={"meet": "2", "athlete": "1"})
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?athlete=1&deleted=1"
    assert calls == ["POST Results/data/delete"]
    assert [r["id"] for r in fake.rows["Results"]] == [1, 3, 4, 5, 6, 7, 8]
    html = web.get("/meets/2?athlete=1&deleted=1").text
    assert '<p class="added" role="status">Result deleted.</p>' in html


def test_a_delete_with_no_meet_opens_meets(fake, web):
    response = web.post("/results/2/delete")
    assert response.headers["Location"] == "/meets"
    assert all(r["id"] != 2 for r in fake.rows["Results"])


def test_a_delete_sent_again_after_it_landed_still_opens_the_meet(fake, web):
    web.post("/results/2/delete", data={"meet": "2", "athlete": "1"})
    response = web.post("/results/2/delete", data={"meet": "2", "athlete": "1"})
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?athlete=1&deleted=1"


def test_a_failed_delete_says_so_and_keeps_the_result(fake, web):
    fake.fail_on = "POST " + TABLE + "/data/delete"
    response = web.post("/results/2/delete", data={"meet": "2", "athlete": "1"})
    assert response.status_code == 502
    assert "Grist reported a server error (HTTP 500)." in response.text
    assert "<h1>Edit result</h1>" in response.text
    assert any(r["id"] == 2 for r in fake.rows["Results"])
    assert response.headers["HX-Replace-Url"] == "/results/2/edit"


def test_the_delete_address_opens_the_edit_page(fake, web):
    response = web.get("/results/2/delete")
    assert response.status_code == 303
    assert response.headers["Location"] == "/results/2/edit"
    assert fake.writes == []


@pytest.mark.parametrize("path", ["/results/2/edit", "/results/2/delete"])
def test_edits_and_deletes_from_another_site_are_refused(fake, web, path):
    data = {**OPENED, **SAME, "mark": "9.99", "meet": "2"}
    response = web.post(path, data=data, headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    assert fake.writes == []


def test_the_forms_wait_longer_than_grist(web):
    html = web.get("/results/2/edit").text
    for form in re.findall(r"<form ([^>]*)>", html):
        timeout = json.loads(re.search(r"hx-request='([^']*)'", form)[1])["timeout"]
        assert timeout > DEFAULT_TIMEOUT * 1000


def test_names_are_escaped(fake, web):
    fake.rows["Athletes"][0]["fields"]["Name"] = "<s>A</s>"
    fake.rows["Meets"][1]["fields"]["Name"] = "<b>M</b>"
    html = web.get("/results/2/edit").text
    assert "<s>" not in html and "<b>" not in html
    assert "&lt;s&gt;A&lt;/s&gt;" in html and "&lt;b&gt;M&lt;/b&gt;" in html


def test_only_raw_inputs_can_be_written(app):
    with app.app_context(), pytest.raises(ValueError, match="Grade"):
        current_data().update_result(2, {"Mark": "13.1", "Grade": "Grade 9"})
