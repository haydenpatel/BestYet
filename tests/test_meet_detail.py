import re

import pytest

from bestyet import meets
from bestyet.data import current_data


def test_a_meets_results_keep_grists_pb_flags_and_place(app, fake):
    with app.app_context():
        results = meets.results_of(2, current_data().results())
    assert [(r.athlete, r.event, r.mark, r.place, r.is_pb, r.is_new_pb) for r in results] == [
        ("Athlete A", "100m", "13.20", 1, True, True),
        ("Athlete A", "800m", "2:15.30", 3, True, True),
        ("Athlete B", "Discus", "23.10", 1, True, True),
        ("Athlete C", "Long Jump", "4.52", 3, True, False),  # ties an earlier PB
        ("Athlete C", "100m", "14.02", 4, True, True),
    ]
    # read, never worked out: flags Grist did not set stay unset
    for row in fake.rows["Results"]:
        row["fields"].update(IsPB=False, IsNewPB=["E", "ValueError"])
    with app.app_context():
        results = meets.results_of(2, current_data().results())
    assert not any(r.is_pb or r.is_new_pb for r in results)
    assert fake.writes == []


def test_other_meets_and_unknown_ids_are_left_out(app):
    with app.app_context():
        results = current_data().results()
    assert len(meets.results_of(1, results)) == 3
    assert meets.results_of(99, results) == []


def test_athletes_by_name_events_in_pb_order_and_bad_rows_hidden(app, fake):
    add = fake.rows["Results"].append
    base = {"Meet": 2, "Mark": "9.00", "Value": 9.0, "IsPB": False, "IsNewPB": False}
    add({"id": 50, "fields": {**base, "Athlete": 1, "Event": 0}})  # no event
    add({"id": 51, "fields": {**base, "Athlete": 0, "Event": 1}})  # no athlete
    add({"id": 52, "fields": {**base, "Athlete": 1, "Event": 1, "Value": ["E", "ValueError"]}})
    fake.rows["Athletes"][0]["fields"]["Name"] = "zed"  # by name, ignoring case
    with app.app_context():
        data = current_data()
        groups = meets.by_athlete(2, data.results(), data.events())
    assert [(name, [row.result.event for row in rows]) for name, rows in groups] == [
        ("Athlete B", ["Discus"]),
        ("Athlete C", ["100m", "Long Jump"]),
        ("zed", ["100m", "800m"]),
    ]


@pytest.mark.parametrize(
    ("place", "text"),
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (101, "101st"),
        (111, "111th"),
    ],
)
def test_ordinal(place, text):
    assert meets.ordinal(place) == text


PARTS = ("pb-event", 'badge[^"]*', "pb-mark", "pb-when")


def rows(html):
    """(athlete, event, badge, mark, place) per shown result, "" for a part left out."""
    cards = re.findall(
        r'<h2 class="category">([^<]*)</h2>\s*<ul class="card">(.*?)</ul>', html, re.DOTALL
    )
    out = []
    for athlete, card in cards:
        for li in re.findall(r"<li>(.*?)</li>", card, re.DOTALL):
            found = (re.search(rf'class="{part}">([^<]*)<', li) for part in PARTS)
            out.append((athlete, *(m[1].strip() if m else "" for m in found)))
    return out


def test_the_screen_shows_header_cards_badges_and_places(fake, web):
    fake.rows["Results"][6]["fields"]["Place"] = 0  # an empty Int: no place
    html = web.get("/meets/2").text
    assert "<title>Demo Meet 2 - BestYet</title>" in html
    assert "<h1>Demo Meet 2</h1>" in html
    assert '<p class="meet-detail">18 Apr · Demo Stadium</p>' in html
    assert (
        '<a class="back" href="/meets" hx-replace-url="true" data-up>'
        '<span aria-hidden="true">‹&nbsp;</span>Meets</a>'
    ) in html
    assert rows(html) == [
        ("Athlete A", "100m", "New PB", "13.20 s", "1st"),
        ("Athlete A", "800m", "New PB", "2:15.30", "3rd"),
        ("Athlete B", "Discus · 500g", "New PB", "23.10 m", "1st"),
        ("Athlete C", "100m", "New PB", "14.02 s", "4th"),
        ("Athlete C", "Long Jump", "PB", "4.52 m", ""),
    ]
    assert 'class="badge pb">PB' in html
    assert fake.writes == []


def test_the_meets_tab_is_marked_but_not_current_and_leads_up(web):
    html = web.get("/meets/2").text
    assert (
        '<a id="tab-meets" href="/meets" class="current" hx-replace-url="true" data-up>Meets</a>'
        in html
    )
    assert 'aria-current="page"' not in html


def test_without_scripting_up_is_a_plain_link_to_meets(web):
    """No inline handler: without app.js and htmx, the hx- and data- attributes do nothing."""
    html = web.get("/meets/2").text
    for link in re.findall(r"<a [^>]*data-up[^>]*>", html):
        assert 'href="/meets"' in link
        assert "onclick" not in link


@pytest.mark.parametrize("cell", [0, -1, None, ["E", "ValueError"]])
def test_a_place_below_1_is_left_out(fake, web, cell):
    fake.rows["Results"][0]["fields"]["Place"] = cell
    assert rows(web.get("/meets/1").text)[0] == ("Athlete A", "100m", "", "13.45 s", "")


def test_no_badge_without_grists_flags(web):
    assert [r[2] for r in rows(web.get("/meets/1").text)] == ["", "", "PB"]


def test_missing_date_and_location_are_left_out(fake, web):
    fake.rows["Meets"][1]["fields"].update(Location=None)
    assert '<p class="meet-detail">18 Apr</p>' in web.get("/meets/2").text
    fake.rows["Meets"][1]["fields"].update(Date=None)
    assert 'class="meet-detail"' not in web.get("/meets/2").text


def test_an_empty_meet(fake, web):
    fake.rows["Results"] = [r for r in fake.rows["Results"] if r["fields"]["Meet"] != 2]
    html = web.get("/meets/2").text
    assert "No results yet." in html
    assert 'class="card"' not in html


@pytest.mark.parametrize("path", ["/meets/99", "/meets/0", "/meets/abc"])
def test_an_unknown_meet_is_not_found(web, path):
    response = web.get(path)
    assert response.status_code == 404
    assert "That page does not exist." in response.text


def test_a_meet_with_a_blank_name_is_not_found(fake, web):
    fake.rows["Meets"][1]["fields"]["Name"] = "  "
    assert web.get("/meets/2").status_code == 404


def test_names_are_escaped(fake, web):
    fake.rows["Meets"][1]["fields"].update(Name="<b>M</b>", Location="<i>L</i>")
    fake.rows["Athletes"][0]["fields"]["Name"] = "<s>A</s>"
    html = web.get("/meets/2").text
    assert "<b>" not in html and "<i>" not in html and "<s>" not in html
    assert "<title>&lt;b&gt;M&lt;/b&gt; - BestYet</title>" in html
