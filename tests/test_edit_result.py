import json
import re

import httpx
import pytest
from fake_grist import KEY
from test_add_result import NOT_SAVED, bar, field_errors, groups, problem

from bestyet.data import current_data
from bestyet.grist import DEFAULT_TIMEOUT

TABLE = "/api/docs/DOC_ID_HERE/tables/Results"
# Result 2: Athlete A's 100m in Demo Meet 2, "13.20", 1st. Result 5: Athlete B's Discus there.
OPENED = {
    "was_athlete": "1",
    "was_event": "3",
    "was_meet": "2",
    "was_mark": "13.20",
    "was_place": "1",
}
SAME = {"athlete": "1", "event": "3", "meet": "2", "mark": "13.20", "place": "1"}
READS = {t: f"GET {TABLE.replace('Results', t)}/records" for t in ("Athletes", "Events", "Meets")}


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


def fail_once(fake, line):
    handle, failed = fake.transport.handler, []

    def answer(request):
        if not failed and f"{request.method} {request.url.path}" == line:
            failed.append(line)
            return httpx.Response(500, json={"error": "boom"})
        return handle(request)

    fake.transport.handler = answer


def selected(html, field):
    picker = re.search(rf'<select id="{field}".*?</select>', html, re.DOTALL)[0]
    return re.findall(r"<option [^>]*\bselected\b[^>]*>([^<]*)</option>", picker)


def notice(html):
    found = re.search(r'<p class="added notice" role="status" data-announce>([^<]*)</p>', html)
    return found and found[1]


def lit(html):
    return re.findall(r'<li class="just-added">\s*<a class="row-link" id="result-(\d+)"', html)


def test_a_result_row_opens_its_edit_panel_as_a_page_of_its_own(fake, web):
    html = web.get("/meets/2").text
    links = re.findall(r'<a class="row-link" id="result-(\d+)" href="([^"]*)"([^>]*)>', html)
    assert [(i, href) for i, href, _ in links] == [
        (str(i), f"/results/{i}/edit") for i in (2, 3, 5, 8, 7)
    ]
    assert 'hx-replace-url="true" hx-swap="outerHTML show:none" data-add-toggle' in links[0][2]
    assert "data-add-panel" not in html and fake.writes == []


def test_the_panel_holds_the_result_as_grist_has_it(fake, web):
    html = web.get("/results/2/edit").text
    assert "<title>Edit result - Demo Meet 2 - BestYet</title>" in html
    assert "<h1>Demo Meet 2</h1>" in html and 'class="card"' in html  # the meet stays behind
    assert '<h2 id="add-title">Edit result</h2>' in html
    assert (
        '<a class="close" href="/meets/2" hx-replace-url="true" data-add-toggle '
        'data-return="result-2" aria-label="Close Edit result">×</a>' in html
    )
    assert bar(html) is None  # no "Add result" while a result is being edited
    assert re.findall(r'<li class="editing">\s*<a class="row-link" id="result-(\d+)"', html) == [
        "2"
    ]
    for name, value in OPENED.items():
        assert f'<input type="hidden" name="{name}" value="{value}">' in html
    assert selected(html, "athlete") == ["Athlete A"]
    assert groups(html)[1] == ["100m"] and groups(html)[0][0] == ("Recent", ["800m", "100m"])
    assert re.search(r'<input id="mark" name="mark" value="13.20" inputmode="decimal"', html)
    assert 'id="mark-hint">Seconds, like 13.45</p>' in html
    assert '<input id="place" name="place" value="1"' in html
    assert selected(html, "meet") == ["Demo Meet 2 · 18 Apr"]
    assert re.findall(r'<option value="\d+"[^>]*>(Demo Meet[^<]*)<', html) == [
        "Demo Meet 2 · 18 Apr",
        "Demo Meet 1 · 7 Mar",
    ]
    assert 'action="/results/2/edit"' in html and ">Save</button>" in html
    assert "autofocus" not in html and "confirmed" not in html
    assert 'href="/meets" class="current"' in html
    assert fake.writes == []


@pytest.mark.parametrize("path", ["/results/99/edit", "/results/0/edit", "/results/x/edit"])
def test_an_unknown_result_is_not_found(web, path):
    response = web.get(path)
    assert response.status_code == 404
    assert "That page does not exist." in response.text


