import json
import re

import pytest
from fake_grist import KEY

from bestyet import result_form
from bestyet.data import Event, Result
from bestyet.grist import DEFAULT_TIMEOUT

RESULTS = "/api/docs/DOC_ID_HERE/tables/Results/records"


def added(fake):
    """The fields of the last result row, as the app sent them."""
    return fake.rows["Results"][-1]["fields"]


def groups(html):
    """The event picker as [(group, [event names])], and the selected option's name."""
    picker = re.search(r'<select id="event".*?</select>', html, re.DOTALL)[0]
    found = re.findall(r'<optgroup label="([^"]*)">(.*?)</optgroup>', picker, re.DOTALL)
    selected = re.findall(r"<option [^>]*\bselected\b[^>]*>([^<]*)</option>", picker)
    return [(label, re.findall(r">([^<]*)</option>", body)) for label, body in found], selected


def field_errors(html):
    return re.findall(r'<p class="field-error" id="([\w-]+)">([^<]*)</p>', html)


def test_the_meet_offers_athletes_and_no_form_until_one_is_chosen(fake, web):
    html = web.get("/meets/2").text
    assert '<h2 class="category" id="add-result">Add result</h2>' in html
    chips = re.findall(r'<a class="chip" id="athlete-\d+" href="([^"]*)"', html)
    assert chips == ["/meets/2?athlete=1", "/meets/2?athlete=2", "/meets/2?athlete=3"]
    assert "Choose an athlete." in html
    assert "<form" not in html
    assert fake.writes == []


def test_the_form_for_a_chosen_athlete_asks_no_meet(web):
    html = web.get("/meets/2?athlete=1").text
    assert (
        'id="athlete-1" href="/meets/2?athlete=1" data-athlete-id="1" aria-current="true"' in html
    )
    form = re.search(r"<form [^>]*>", html)[0]
    assert 'method="post" action="/meets/2?athlete=1"' in form
    assert re.findall(r'<(?:input|select) [^>]*name="(\w+)"', html) == ["event", "mark", "place"]
    assert re.search(r'<input id="mark" name="mark" value="" required inputmode="decimal"', html)
    assert '<p class="hint" id="mark-hint">Like 13.45, or m:ss.ss</p>' in html
    assert 'inputmode="numeric"' in html and "Place <span" in html
    assert ">Add result</button>" in html
    assert 'href="/meets" class="current" hx-replace-url="true" data-up>Meets</a>' in html


def test_events_are_grouped_by_category_after_the_athletes_recent_ones(web):
    found, selected = groups(web.get("/meets/2?athlete=1").text)
    assert found[0] == ("Recent", ["800m", "100m"])
    assert [label for label, _ in found] == [
        "Recent",
        "Sprints",
        "Middle distance",
        "Hurdles",
        "Jumps",
        "Throws",
    ]
    assert found[1] == ("Sprints", ["60m", "80m", "100m", "200m", "400m"])
    assert selected == ["Choose an event"]


def test_an_athlete_with_no_results_has_no_recent_group(fake, web):
    fake.rows["Results"] = []
    found, _ = groups(web.get("/meets/2?athlete=1").text)
    assert found[0][0] == "Sprints"


def event(id, name, category=None):
    return Event(id, name, "Time", category)


def result(id, athlete, event):
    return Result(id, athlete, "A", event, "E", 1, "M", "1", None, None, None, None, 1.0,
                  None, False, False, "None")  # fmt: skip


def test_recent_is_the_last_five_distinct_events_and_blank_categories_are_other():
    events = [event(i, f"{i}00m", "Sprints") for i in range(1, 8)] + [event(8, "Vortex")]
    results = [result(i, 1, e) for i, e in enumerate([1, 2, 3, 2, 4, 5, 6, 7, 99], 1)]
    results.append(result(20, 2, 1))  # another athlete's
    found = result_form.event_groups(events, ["Sprints"], results, 1)
    assert [(label, [e.id for e in group]) for label, group in found] == [
        ("Recent", [7, 6, 5, 4, 2]),
        ("Sprints", [1, 2, 3, 4, 5, 6, 7]),
        ("Other", [8]),
    ]


