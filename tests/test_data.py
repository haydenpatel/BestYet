from datetime import date

import pytest
from fake_grist import BASE, DOC, KEY

from bestyet import schema
from bestyet.config import Secret
from bestyet.data import Data, current_data
from bestyet.grist import GristClient


@pytest.fixture
def data(app):
    with app.app_context():
        yield current_data()


def test_a_route_reads_demo_data_with_no_network(app):
    @app.get("/names")
    def names():
        return ",".join(a.name for a in current_data().athletes())

    assert app.test_client().get("/names").text == "Athlete A,Athlete B,Athlete C"


def test_athletes(data):
    assert [(a.name, a.grade, a.division) for a in data.athletes()] == [
        ("Athlete A", "Grade 8", "Girls"),
        ("Athlete B", "Grade 9", "Boys"),
        ("Athlete C", "Grade 9", "Girls"),
    ]


def test_meets_have_dates(data):
    assert [(m.name, m.date, m.location) for m in data.meets()] == [
        ("Demo Meet 1", date(2026, 3, 7), "Demo Field"),
        ("Demo Meet 2", date(2026, 4, 18), "Demo Stadium"),
    ]


def test_meets_carry_grists_result_count(fake, data):
    assert [(m.name, m.result_count) for m in data.meets()] == [
        ("Demo Meet 1", 3),
        ("Demo Meet 2", 5),
    ]
    fake.rows["Meets"][0]["fields"]["ResultCount"] = ["E", "ValueError"]  # an error cell
    assert data.meets()[0].result_count == 0


def test_meet_result_counts_are_never_worked_out_from_the_results(fake, data):
    fake.rows["Meets"][0]["fields"]["ResultCount"] = 41  # not how many Results rows point at it
    assert data.meets()[0].result_count == 41


def test_events_have_a_category(fake, data):
    fake.rows["Events"][1]["fields"]["Category"] = None  # an empty cell
    events = data.events()
    assert len(events) == len(schema.EXAMPLE_EVENTS)
    name, kind, category = schema.EXAMPLE_EVENTS[0]
    assert (events[0].name, events[0].kind, events[0].category) == (name, kind, category)
    assert events[1].category is None


def test_results_resolve_names_and_keep_grist_computed_cells(data):
    results = data.results()
    assert len(results) == len(schema.DEMO_RESULTS)
    first = results[0]
    assert (first.athlete, first.event, first.meet) == ("Athlete A", "100m", "Demo Meet 1")
    assert (first.mark, first.place, first.value) == ("13.45", 2, 13.45)
    assert (first.grade, first.division, first.date) == ("Grade 8", "Girls", date(2026, 3, 7))
    assert first.is_pb is False
    assert results[1].is_pb is True  # 13.20 beats 13.45
    discus = next(r for r in results if r.event == "Discus" and r.is_pb)
    assert (discus.athlete, discus.implement, discus.value) == ("Athlete B", "500g", 23.10)


def test_results_tolerate_empty_and_error_cells(fake, data):
    fake.rows["Results"].append(
        {
            "id": 99,
            "fields": {
                "Athlete": 0,  # an empty Ref
                "Event": 999,  # a Ref to a row that is gone
                "Meet": ["E", "ValueError"],  # a Grist error cell
                "Mark": "",
                "Value": ["E", "ValueError"],
                "Date": None,
                "IsPB": None,
            },
        }
    )
    last = data.results()[-1]
    assert (last.athlete, last.athlete_id, last.event, last.meet, last.meet_id) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert (last.mark, last.value, last.date, last.is_pb) == (None, None, None, False)
    assert last.is_new_pb is False


def test_new_pb_is_read_as_grist_computed_it(data):
    new = {(r.athlete, r.event, r.meet) for r in data.results() if r.is_new_pb}
    assert new == {
        ("Athlete A", "100m", "Demo Meet 2"),
        ("Athlete B", "Discus", "Demo Meet 2"),
        ("Athlete A", "800m", "Demo Meet 2"),  # a first result is a PB
        ("Athlete C", "100m", "Demo Meet 2"),
    }
    assert all(r.is_pb for r in data.results() if r.is_new_pb)
    # Athlete C's Long Jump only ties the earlier PB, so it is not new.
    assert not any(r.is_new_pb for r in data.results() if r.event == "Long Jump")


def test_personal_bests_come_from_the_summary_table(data):
    bests = {(p.athlete, p.event, p.implement): p for p in data.personal_bests()}
    assert len(bests) == 5
    sprint = bests[("Athlete A", "100m", None)]
    assert (sprint.count, sprint.best) == (2, 13.20)
    assert bests[("Athlete B", "Discus", "500g")].best == 23.10


def test_personal_bests_carry_the_date_and_meet_of_the_best_result(fake, data):
    bests = {(p.athlete, p.event): p for p in data.personal_bests()}
    sprint = bests[("Athlete A", "100m")]
    assert (sprint.best_meet, sprint.best_date) == ("Demo Meet 2", date(2026, 4, 18))
    assert sprint.best_meet_id == 2
    tied = bests[("Athlete C", "Long Jump")]  # same mark twice: the earliest result
    assert (tied.best_meet, tied.best_date) == ("Demo Meet 1", date(2026, 3, 7))
    summary = fake.rows[schema.SUMMARY.id][0]["fields"]
    summary.update(BestMeet=0, BestDate=["E", "ValueError"])  # an empty Ref, an error cell
    first = data.personal_bests()[0]
    assert (first.best_meet, first.best_meet_id, first.best_date) == (None, None, None)


def test_the_layer_never_writes(fake, data):
    data.athletes(), data.events(), data.meets(), data.results(), data.personal_bests()
    assert fake.writes == []


def test_data_can_be_built_from_a_client_alone(fake):
    client = GristClient(BASE, DOC, Secret(KEY), transport=fake.transport)
    assert len(Data(client).athletes()) == 3


def test_names_are_current_when_a_row_is_renamed(fake, data):
    assert data.results()[0].athlete == "Athlete A"
    fake.rows["Athletes"][0]["fields"]["Name"] = "Athlete Z"
    assert data.results()[0].athlete == "Athlete Z"
    assert {p.athlete for p in data.personal_bests()} >= {"Athlete Z"}


def test_names_are_trimmed_as_lookups_trims_them(fake, data):
    fake.rows["Athletes"][0]["fields"]["Name"] = " Athlete A "
    fake.rows["Athletes"][1]["fields"]["Name"] = "   "
    assert [a.name for a in data.athletes()] == ["Athlete A", "Athlete C"]
    assert data.results()[0].athlete == "Athlete A"