def test_a_result_with_no_meet_is_not_found(fake, web):
    row(fake, 2)["Meet"] = 0
    assert web.get("/results/2/edit").status_code == 404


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
    assert response.headers["Location"] == "/meets/2?athlete=3&saved=2"  # the meet it was opened on
    assert calls == ["GET Athletes/records", "GET Events/records", "GET Meets/records"] + [
        "PATCH Results/records"
    ]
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


def test_nothing_changed_sends_nothing_and_closes(fake, web):
    response = edit(web)
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?athlete=1&saved=2"
    assert fake.writes == []


def test_after_saving_the_panel_is_closed_and_the_save_said_and_lit(fake, web):
    edit(web, mark="13.10", place="2")
    row(fake, 2)["Value"] = 13.1  # what Grist computes
    html = web.get("/meets/2?athlete=1&saved=2").text
    assert notice(html) == "Saved 100m: 13.10 s, 2nd."
    assert lit(html) == ["2"]
    assert "data-add-panel" not in html and bar(html) == "/meets/2/add?athlete=1"


def test_a_result_moved_to_another_meet_says_where_it_went(fake, web):
    edit(web, meet="1")
    html = web.get("/meets/2?athlete=1&saved=2").text
    assert notice(html) == "Saved 100m: 13.20 s, 1st. Moved to Demo Meet 1."
    assert lit(html) == [] and 'id="result-2"' not in html
    assert 'id="result-2"' in web.get("/meets/1").text


def test_a_saved_notice_needs_the_result(web):
    assert notice(web.get("/meets/2?saved=99").text) is None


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
def test_bad_input_is_shown_inline_in_the_panel_and_nothing_is_sent(fake, web, changed, errors):
    response = edit(web, **changed)
    assert response.status_code == 422
    assert field_errors(response.text) == errors
    assert "data-add-panel" in response.text and response.text.count("autofocus") == 1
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
            "More than two decimals; check the mark is correct. Save again to keep it.",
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
    assert web.post("/results/2/edit", data={**sent, "place": "2"}).status_code == 303
    assert row(fake, 2)["Place"] == 2


def test_minutes_are_read_as_for_adding_and_refused_for_a_distance(fake, web):
    assert edit(web, mark="2.15.30", place="1").status_code == 303  # a time: 2:15.30
    assert row(fake, 2)["Mark"] == "2:15.30"
    calls = logged(fake)
    discus = {
        "was_athlete": "2",
        "was_event": "15",
        "was_meet": "2",
        "was_mark": "23.10",
        "was_place": "1",
    }
    sent = {"athlete": "2", "event": "15", "meet": "2", "mark": "2.15.30", "place": "1"}
    response = web.post("/results/5/edit", data={**discus, **sent})
    assert response.status_code == 422
    assert field_errors(response.text) == [("mark-error", "A distance is metres, like 4.52.")]
    assert calls[:1] == ["GET Events/records"]  # read only because the mark has minutes
    assert web.post("/results/5/edit", data={**discus, **sent, "mark": "24.5"}).status_code == 303


@pytest.mark.parametrize(
    "line",
    ["PATCH " + TABLE + "/records", READS["Athletes"], READS["Events"], READS["Meets"]],
)
def test_any_failed_grist_call_keeps_the_form_as_typed(fake, web, line):
    fail_once(fake, line)
    response = edit(web, athlete="3", event="4", meet="1", mark="13.15", place="4")
    assert response.status_code == 502
    assert problem(response.text) == NOT_SAVED
    assert 'value="13.15"' in response.text and 'value="4"' in response.text
    assert 'name="was_mark" value="13.20"' in response.text
    assert "boom" not in response.text and KEY not in response.text
    assert row(fake, 2)["Mark"] == "13.20"  # nothing changed


def test_with_grist_out_of_reach_the_message_still_shows(fake, web):
    fake.fail_on = READS["Meets"].split(" ", 1)[1]
    response = edit(web, meet="1")
    assert response.status_code == 502
    assert NOT_SAVED in response.text and "Something went wrong" not in response.text
    assert fake.writes == []


def test_saving_a_result_deleted_elsewhere_says_so_and_closes(fake, web):
    fake.rows["Results"] = [r for r in fake.rows["Results"] if r["id"] != 2]
    response = edit(web, mark="13.1")
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?gone=1"
    assert notice(web.get("/meets/2?gone=1").text) == "This result no longer exists."