def test_adding_sends_raw_inputs_with_athlete_event_and_meet_together(fake, web):
    response = web.post("/meets/2?athlete=1", data={"event": "4", "mark": " 27.9s ", "place": "2"})
    assert response.status_code == 303
    assert response.headers["Location"] == "/meets/2?athlete=1&added=9"
    assert fake.writes == [("POST", RESULTS)]
    assert added(fake) == {"Athlete": 1, "Event": 4, "Meet": 2, "Mark": "27.9", "Place": 2}


def test_only_what_the_check_needs_is_read_before_saving(fake, web):
    calls = []
    handle = fake.transport.handler

    def logged(request):
        calls.append(f"{request.method} {request.url.path.rsplit('/', 2)[-2]}")
        return handle(request)

    fake.transport.handler = logged
    web.post("/meets/2?athlete=1", data={"event": "4", "mark": "27.9"})
    assert calls == ["GET Meets", "GET Athletes", "GET Events", "POST Results"]


def test_a_place_is_optional(fake, web):
    response = web.post("/meets/2?athlete=1", data={"event": "4", "mark": "2:15.3", "place": ""})
    assert response.status_code == 303
    assert added(fake) == {"Athlete": 1, "Event": 4, "Meet": 2, "Mark": "2:15.3"}


def test_after_saving_the_athlete_is_kept_and_the_result_confirmed(fake, web):
    web.post("/meets/2?athlete=3", data={"event": "15", "mark": "20.5", "place": "1"})
    # what Grist computes
    added(fake).update(Value=20.5, IsPB=True, IsNewPB=False, Implement="500g")
    html = web.get("/meets/2?athlete=3&added=9").text
    assert '<p class="added" role="status">Added Discus: 20.50 m, 1st.</p>' in html
    assert (
        'id="athlete-3" href="/meets/2?athlete=3" data-athlete-id="3" aria-current="true"' in html
    )
    assert re.search(r'<input id="mark" name="mark" value=""', html)
    assert groups(html)[0][0] == ("Recent", ["Discus", "100m", "Long Jump"])
    assert "Discus · 500g" in html


def test_a_confirmation_needs_the_athletes_result_in_this_meet(fake, web):
    assert 'class="added"' not in web.get("/meets/2?athlete=2&added=3").text  # Athlete A's
    assert 'class="added"' not in web.get("/meets/1?athlete=1&added=2").text  # another meet's
    assert 'class="added"' not in web.get("/meets/2?added=2").text  # nobody chosen
    assert 'class="added"' in web.get("/meets/2?athlete=1&added=2").text


@pytest.mark.parametrize(
    ("sent", "errors"),
    [
        ({"event": "", "mark": "13.1"}, [("event-error", "Choose an event.")]),
        ({"event": "99", "mark": "13.1"}, [("event-error", "Choose an event.")]),
        ({"event": "x", "mark": "13.1"}, [("event-error", "Choose an event.")]),
        (
            {"event": "3", "mark": "13.1.2"},
            [("mark-error", "Not a valid mark. Use a number like 2.98, or minutes like 2:15.30.")],
        ),
        (
            {"event": "3", "mark": ""},
            [("mark-error", "Enter a mark, for example 2.98 or 2:15.30.")],
        ),
        (
            {"event": "3", "mark": "2:75.00"},
            [("mark-error", "Seconds must be below 60 in m:ss format, for example 2:15.30.")],
        ),
        (
            {"event": "3", "mark": "13.1", "place": "0"},
            [("place-error", "Enter a place as a whole number, like 3.")],
        ),
        (
            {"event": "3", "mark": "13.1", "place": "2nd"},
            [("place-error", "Enter a place as a whole number, like 3.")],
        ),
    ],
)
def test_bad_input_is_shown_inline_and_nothing_is_sent(fake, web, sent, errors):
    response = web.post("/meets/2?athlete=1", data=sent)
    assert response.status_code == 422
    assert field_errors(response.text) == errors
    assert response.text.count("autofocus") == 1
    assert f'value="{sent["mark"]}"' in response.text  # kept as typed
    assert fake.writes == []


