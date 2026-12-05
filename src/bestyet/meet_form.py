"""The New meet and Edit meet form: what it shows, and checking what was sent.

Name and date are required; location is optional. Text is trimmed. A meet with the same name
(ignoring case) and date as another meet is refused; the same name on another date is allowed.
"""

import datetime
from collections.abc import Iterable
from dataclasses import dataclass, field

from bestyet import dates
from bestyet.data import Meet

NO_NAME = "Enter a name."
NO_DATE = "Enter a date."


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
        return cls(*(str(form.get(key, "")).strip() for key in ("name", "date", "location")))

    def check(self, meets: Iterable[Meet], editing: int | None = None) -> datetime.date | None:
        """The date to store, or None with `errors` (or `duplicate`) set."""
        if not self.name:
            self.errors["name"] = NO_NAME
        day = dates.parse_iso(self.date)
        if day is None:
            self.errors["date"] = NO_DATE
        if self.errors:
            return None
        wanted = self.name.casefold()
        self.duplicate = next(
            (m for m in meets if m.id != editing and m.date == day and m.name.casefold() == wanted),
            None,
        )
        return None if self.duplicate else day


def new(meets: Iterable[Meet], today: datetime.date) -> MeetForm:
    """An empty form for today, with the location of the most recently added meet that has one."""
    latest = max((m for m in meets if m.location), key=lambda m: m.id, default=None)
    return MeetForm(date=dates.format_iso(today), location=latest.location if latest else "")
