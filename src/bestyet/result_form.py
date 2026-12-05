"""The Add result and Edit result forms: the event picker, and checking what was sent.

Adding, the meet comes from the page and the athlete from the chips, so the form asks for the
event, the mark and an optional place. Editing also asks for the athlete and the meet, and sends
only what was changed. A mark is checked as `marks.parse_mark` says; one with more than two
decimals is only saved once it is sent again unchanged after the warning.

The picker groups events by category, in the Personal Bests order, after a "Recent" group: the
athlete's last few events, most recently entered first.
"""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from bestyet import marks
from bestyet.data import Athlete, Event, Meet, Result
from bestyet.pbs import OTHER, category_order, event_order

RECENT = "Recent"
RECENT_COUNT = 5
NO_ATHLETE = "Choose an athlete."
NO_EVENT = "Choose an event."
NO_MEET = "Choose a meet."
BAD_PLACE = "Enter a place as a whole number, like 3."
_PLACE = re.compile(r"[0-9]{1,4}")
_ID = re.compile(r"[0-9]{1,9}")
# Edit result's fields, with the Grist column each is stored in
EDITED = {"athlete": "Athlete", "event": "Event", "meet": "Meet", "mark": "Mark", "place": "Place"}


def _row_id(text: str, rows: Iterable[Athlete | Event | Meet]) -> int | None:
    """The row id sent, if it is one of `rows`."""
    row_id = int(text) if _ID.fullmatch(text) else None
    return row_id if any(r.id == row_id for r in rows) else None


@dataclass(frozen=True)
class Entry:
    """What to store: raw inputs only, for Grist to read."""

    event_id: int
    mark: str
    place: int | None


@dataclass
class ResultForm:
    event: str = ""  # the event's row id as sent
    mark: str = ""
    place: str = ""
    confirmed: str = ""  # a mark already warned about, sent back with the form
    athlete: str = ""  # editing: the athlete's and the meet's row ids as sent
    meet: str = ""
    was: dict[str, str] = field(default_factory=dict)  # editing: the fields as the form opened
    errors: dict[str, str] = field(default_factory=dict)  # field -> message
    warning: str | None = None  # about the mark: send again to save it

    @classmethod
    def sent(cls, form) -> "ResultForm":
        def get(key: str) -> str:
            return str(form.get(key, "")).strip()

        keys = ("event", "mark", "place", "confirmed", "athlete", "meet")
        return cls(
            **{key: get(key) for key in keys}, was={key: get(f"was_{key}") for key in EDITED}
        )

    @classmethod
    def of(cls, result: Result) -> "ResultForm":
        """Edit result's form for a result as Grist holds it. A mark already stored with more
        than two decimals is not warned about again."""
        fields = {
            "athlete": str(result.athlete_id or ""),
            "event": str(result.event_id or ""),
            "meet": str(result.meet_id or ""),
            "mark": result.mark or "",
            "place": str(result.place or ""),
        }
        mark = marks.parse_mark(fields["mark"])
        confirmed = mark.normalised if mark.ok and mark.warning else ""
        return cls(**fields, confirmed=confirmed, was=dict(fields))

    def _mark_and_place(self) -> tuple[marks.MarkResult, int | None]:
        mark = marks.parse_mark(self.mark)
        if not mark.ok:
            self.errors["mark"] = mark.error
        place = None
        if self.place:
            place = int(self.place) if _PLACE.fullmatch(self.place) else 0
            if not place:
                self.errors["place"] = BAD_PLACE
        return mark, place

    def _confirm(self, mark: marks.MarkResult) -> bool:
        """False, with `warning` set, for a mark to warn about that was not confirmed."""
        if mark.warning and mark.normalised != self.confirmed:
            self.warning = mark.warning
            self.confirmed = mark.normalised
            return False
        return True

    def check(self, events: Iterable[Event]) -> Entry | None:
        """What to store, or None with `errors` (or `warning`) set."""
        event_id = _row_id(self.event, events)
        if event_id is None:
            self.errors["event"] = NO_EVENT
        mark, place = self._mark_and_place()
        if self.errors or not self._confirm(mark):
            return None
        return Entry(event_id, mark.normalised, place)

    def changes(
        self,
        athletes: Callable[[], Iterable[Athlete]],
        events: Callable[[], Iterable[Event]],
        meets: Callable[[], Iterable[Meet]],
    ) -> dict | None:
        """Editing: the Grist columns to change, with their raw values, or None with `errors` (or
        `warning`) set. A field left as the form opened is not sent, so Grist's trigger formulas
        do not run again (the same athlete sent again would recompute Grade and Division). Only a
        changed athlete, event or meet is looked for in Grist, through the loader given for it."""
        changed = {key: getattr(self, key) != self.was.get(key) for key in EDITED}
        for key, rows, message in (
            ("athlete", athletes, NO_ATHLETE),
            ("event", events, NO_EVENT),
            ("meet", meets, NO_MEET),
        ):
            text = getattr(self, key)
            if not _ID.fullmatch(text) or changed[key] and _row_id(text, rows()) is None:
                self.errors[key] = message
        mark, place = self._mark_and_place()
        if self.errors or not self._confirm(mark):
            return None
        values = {
            "athlete": int(self.athlete),
            "event": int(self.event),
            "meet": int(self.meet),
            "mark": mark.normalised,
            "place": place,
        }
        return {column: values[key] for key, column in EDITED.items() if changed[key]}


def event_groups(
    events: Iterable[Event],
    choices: Sequence[str],
    results: Iterable[Result],
    athlete_id: int | None,
) -> list[tuple[str, list[Event]]]:
    """(group label, events) for the picker: Recent, then each category, in display order.
    With no athlete there is no Recent group."""
    events = list(events)
    by_id = {e.id: e for e in events}
    recent: list[Event] = []
    for r in sorted(results, key=lambda r: r.id, reverse=True) if athlete_id else ():
        event = r.athlete_id == athlete_id and by_id.get(r.event_id)
        if event and event not in recent:
            recent.append(event)
            if len(recent) == RECENT_COUNT:
                break
    groups: dict[str, list[Event]] = {}
    for e in sorted(events, key=lambda e: event_order(e.name, e.id)):
        groups.setdefault(e.category or OTHER, []).append(e)
    ordered = [(name, groups[name]) for name in sorted(groups, key=category_order(choices))]
    return [(RECENT, recent)] + ordered if recent else ordered
