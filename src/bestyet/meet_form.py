"""The New meet and Edit meet form: what it shows, and checking what was sent.

Name and date are required; location is optional. Text is trimmed, and runs of spaces inside a
name become one. A meet with the same name (ignoring case and spacing) and date as another meet is
refused; the same name on another date is allowed.
"""

import datetime
from collections.abc import Iterable
from dataclasses import dataclass, field

from bestyet import dates, meets
from bestyet.data import Meet

NO_NAME = "Enter a name."
NO_DATE = "Enter a date."


def _spaced(text: str) -> str:
    """Trimmed, with each run of spaces inside it made one space."""
    return " ".join(text.split())


def _key(text: str) -> str:
    """What two names are compared by: case and spacing do not count."""
    return _spaced(text).casefold()


@dataclass
class MeetForm:
    name: str = ""
    date: str = ""  # as the date input holds it: YYYY-MM-DD, or anything sent
    location: str = ""
    errors: dict[str, str] = field(default_factory=dict)  # field -> message
    duplicate: Meet | None = None  # the meet a refused name and date already belong to

    @classmethod
    def of(cls, meet: Meet) -> "MeetForm":
        return cls(meet.name, meet.date and dates.format_iso(meet.date) or "", meet.location or "")

    @classmethod
    def sent(cls, form) -> "MeetForm":
        name, day, location = (
            str(form.get(key, "")).strip() for key in ("name", "date", "location")
        )
        return cls(_spaced(name), day, location)

    def check(self, meets: Iterable[Meet], editing: int | None = None) -> datetime.date | None:
        """The date to store, or None with `errors` (or `duplicate`) set."""
        if not self.name:
            self.errors["name"] = NO_NAME
        day = dates.parse_iso(self.date)
        if day is None:
            self.errors["date"] = NO_DATE
        if self.errors:
            return None
        wanted = _key(self.name)
        self.duplicate = next(
            (m for m in meets if m.id != editing and m.date == day and _key(m.name) == wanted),
            None,
        )
        return None if self.duplicate else day


def new(today: datetime.date) -> MeetForm:
    """An empty form for today."""
    return MeetForm(date=dates.format_iso(today))


def locations(all_meets: Iterable[Meet]) -> list[str]:
    """Past locations to suggest: each once (case does not count), in the Meets order.

    Meets with no name are not listed, but their locations count: pass them in too.
    """
    seen: dict[str, str] = {}
    for m in meets.newest_first(all_meets):
        if m.location and (text := m.location.strip()):
            seen.setdefault(text.casefold(), text)
    return list(seen.values())
