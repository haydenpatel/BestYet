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