def test_the_delete_button_asks_twice(fake, web):
    html = web.get("/results/2/edit").text
    form = re.search(r'<form class="delete-form" ([^>]*)>(.*?)</form>', html, re.DOTALL)
    assert 'method="post" action="/results/2/delete"' in form[1]
    assert 'hx-replace-url="true"' in form[1] and 'data-return="result-2"' in form[1]
    for name, value in (("meet", "2"), ("athlete", "1"), ("label", "100m: 13.20 s")):
        assert f'<input type="hidden" name="{name}" value="{value}">' in form[2]
    # without scripting: a fold-out holds the question and the button
    assert "Delete this result? This cannot be undone." in form[2]
    assert '<summary class="button secondary">Delete result</summary>' in form[2]
    # with scripting: "Delete" sends nothing; the question that replaces it is a plain submit,
    # with "Cancel" beside it
    assert 'class="button secondary delete-tap" type="button" data-delete-ask>Delete<' in form[2]
    ask = re.search(r'<div class="actions delete-ask">(.*?)</div>', form[2], re.DOTALL)[1]
    assert re.findall(r'<button [^>]*type="(\w+)"[^>]*>([^<]*)</button>', ask) == [
        ("submit", "Delete this result?"),
        ("button", "Cancel"),
    ]
    script = web.get("/static/app.js").text
    assert '"[data-delete-ask], [data-delete-cancel]"' in script
    assert "ASK_FOR" not in script  # it stays until Cancel
    css = web.get("/static/app.css").text
    assert (
        ".delete-form.tap .delete-fold, .delete-form.tap.armed .delete-tap { display: none; }"
        in css
    )
    assert "touch-action: manipulation" in css
    # hidden until app.js is there, by selectors that outrank the buttons' own display
    assert ".delete-form .delete-tap, .delete-form .delete-ask { display: none; }" in css


def test_a_failed_save_keeps_the_panel_by_finding_the_form_that_was_sent(web):
    script = web.get("/static/app.js").text
    assert "(detail.requestConfig && detail.requestConfig.elt) || detail.elt;" in script


def test_focus_goes_back_to_the_row_with_scripting(web):
    script = web.get("/static/app.js").text
    assert "returning = back ? back.dataset.return : null;" in script
    assert "document.getElementById(returning)" in script
    assert 'querySelector(".just-added, .editing")' in script


def test_deleting_removes_the_row_and_says_what_was_deleted(fake, web):
    calls = logged(fake)
    sent = {"meet": "2", "athlete": "1", "label": "100m: 13.20 s"}
    response = web.post("/results/2/delete", data=sent)
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?athlete=1&deleted=100m:+13.20+s"
    assert calls == ["POST Results/data/delete"]
    assert [r["id"] for r in fake.rows["Results"]] == [1, 3, 4, 5, 6, 7, 8]
    html = web.get(response.headers["Location"]).text
    assert notice(html) == "Deleted 100m: 13.20 s."
    assert "data-add-panel" not in html


def test_a_delete_with_no_meet_opens_meets(fake, web):
    response = web.post("/results/2/delete")
    assert response.headers["Location"] == "/meets"
    assert all(r["id"] != 2 for r in fake.rows["Results"])


def test_what_a_delete_says_is_escaped_and_short(web):
    html = web.get("/meets/2?deleted=" + "<b>x</b>" * 20).text
    assert "<b>x" not in html and notice(html).count("&lt;b&gt;") == 8


def test_deleting_a_result_already_gone_is_said_as_deleted(fake, web):
    sent = {"meet": "2", "athlete": "1", "label": "100m: 13.20 s"}
    web.post("/results/2/delete", data=sent)
    response = web.post("/results/2/delete", data=sent)  # as Grist takes it: no error
    assert response.status_code == 303
    assert notice(web.get(response.headers["Location"]).text) == "Deleted 100m: 13.20 s."
    assert [r["id"] for r in fake.rows["Results"]] == [1, 3, 4, 5, 6, 7, 8]


def test_a_failed_delete_keeps_the_panel_with_could_not_save(fake, web):
    fail_once(fake, "POST " + TABLE + "/data/delete")
    response = web.post("/results/2/delete", data={"meet": "2", "athlete": "1", "label": "x"})
    assert response.status_code == 502
    assert problem(response.text) == NOT_SAVED
    assert '<h2 id="add-title">Edit result</h2>' in response.text
    assert response.headers["HX-Replace-Url"] == "/results/2/edit"  # not the delete address
    assert any(r["id"] == 2 for r in fake.rows["Results"])


