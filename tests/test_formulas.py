"""Run the Grist formulas that pick PB details against stand-in records.

Grist evaluates the real formulas; this checks their logic, with `$name` read from a record
and `Results` standing in for the Results table.
"""

import re
from datetime import date, timedelta
from types import SimpleNamespace as NS

from bestyet import schema


class Table:
    def __init__(self, rows):
        self.all = rows

    def lookupRecords(self, **match):
        return [r for r in self.all if all(getattr(r, k) == v for k, v in match.items())]


def result(date, value=10.0, meet=None, athlete=1, event=1, implement=""):
    return NS(Date=date, Value=value, Meet=meet, Athlete=athlete, Event=event, Implement=implement)


def run(formula, env=None, **names):
    """Evaluate a formula body with `$x` bound to names[x]."""
    body = re.sub(r"\$(\w+)", r"S_\1", formula)
    code = "def f():\n" + "".join(f"  {line}\n" for line in body.splitlines())
    scope = {**(env or {}), **{"S_" + k: v for k, v in names.items()}}
    exec(code, scope)  # noqa: S102 (our own formulas)
    return scope["f"]()


def is_new_pb(this, results, is_pb=True):
    return run(
        schema.IS_NEW_PB_FORMULA,
        IsPB=is_pb,
        Date=this.Date,
        Athlete=this.Athlete,
        Event=this.Event,
        Implement=this.Implement,
        Value=this.Value,
        env={"Results": Table(results)},
    )


def best_meet(group, best):
    return run(schema.BEST_MEET_FORMULA, Best=best, group=group)


def test_an_empty_later_meet_does_not_hide_the_new_pb():
    # Results.Date comes from the meet, so a meet with no results never appears in Results.all.
    old, new = result(100), result(200, value=9.0)
    assert is_new_pb(new, [old, new]) is True
    assert is_new_pb(old, [old, new], is_pb=False) is False


def test_a_result_that_only_ties_an_earlier_pb_is_not_new():
    first, tie = result(100), result(200)
    assert is_new_pb(first, [first, tie]) is False  # not the latest meet
    assert is_new_pb(tie, [first, tie]) is False  # latest meet, but the PB was earlier


def test_a_tie_within_the_latest_meet_date_counts():
    a, b = result(200), result(200)
    assert is_new_pb(a, [a, b]) and is_new_pb(b, [a, b])


def test_best_meet_is_the_earliest_tied_result():
    later, earlier = result(200, meet="M2"), result(100, meet="M1")
    assert best_meet([later, earlier], 10.0) == "M1"


def test_best_meet_keeps_a_best_result_in_an_undated_meet():
    undated, worse = result(None, value=9.0, meet="M0"), result(100, value=12.0, meet="M1")
    assert best_meet([worse, undated], 9.0) == "M0"
    assert best_meet([], None) is None


def label(day, *others, name="Club night"):
    """The Label of a meet on `day` (None: undated), with meets on the `others` days too."""
    meets = Table([NS(Date=d) for d in (day, *others)])
    return run(schema.LABEL_FORMULA, {"Meets": meets}, Name=name, Date=day)


def test_meet_label_is_a_key_the_name_and_the_date():
    assert label(date(2026, 11, 19)) == "[000] Club night · 19 Nov"
    assert label(date(2026, 11, 18), date(2026, 11, 19)) == "[001] Club night · 18 Nov"
    assert label(date(2026, 9, 1), None, date(2026, 11, 19)) == "[027] Club night · 1 Sep"


def test_meet_label_shows_the_year_when_not_the_newest_meets_year():
    assert label(date(2025, 11, 19), date(2026, 1, 9)) == "[01F] Club night · 19 Nov 2025"
    assert label(date(2026, 1, 9), date(2025, 11, 19)) == "[000] Club night · 9 Jan"


def test_meet_label_keys_sort_newest_first():
    days = [date(2026, 11, 19) - timedelta(days=n) for n in (0, 1, 35, 36, 400, 1295, 1296)]
    keys = [label(d, *days) for d in days]
    assert keys == sorted(keys)
    assert [k[:5] for k in keys] == ["[000]", "[001]", "[00Z]", "[010]", "[0B4]", "[0ZZ]", "[100]"]
    assert max(keys) < label(None, *days)


def test_meet_label_key_stops_short_of_the_undated_key():
    assert label(date(1800, 1, 1), date(2026, 11, 19)).startswith("[ZZY] ")


def test_meet_label_without_a_date_sorts_last():
    assert label(None, date(2026, 11, 19)) == "[ZZZ] Club night"
    assert label(None) == "[ZZZ] Club night"
