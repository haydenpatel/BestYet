"""Run the Grist formulas that pick PB details against stand-in records.

Grist evaluates the real formulas; this checks their logic, with `$name` read from a record
and `Results` standing in for the Results table.
"""

import re
from datetime import date, timedelta
from types import SimpleNamespace as NS

import pytest

from bestyet import schema


class Table:
    def __init__(self, rows):
        self.all = rows

    def lookupRecords(self, **match):
        return [r for r in self.all if all(getattr(r, k) == v for k, v in match.items())]


def result(date, value=10.0, meet=None, athlete=1, event=1, implement=""):
    return NS(Date=date, Value=value, Meet=meet, Athlete=athlete, Event=event, Implement=implement)


class InvalidTypedValue(ValueError):
    """What Grist raises when a formula reads a typed cell that holds something else."""


class Text(str):
    """Text typed into a cell of another type (a Date cell, say)."""


class Record:
    def __init__(self, cells):
        self._cells = cells

    def __getattr__(self, name):
        value = self._cells[name]
        if isinstance(value, Text):
            raise InvalidTypedValue(value)
        return value


def run(formula, env=None, **names):
    """Evaluate a formula body with `$x` read from a record holding names[x]."""
    body = re.sub(r"\$(\w+)", r"record.\1", formula)
    code = "def f():\n" + "".join(f"  {line}\n" for line in body.splitlines())
    scope = {**(env or {}), "record": Record(names)}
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


TODAY = date(2026, 12, 6)  # invented "today"
GRIST = {"TODAY": lambda: TODAY}  # Grist's TODAY() returns a date


def label(day, name="Club night", end=schema.DEFAULT_LABEL_KEY_END):
    """The Label of a meet on `day` (None: undated; Text: typed into the cell), keyed from `end`."""
    return run(schema.label_formula(end), GRIST, Name=name, Date=day)


def test_meet_label_is_a_key_the_name_and_the_date():
    assert label(TODAY) == "[KLC] Club night · 6 Dec"
    assert label(date(2026, 11, 19)) == "[KLT] Club night · 19 Nov"


def test_meet_label_shows_the_year_when_not_this_year():
    assert label(date(2025, 11, 19)) == "[KVY] Club night · 19 Nov 2025"
    assert label(date(2027, 1, 9)).endswith(" · 9 Jan 2027")


def test_meet_label_keys_sort_newest_first():
    days = [TODAY - timedelta(days=n) for n in (-400, 0, 1, 35, 36, 400, 1296)]
    keys = [label(d) for d in days]
    assert keys == sorted(keys)
    assert max(keys) < label(None)


def test_meet_label_key_counts_back_from_the_end_date():
    end = date(2030, 1, 1)
    assert label(end, end=end).startswith("[000] ")
    assert label(end - timedelta(days=1), end=end).startswith("[001] ")
    assert label(end - timedelta(days=36), end=end).startswith("[010] ")
    assert f"{end.toordinal()} - $Date.toordinal()" in schema.label_formula(end)
    assert "days to 2030-01-01" in schema.label_formula(end)
    assert "{" not in schema.label_formula(end)


def test_meet_label_key_outside_its_range_stays_three_characters():
    end = date(2030, 1, 1)
    assert label(end + timedelta(days=5), end=end).startswith("[000] ")  # after the end date
    oldest = end - timedelta(days=36**3 - 2)
    assert label(oldest, end=end).startswith("[ZZY] ")
    assert label(oldest - timedelta(days=9000), end=end).startswith("[ZZY] ")


def test_meet_label_without_a_date_sorts_last():
    assert label(None) == "[ZZZ] Club night"


@pytest.mark.parametrize("typed", ["soon", "2026-13-45"])
def test_meet_label_treats_text_in_the_date_cell_as_undated(typed):
    assert label(Text(typed)) == "[ZZZ] Club night"