def test_a_delete_with_grist_out_of_reach_shows_the_message_alone(fake, web):
    fake.fail_on = "/api/docs"
    response = web.post("/results/2/delete", data={"meet": "2", "athlete": "1"})
    assert response.status_code == 502
    assert NOT_SAVED in response.text and "Something went wrong" not in response.text


def test_the_delete_address_opens_the_edit_page(fake, web):
    response = web.get("/results/2/delete")
    assert response.status_code == 303
    assert response.headers["Location"] == "/results/2/edit"
    assert fake.writes == []


@pytest.mark.parametrize("path", ["/results/2/edit", "/results/2/delete"])
def test_edits_and_deletes_from_another_site_are_refused(fake, web, path):
    data = {**OPENED, **SAME, "mark": "9.99"}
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
    fake.rows["Meets"][0]["fields"]["Name"] = "<b>M</b>"
    html = web.get("/results/2/edit").text
    assert "<s>" not in html and "<b>" not in html
    assert "&lt;s&gt;A&lt;/s&gt;" in html and "&lt;b&gt;M&lt;/b&gt;" in html


def test_only_raw_inputs_can_be_written(app):
    with app.app_context(), pytest.raises(ValueError, match="Grade"):
        current_data().update_result(2, {"Mark": "13.1", "Grade": "Grade 9"})


@pytest.mark.parametrize("stored", ["DNS", ""])
def test_a_stored_mark_that_is_not_valid_does_not_block_the_rest(fake, web, stored):
    row(fake, 2)["Mark"] = stored
    html = web.get("/results/2/edit").text
    assert f'<input id="mark" name="mark" value="{stored}" inputmode' in html  # not required
    sent = {**OPENED, **SAME, "was_mark": stored, "mark": stored}
    calls = logged(fake)
    response = web.post("/results/2/edit", data={**sent, "place": "2", "meet": "1"})
    assert response.status_code == 303
    assert calls == ["GET Meets/records", "PATCH Results/records"]
    assert row(fake, 2)["Place"] == 2 and row(fake, 2)["Mark"] == stored  # the mark is left alone
    # changing it is checked as ever
    response = web.post("/results/2/edit", data={**sent, "mark": "fast"})
    assert response.status_code == 422 and field_errors(response.text)[0][0] == "mark-error"
    if stored:
        assert web.post("/results/2/edit", data={**sent, "mark": ""}).status_code == 422


def test_the_visible_delete_button_is_the_one_disabled_while_sending(web):
    html = web.get("/results/2/edit").text
    form = re.search(r'<form class="delete-form" [^>]*hx-disabled-elt="([^"]*)"', html)[1]
    assert form == "find .delete-confirm, find .delete-cancel, find .delete-fold button"
    assert html.count('class="button secondary delete-tap"') == 1
    fold = re.search(r'<details class="delete-fold">(.*?)</details>', html, re.DOTALL)[1]
    assert '<button class="button danger" type="submit">Delete</button>' in fold


def test_a_forged_number_is_no_athlete_event_meet_or_result(fake, web):
    huge = "9" * 5000
    for field in ("athlete", "event", "meet"):
        response = edit(web, **{field: huge})
        assert response.status_code == 422
        assert field_errors(response.text)[0][0] == f"{field}-error"
    forged = {**OPENED, "was_athlete": huge}
    assert web.post("/results/2/edit", data={**forged, **SAME, "athlete": huge}).status_code == 422
    assert web.get(f"/results/{huge}/edit").status_code == 404
    assert web.post("/results/2/delete", data={"meet": huge, "athlete": huge}).status_code == 303
    assert web.get(f"/meets/2/add?athlete={huge}").status_code == 200
    assert fake.writes == [("POST", TABLE + "/data/delete")]


def test_a_result_with_no_mark_is_said_without_it(fake, web):
    row(fake, 2).update(Mark=None, Value=None, Place=0)
    assert notice(web.get("/meets/2?athlete=1&saved=2").text) == "Saved 100m."
    row(fake, 2).update(Place=3)
    assert notice(web.get("/meets/2?athlete=1&saved=2").text) == "Saved 100m, 3rd."


def test_what_a_delete_says_is_cut_when_it_is_sent(web):
    response = web.post("/results/2/delete", data={"meet": "2", "athlete": "1", "label": "x" * 500})
    assert response.headers["Location"].endswith("deleted=" + "x" * 60)
