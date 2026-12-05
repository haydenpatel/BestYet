"""Meets: the order the Meets screen lists them in, and one meet's results by athlete.

Newest first by date, so a future meet is at the top. Meets with no date go last. Meets with the
same date, or none, are listed most recently added (highest row id) first.

A meet's results are grouped by athlete, athletes by name. Within an athlete, events in the
Personal Bests order, then by implement. `IsPB` and `IsNewPB` are read as Grist computed them. A
result with no athlete, no event or no value (a mark Grist could not read) is left out.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from bestyet.data import Event, Meet, Result
from bestyet.pbs import event_order


@dataclass(frozen=True)
class ResultRow:
    result: Result
    kind: str | None  # the event's Kind: "Time" or "Distance"


def newest_first(meets: Iterable[Meet]) -> list[Meet]:
    return sorted(meets, key=lambda m: (m.date or date.min, m.id), reverse=True)


def results_of(meet_id: int, results: Iterable[Result]) -> list[Result]:
    """The meet's results as Grist holds them (`IsPB` and `IsNewPB` included), in row order."""
    return [r for r in results if r.meet_id == meet_id]


def by_athlete(
    meet_id: int, results: Iterable[Result], events: Iterable[Event]
) -> list[tuple[str, list[ResultRow]]]:
    """The meet's shown results as (athlete name, rows), both in display order."""
    kinds = {e.id: e.kind for e in events}
    groups: dict[int, list[Result]] = {}
    for r in results_of(meet_id, results):
        if r.athlete and r.event and r.value is not None:
            groups.setdefault(r.athlete_id, []).append(r)

    def row_order(r: Result):
        return event_order(r.event, r.event_id), r.implement or "", r.id

    return [
        (
            rows[0].athlete,
            [ResultRow(r, kinds.get(r.event_id)) for r in sorted(rows, key=row_order)],
        )
        for _, rows in sorted(groups.items(), key=lambda g: (g[1][0].athlete.casefold(), g[0]))
    ]


def ordinal(place: int) -> str:
    """1st, 2nd, 3rd, 4th, 11th, 21st."""
    if place % 100 in (11, 12, 13):
        return f"{place}th"
    return f"{place}" + {1: "st", 2: "nd", 3: "rd"}.get(place % 10, "th")
