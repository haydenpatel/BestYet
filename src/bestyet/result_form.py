"""The Add result and Edit result forms on a meet: the event picker, and checking what was sent.

Adding, the meet comes from the page and the athlete from the chips, so the form asks for the
event, the mark and an optional place. Editing also asks for the athlete and the meet, and sends
only what was changed. A mark is checked as `marks.parse_mark` says; one with more than two
decimals is only saved once it is sent again unchanged after the warning.

The mark's hint follows the chosen event (`hint`). The picker groups events by category, in the
Personal Bests order, after a "Recent" group: the athlete's last few events, most recently entered
first. An event is listed once, so those are left out of their category, and an emptied category is
left out.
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
NOT_METRES = "A distance is metres, like 4.52."
BAD_PLACE = "Enter a place as a whole number, like 3."
HINT = "Like 13.45, or m:ss.ss"  # no event chosen, or one of no known kind
HINT_SECONDS = "Seconds, like 13.45"
HINT_TIME = "Seconds, or 2.15.30 for 2:15.30"
HINT_METRES = "Metres, like 4.52"
SPRINTS = "sprints"  # the category whose times are only seconds
_PLACE = re.compile(r"[0-9]{1,4}")
_ID = re.compile(r"[0-9]{1,9}")
# Edit result's fields, with the Grist column each is stored in
EDITED = {"athlete": "Athlete", "event": "Event", "meet": "Meet", "mark": "Mark", "place": "Place"}


def parse_id(text: str) -> int | None:
    """A row id as sent: only a plain, short number (a forged long one is no id)."""
    return int(text) if _ID.fullmatch(text) else None


def _row_id(text: str, rows: Iterable[Athlete | Event | Meet]) -> int | None:
    """The row id sent, if it is one of `rows`."""
    row_id = parse_id(text)
    return row_id if any(r.id == row_id for r in rows) else None


def _once(load: Callable[[], Iterable]) -> Callable[[], list]:
    """`load`, called at most once."""
    kept: list[list] = []

    def get() -> list:
        if not kept:
            kept.append(list(load()))
        return kept[0]

    return get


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
            "place": str(result.place if result.place and result.place > 0 else ""),
        }
        mark = marks.parse_mark(fields["mark"])
        confirmed = mark.normalised if mark.ok and mark.warning else ""
        return cls(**fields, confirmed=confirmed, was=dict(fields))

    def _mark(self, event: Event | None) -> marks.MarkResult:
        mark = marks.parse_mark(self.mark)
        if not mark.ok:
            self.errors["mark"] = mark.error
        elif event and event.kind == "Distance" and ":" in mark.normalised:
            # minutes and seconds (typed with a colon or dots) would be stored as a time
            self.errors["mark"] = NOT_METRES
        return mark

    def _place(self) -> int | None:
        place = None
        if self.place:
            place = int(self.place) if _PLACE.fullmatch(self.place) else 0
            if not place:
                self.errors["place"] = BAD_PLACE
        return place

    def _confirm(self, mark: marks.MarkResult) -> bool:
        """False, with `warning` set, for a mark to warn about that was not confirmed."""
        if mark.warning and mark.normalised != self.confirmed:
            self.warning = mark.warning
            self.confirmed = mark.normalised
            return False
        return True

    def check(self, events: Iterable[Event]) -> Entry | None:
        """What to store, or None with `errors` (or `warning`) set."""
        events = list(events)
        event_id = _row_id(self.event, events)
        if event_id is None:
            self.errors["event"] = NO_EVENT
        event = next((e for e in events if e.id == event_id), None)
        mark, place = self._mark(event), self._place()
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
        changed athlete, event or meet is looked for in Grist, through the loader given for it;
        the events are also read when a changed mark has minutes, to refuse it for a distance."""
        events = _once(events)
        changed = {key: getattr(self, key) != self.was.get(key) for key in EDITED}
        for key, rows, message in (
            ("athlete", athletes, NO_ATHLETE),
            ("event", events, NO_EVENT),
            ("meet", meets, NO_MEET),
        ):
            text = getattr(self, key)
            if not _ID.fullmatch(text) or changed[key] and _row_id(text, rows()) is None:
                self.errors[key] = message
        # An unchanged mark is not checked: one Grist holds that is not a valid mark (DNS, or
        # none) does not stop the rest of the result being edited.
        mark = event = None
        if changed["mark"]:
            parsed = marks.parse_mark(self.mark)
            if "event" not in self.errors and parsed.ok and ":" in parsed.normalised:
                # a distance has no minutes; unless the event changed, only now is it read
                event = next((e for e in events() if e.id == parse_id(self.event)), None)
            mark = self._mark(event)
        place = self._place()
        if self.errors or mark and not self._confirm(mark):
            return None
        values = {
            "athlete": parse_id(self.athlete),
            "event": parse_id(self.event),
            "meet": parse_id(self.meet),
            "mark": mark and mark.normalised,
            "place": place,
        }
        return {column: values[key] for key, column in EDITED.items() if changed[key]}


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
