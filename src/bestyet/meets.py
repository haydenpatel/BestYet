"""Meets: the order the Meets screen lists them in, and the results of one meet.

Newest first by date, so a future meet is at the top. Meets with no date go last. Meets with the
same date, or none, are listed most recently added (highest row id) first.
"""

from collections.abc import Iterable
from datetime import date

from bestyet.data import Meet, Result


def newest_first(meets: Iterable[Meet]) -> list[Meet]:
    return sorted(meets, key=lambda m: (m.date or date.min, m.id), reverse=True)


def results_of(meet_id: int, results: Iterable[Result]) -> list[Result]:
    """The meet's results as Grist holds them (`IsPB` and `IsNewPB` included), in row order."""
    return [r for r in results if r.meet_id == meet_id]
