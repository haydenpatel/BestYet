"""The order the Meets screen lists meets in.

Newest first by date, so a future meet is at the top. Meets with no date go last. Meets with the
same date, or none, are listed most recently added (highest row id) first.
"""

from collections.abc import Iterable
from datetime import date

from bestyet.data import Meet


def newest_first(meets: Iterable[Meet]) -> list[Meet]:
    return sorted(meets, key=lambda m: (m.date or date.min, m.id), reverse=True)
