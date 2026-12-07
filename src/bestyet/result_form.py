"""The Add result form on a meet: the event picker, and checking what was sent.

The meet comes from the page and the athlete from the chips, so the form asks for the event, the
mark and an optional place. A mark is checked as `marks.parse_mark` says; one with more than two
decimals is only saved once it is sent again unchanged after the warning.

The mark's hint follows the chosen event (`hint`). The picker groups events by category, in the
Personal Bests order, after a "Recent" group: the athlete's last few events, most recently entered
first. An event is listed once, so those are left out of their category, and an emptied category is
left out.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from bestyet import marks
from bestyet.data import Event, Result
from bestyet.pbs import OTHER, category_order, event_order

RECENT = "Recent"
RECENT_COUNT = 5
NO_ATHLETE = "Choose an athlete."
NO_EVENT = "Choose an event."
NOT_METRES = "A distance is metres, like 4.52."
BAD_PLACE = "Enter a place as a whole number, like 3."
HINT = "Like 13.45, or m:ss.ss"  # no event chosen, or one of no known kind
HINT_SECONDS = "Seconds, like 13.45"
HINT_TIME = "Seconds, or 2.15.30 for 2:15.30"
HINT_METRES = "Metres, like 4.52"
SPRINTS = "sprints"  # the category whose times are only seconds
_PLACE = re.compile(r"[0-9]{1,4}")
_ID = re.compile(r"[0-9]{1,9}")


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
    errors: dict[str, str] = field(default_factory=dict)  # field -> message
    warning: str | None = None  # about the mark: send again to save it

    @classmethod
    def sent(cls, form) -> "ResultForm":
        keys = ("event", "mark", "place", "confirmed")
        return cls(*(str(form.get(key, "")).strip() for key in keys))

    def check(self, events: Iterable[Event]) -> Entry | None:
        """What to store, or None with `errors` (or `warning`) set."""
        event_id = int(self.event) if _ID.fullmatch(self.event) else None
        event = next((e for e in events if e.id == event_id), None)
        if event is None:
            self.errors["event"] = NO_EVENT
        mark = marks.parse_mark(self.mark)
        if not mark.ok:
            self.errors["mark"] = mark.error
        elif event and event.kind == "Distance" and ":" in mark.normalised:
            # minutes and seconds (typed with a colon or dots) would be stored as a time
            self.errors["mark"] = NOT_METRES
        place = None
        if self.place:
            place = int(self.place) if _PLACE.fullmatch(self.place) else 0
            if not place:
                self.errors["place"] = BAD_PLACE
        if self.errors:
            return None
        if mark.warning and mark.normalised != self.confirmed:
            self.warning = mark.warning
            self.confirmed = mark.normalised
            return None
        return Entry(event_id, mark.normalised, place)


def hint(event: Event | None) -> str:
    """The mark's hint for an event: by its Kind, and for a time, whether it is a sprint."""
    if event is None:
        return HINT
    if event.kind == "Distance":
        return HINT_METRES
    if event.kind == "Time":
        return HINT_SECONDS if (event.category or "").casefold() == SPRINTS else HINT_TIME
    return HINT


def event_groups(
    events: Iterable[Event],
    choices: Sequence[str],
    results: Iterable[Result],
    athlete_id: int | None,
) -> list[tuple[str, list[Event]]]:
    """(group label, events) for the picker: Recent (none with no athlete), then each category,
    in display order."""
    events = list(events)
    by_id = {e.id: e for e in events}
    recent: list[Event] = []
    for r in sorted(results, key=lambda r: r.id, reverse=True):
        event = athlete_id and r.athlete_id == athlete_id and by_id.get(r.event_id)
        if event and event not in recent:
            recent.append(event)
            if len(recent) == RECENT_COUNT:
                break
    groups: dict[str, list[Event]] = {}
    for e in sorted(events, key=lambda e: event_order(e.name, e.id)):
        if e in recent:
            continue
        groups.setdefault(e.category or OTHER, []).append(e)
    ordered = [(name, groups[name]) for name in sorted(groups, key=category_order(choices))]
    return [(RECENT, recent)] + ordered if recent else ordered