def test_the_chosen_event_is_kept_once(web):
    html = web.post("/meets/2?athlete=1", data={"event": "3", "mark": "x"}).text
    assert groups(html)[1] == ["100m"]  # in Recent, not again under Sprints


def test_more_than_two_decimals_warns_then_saves_when_sent_again(fake, web):
    sent = {"event": "3", "mark": "13.456", "place": ""}
    response = web.post("/meets/2?athlete=1", data=sent)
    assert response.status_code == 422
    assert field_errors(response.text) == [
        (
            "mark-warning",
            "More than two decimals; check the mark is correct. Add it again to keep it.",
        )
    ]
    assert '<input type="hidden" name="confirmed" value="13.456">' in response.text
    assert fake.writes == []
    # another mark is warned about again
    response = web.post(
        "/meets/2?athlete=1", data={**sent, "mark": "13.457", "confirmed": "13.456"}
    )
    assert response.status_code == 422
    assert fake.writes == []
    # a warned mark stays confirmed while another field is put right
    response = web.post("/meets/2?athlete=1", data={**sent, "place": "x", "confirmed": "13.456"})
    assert '<input type="hidden" name="confirmed" value="13.456">' in response.text
    response = web.post("/meets/2?athlete=1", data={**sent, "confirmed": "13.456"})
    assert response.status_code == 303
    assert added(fake)["Mark"] == "13.456"


@pytest.mark.parametrize("query", ["", "?athlete=99", "?athlete=x"])
def test_without_an_athlete_nothing_is_sent(fake, web, query):
    response = web.post(f"/meets/2{query}", data={"event": "3", "mark": "13.1"})
    assert response.status_code == 422
    assert '<p class="problem" role="alert">Choose an athlete.</p>' in response.text
    assert response.text.count("Choose an athlete.") == 1
    assert fake.writes == []


def test_an_unknown_meet_takes_no_result(fake, web):
    assert web.post("/meets/99?athlete=1", data={"event": "3", "mark": "13.1"}).status_code == 404
    assert fake.writes == []


def test_a_failed_save_keeps_the_form_and_says_so_readably(fake, web):
    fake.fail_on = "POST " + RESULTS
    response = web.post("/meets/2?athlete=1", data={"event": "3", "mark": "13.10", "place": "4"})
    assert response.status_code == 502
    assert (
        '<p class="problem" role="alert">Grist reported a server error (HTTP 500). '
        "Try again in a moment.</p>" in response.text
    )
    assert 'value="13.10"' in response.text and 'value="4"' in response.text
    assert groups(response.text)[1] == ["100m"]
    assert "boom" not in response.text and KEY not in response.text


def test_a_failed_read_shows_the_error_page(fake, web):
    fake.fail_on = "GET " + RESULTS.replace("Results", "Events")
    response = web.post("/meets/2?athlete=1", data={"event": "3", "mark": "13.10"})
    assert response.status_code == 502
    assert "Grist reported a server error (HTTP 500)." in response.text
    assert fake.writes == []


def test_results_from_another_site_are_refused(fake, web):
    sent = {"event": "3", "mark": "13.1"}
    response = web.post("/meets/2?athlete=1", data=sent, headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    assert fake.writes == []


def test_the_form_works_without_scripting_and_waits_longer_than_grist(web):
    form = re.search(r"<form ([^>]*)>", web.get("/meets/2?athlete=1").text)[1]
    assert 'hx-replace-url="true"' in form
    assert 'hx-disabled-elt="find button"' in form
    timeout = json.loads(re.search(r"hx-request='([^']*)'", form)[1])["timeout"]
    assert timeout > DEFAULT_TIMEOUT * 1000


def test_no_athletes(fake, web):
    fake.rows["Athletes"] = []
    html = web.get("/meets/2").text
    assert "No athletes yet. Add them in Grist." in html
    assert "data-athlete-chips" not in html


def test_names_are_escaped(fake, web):
    fake.rows["Events"][2]["fields"]["Name"] = "<b>E</b>"
    html = web.get("/meets/2?athlete=1").text
    assert "<b>" not in html and "&lt;b&gt;E&lt;/b&gt;" in html
