import re
from datetime import date

import pytest

from bestyet import dates

EMPTY = "No meets yet. Add one with + New."


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(dates, "today", lambda tz: date(2026, 12, 1))


def meet(row_id, name, day=None, location=None, count=0):
    return {
        "id": row_id,
        "fields": {
            "Name": name,
            "Date": day and dates.to_grist(date.fromisoformat(day)),
            "Location": location,
            "ResultCount": count,
        },
    }


def rows(web):
    """The listed meets as (name, count, detail line), "" for a part that is left out."""
    html = web.get("/meets").text
    found = []
    for row in re.findall(r"<li>(.*?)</li>", html, re.DOTALL):
        parts = (
            re.search(rf'class="meet-{part}">([^<]*)<', row) for part in ("name", "count", "detail")
        )
        found.append(tuple(m[1] if m else "" for m in parts))
    return found


def test_demo_meets_newest_first_with_grists_counts(web):
    assert rows(web) == [
        ("Demo Meet 2", "5 results", "18 Apr · Demo Stadium"),
        ("Demo Meet 1", "3 results", "7 Mar · Demo Field"),
    ]


def test_order_dates_ties_future_and_undated(fake, web):
    fake.rows["Meets"] = [
        meet(1, "Undated older"),
        meet(2, "Last year", "2025-12-06"),
        meet(3, "Same day, added first", "2026-10-10"),
        meet(4, "Future", "2027-02-13"),
        meet(5, "Same day, added later", "2026-10-10"),
        meet(6, "Undated newer"),
    ]
    assert [(name, detail) for name, _, detail in rows(web)] == [
        ("Future", "13 Feb 2027"),
        ("Same day, added later", "10 Oct"),
        ("Same day, added first", "10 Oct"),
        ("Last year", "6 Dec 2025"),
        ("Undated newer", ""),
        ("Undated older", ""),
    ]


@pytest.mark.parametrize(
    ("cell", "shown"),
    [
        (0, "No results"),
        (1, "1 result"),
        (124, "124 results"),
        (None, ""),
        (["E", "ValueError"], ""),
    ],
)
def test_count_wording(fake, web, cell, shown):
    fake.rows["Meets"] = [meet(1, "Invented Meet", count=cell)]
    assert rows(web) == [("Invented Meet", shown, "")]


def test_missing_parts_are_left_out(fake, web):
    fake.rows["Meets"] = [meet(1, "No place", "2026-05-02"), meet(2, "No date", location="Oval")]
    assert [detail for _, _, detail in rows(web)] == ["2 May", "Oval"]


def test_a_blank_name_is_hidden(fake, web):
    fake.rows["Meets"] = [meet(1, "  ", "2026-05-02")]
    assert rows(web) == []
    assert EMPTY in web.get("/meets").text


def test_no_meets(fake, web):
    fake.rows["Meets"] = []
    html = web.get("/meets").text
    assert EMPTY in html
    assert 'class="card"' not in html


def test_one_flat_card_of_rows_that_open_the_meet_with_no_switcher(web):
    html = web.get("/meets").text
    main = html[html.index("<main>") : html.index("</main>")]
    assert main.count('class="card"') == 1
    assert re.findall(r'<li><a class="row-link" href="([^"]*)"', main) == ["/meets/2", "/meets/1"]
    assert "data-athlete-chips" not in html


def test_a_row_is_named_by_the_meet_and_described_by_the_rest(fake, web):
    fake.rows["Meets"] = [
        meet(1, "Open Day", "2026-05-02", "Field", count=3),
        meet(2, "Bare", count=None),
    ]
    html = web.get("/meets").text
    links = dict(re.findall(r'<a class="row-link" href="/meets/(\d+)"([^>]*)>', html))
    assert links == {
        "1": ' aria-labelledby="meet-1-name" aria-describedby="meet-1-count meet-1-detail"',
        "2": ' aria-labelledby="meet-2-name"',
    }
    assert '<span id="meet-1-name" class="meet-name">Open Day</span>' in html
    assert '<span id="meet-1-count" class="meet-count">3 results</span>' in html
    assert '<div id="meet-1-detail" class="meet-detail">2 May · Field</div>' in html


def test_names_and_locations_are_escaped(fake, web):
    fake.rows["Meets"] = [meet(1, "<b>Meet</b>", location="<i>Field</i>")]
    html = web.get("/meets").text
    assert "<b>" not in html and "<i>" not in html
    assert "&lt;b&gt;Meet" in html and "&lt;i&gt;Field" in html


def test_the_page_is_titled_and_its_tab_marked(web):
    html = web.get("/meets").text
    assert "<title>Meets - BestYet</title>" in html
    assert (
        '<h1>Meets</h1>\n        <a class="button small" href="/meets/new" aria-label="New meet">'
        "+ New</a>" in html
    )
    tabs = re.findall(r'<a id="tab-\w+" href="([^"]*)"([^>]*)>([^<]*)</a>', html)
    assert tabs == [
        ("/", ' aria-label="Personal Bests"', "PBs"),
        ("/meets", ' aria-current="page"', "Meets"),
    ]
    home = web.get("/").text
    assert 'href="/" aria-current="page" aria-label="Personal Bests">PBs</a>' in home
    assert 'href="/meets">Meets</a>' in home


def test_the_screen_never_writes(fake, web):
    web.get("/meets")
    assert fake.writes == []
