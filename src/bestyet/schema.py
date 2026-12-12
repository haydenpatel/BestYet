"""The Grist schema contract from SPEC.md, as plain data.

The init script, ``--check`` and the app's document check all read this module,
so there is one definition of the schema. It has no side effects and makes no
Grist calls.

The trigger columns, formulas and recalc settings below are the contract, not
decoration: the app relies on Grist to compute ``Value``, ``Date``, ``IsPB``, ``IsNewPB``,
``Meets.ResultCount``, the summary's ``Best`` / ``BestMeet`` / ``BestDate`` and
the ``Grade`` / ``Division`` / ``Implement`` defaults. Table and column ids are case sensitive.
Formula text is stored verbatim from SPEC.md ("Reference formulas"); a test
keeps the two in sync. Do not name a variable ``rec`` in a formula (Grist
reserves it).

``recalc_when`` and ``recalc_deps`` mirror Grist's column fields of the same
meaning: ``recalc_when=0`` is "on new records or when a dependency changes",
and ``recalc_deps`` lists the ids of the columns that trigger it.
"""

from dataclasses import dataclass, replace
from datetime import date


@dataclass(frozen=True)
class Column:
    """One column. ``recalc_deps`` holds column ids; Grist's column API stores column
    refs, so the init script must map ids to refs when it sends ``recalcDeps``.
    ``visible_col`` is likewise an id, mapped to a ref for Grist's ``visibleCol``. ``label`` is
    cosmetic: the contract (and ``--check``) match on ``id`` only."""

    id: str
    type: str  # Grist type: Text, Choice, Date, Int, Numeric, Bool or Ref:<Table>
    choices: tuple[str, ...] | None = None  # None: choices are deployment data
    ref_table: str | None = None
    formula: str | None = None
    is_formula: bool = False  # True: regular formula column; False with a formula: trigger
    recalc_when: int | None = None
    recalc_deps: tuple[str, ...] | None = None
    visible_col: str | None = None  # Ref columns: id of the target column shown
    label: str | None = None  # column label the init script sets; None: Grist uses the id
    # True: a formula column for Grist's own display that feeds nothing BestYet reads, so a
    # differing formula or a missing column is a suggestion, not a difference. False: BestYet
    # relies on what it computes.
    display_only: bool = False


@dataclass(frozen=True)
class Table:
    id: str
    columns: tuple[Column, ...]


@dataclass(frozen=True)
class Summary:
    """A summary table, described as data only. Creating it is the init script's job.
    Grist keeps a summary table only while a view section uses it, so the script creates it
    through a view section on ``page``."""

    id: str
    source_table: str
    group_by: tuple[str, ...]
    columns: tuple[Column, ...]  # beyond the group-by columns and Grist's own ``count``
    page: str = "Personal Bests"  # the page whose view section keeps the table alive


# Formulas, verbatim from SPEC.md.
VALUE_FORMULA = """\
s = str($Mark).strip().lower().rstrip("ms").replace(",", ".")
if not s:
  return None
if ":" in s:
  m, sec = s.split(":")
  return int(m) * 60 + float(sec)
return float(s)"""

IS_PB_FORMULA = """\
if $Value is None or not $Event:
  return False
vals = [r.Value for r in Results.lookupRecords(Athlete=$Athlete, Event=$Event, Implement=$Implement) if r.Value is not None]
best = min(vals) if $Event.Kind == "Time" else max(vals)
return $Value == best"""

DATE_FORMULA = "$Meet.Date"

RESULT_COUNT_FORMULA = "len(Results.lookupRecords(Meet=$id))"

# What Grist's meet picker shows: a sort key, the name and the date. The key is the number of
# days from the meet to a fixed end date (setting BESTYET_LABEL_KEY_END), in 3 base-36
# characters, so the picker's A to Z order lists the newest first. It covers 36 ** 3 - 2 days
# (about 127 years) back from the end date: an older meet gets "ZZY", a meet after the end date
# "000"; an undated meet gets "ZZZ" and goes last. The year shows when it is not this year.
DEFAULT_LABEL_KEY_END = date(2099, 12, 31)
# The days are counted with date ordinals (plain integers). A text value in a Date cell counts as
# undated: Grist raises InvalidTypedValue (a ValueError) when a formula reads it, and an empty
# cell has no toordinal. `{end}` and `{ordinal}` are filled in by `label_formula`.
_LABEL_FORMULA = """\
try:
  days = {ordinal} - $Date.toordinal()  # days to {end}
except (AttributeError, ValueError):  # empty, or text in the Date cell
  return "[ZZZ] %s" % $Name
n = min(max(days, 0), 36 ** 3 - 2)
key = ""
for _ in range(3):
  n, d = divmod(n, 36)
  key = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[d] + key
day = "%d %s" % ($Date.day, $Date.strftime("%b"))
if $Date.year != TODAY().year:
  day += " %d" % $Date.year
return "[%s] %s · %s" % (key, $Name, day)"""


def label_formula(end: date = DEFAULT_LABEL_KEY_END) -> str:
    """The Meets.Label formula with its key counted back from `end`."""
    return _LABEL_FORMULA.replace("{ordinal}", str(end.toordinal())).replace(
        "{end}", end.isoformat()
    )


LABEL_FORMULA = label_formula()

IS_NEW_PB_FORMULA = """\
latest = max((r.Date for r in Results.all if r.Date), default=None)
if not ($IsPB and $Date and $Date == latest):
  return False
tied = Results.lookupRecords(Athlete=$Athlete, Event=$Event, Implement=$Implement, Value=$Value)
return all(not r.Date or r.Date >= $Date for r in tied)"""

GRADE_FORMULA = "$Athlete.Grade"

DIVISION_FORMULA = "$Athlete.Division"

IMPLEMENT_FORMULA = """\
g = $Grade or $Athlete.Grade
d = $Division or $Athlete.Division
match = Implements.lookupOne(Event=$Event, Grade=g, Division=d)
return match.Weight if match else \"\""""

BEST_FORMULA = """\
vals = [r.Value for r in $group if r.Value is not None]
if not vals:
  return None
return min(vals) if $Event.Kind == "Time" else max(vals)"""

BEST_MEET_FORMULA = """\
if $Best is None:
  return None
tied = [r for r in $group if r.Value == $Best]
dated = [r for r in tied if r.Date]
return min(dated, key=lambda r: r.Date).Meet if dated else tied[0].Meet"""

BEST_DATE_FORMULA = "$BestMeet.Date"

EVENT_KINDS = ("Time", "Distance")
# Event categories. The app groups events by them; a blank category shows as "Other".
EVENT_CATEGORIES = ("Sprints", "Middle distance", "Hurdles", "Jumps", "Throws")

# Choices are deployment data: the contract only requires Grade to be a Choice.
# The init script uses these when it creates the column.
DEFAULT_GRADE_CHOICES = tuple(f"Grade {n}" for n in range(6, 16))
# Divisions are likewise a label the user sets; the contract only requires a Choice column.
DEFAULT_DIVISION_CHOICES = ("Girls", "Boys", "Open")
# Default choices by column id, for a Choice column whose ``choices`` is None.
DEFAULT_CHOICES = {"Grade": DEFAULT_GRADE_CHOICES, "Division": DEFAULT_DIVISION_CHOICES}

_TRIGGER_NEW_OR_DEP = 0

TABLES = (
    Table(
        "Athletes",
        (
            Column("Name", "Text"),
            Column("Grade", "Choice"),
            Column("Division", "Choice", label="Default division"),
        ),
    ),
    Table(
        "Events",
        (
            Column("Name", "Text"),
            Column("Kind", "Choice", choices=EVENT_KINDS),
            Column("Category", "Choice", choices=EVENT_CATEGORIES),
        ),
    ),
    Table(
        "Meets",
        (
            Column("Name", "Text"),
            Column("Date", "Date"),
            Column("Location", "Text"),
            Column("ResultCount", "Int", formula=RESULT_COUNT_FORMULA, is_formula=True),
            Column("Label", "Text", formula=LABEL_FORMULA, is_formula=True, display_only=True),
        ),
    ),
    Table(
        "Implements",
        (
            Column("Event", "Ref:Events", ref_table="Events", visible_col="Name"),
            Column("Grade", "Choice"),
            Column("Division", "Choice"),
            Column("Weight", "Text"),
        ),
    ),
    Table(
        "Results",
        (
            Column("Athlete", "Ref:Athletes", ref_table="Athletes", visible_col="Name"),
            Column("Event", "Ref:Events", ref_table="Events", visible_col="Name"),
            Column("Meet", "Ref:Meets", ref_table="Meets", visible_col="Label"),
            Column("Mark", "Text"),
            Column("Place", "Int"),
            Column(
                "Grade",
                "Choice",
                formula=GRADE_FORMULA,
                recalc_when=_TRIGGER_NEW_OR_DEP,
                recalc_deps=("Athlete",),
            ),
            Column(
                "Division",
                "Choice",
                formula=DIVISION_FORMULA,
                recalc_when=_TRIGGER_NEW_OR_DEP,
                recalc_deps=("Athlete",),
            ),
            Column(
                "Implement",
                "Text",
                formula=IMPLEMENT_FORMULA,
                recalc_when=_TRIGGER_NEW_OR_DEP,
                recalc_deps=("Event", "Division"),
            ),
            Column("Value", "Numeric", formula=VALUE_FORMULA, is_formula=True),
            Column("Date", "Date", formula=DATE_FORMULA, is_formula=True),
            Column("IsPB", "Bool", formula=IS_PB_FORMULA, is_formula=True),
            Column("IsNewPB", "Bool", formula=IS_NEW_PB_FORMULA, is_formula=True),
        ),
    ),
)

SUMMARY = Summary(
    id="Results_summary_Athlete_Event_Implement",
    source_table="Results",
    group_by=("Athlete", "Event", "Implement"),
    columns=(
        Column("Best", "Numeric", formula=BEST_FORMULA, is_formula=True),
        Column(
            "BestMeet",
            "Ref:Meets",
            ref_table="Meets",
            formula=BEST_MEET_FORMULA,
            is_formula=True,
            visible_col="Name",
        ),
        Column("BestDate", "Date", formula=BEST_DATE_FORMULA, is_formula=True),
    ),
    page="Personal Bests",
)
# Grist adds ``count`` (Int) to every summary table; the contract requires it.
SUMMARY_REQUIRED_COLUMNS = ("count", *(c.id for c in SUMMARY.columns))


def _group_column(column_id: str) -> Column:
    """A summary group-by column: a plain copy of its source column (type and names shown)."""
    c = next(
        c for t in TABLES if t.id == SUMMARY.source_table for c in t.columns if c.id == column_id
    )
    return Column(c.id, c.type, ref_table=c.ref_table, visible_col=c.visible_col)


SUMMARY_GROUP_COLUMNS = tuple(_group_column(g) for g in SUMMARY.group_by)

# Results columns the app may write. Grade and Implement are normally left out of the payload
# so their trigger formulas fill them in. Division is not listed: a create call that sets
# Athlete recomputes it, so set Division by editing the result afterwards to override the default.
WRITABLE_RESULTS_COLUMNS = (
    "Athlete",
    "Event",
    "Meet",
    "Mark",
    "Place",
    "Grade",
    "Implement",
)
# Computed by Grist, read only: never write these.
COMPUTED_RESULTS_COLUMNS = ("Value", "Date", "IsPB", "IsNewPB")

# Example Events seed from SPEC.md: (name, kind, category).
EXAMPLE_EVENTS = (
    ("60m", "Time", "Sprints"),
    ("80m", "Time", "Sprints"),
    ("100m", "Time", "Sprints"),
    ("200m", "Time", "Sprints"),
    ("400m", "Time", "Sprints"),
    ("800m", "Time", "Middle distance"),
    ("1500m", "Time", "Middle distance"),
    ("3000m", "Time", "Middle distance"),
    ("80m Hurdles", "Time", "Hurdles"),
    ("100m Hurdles", "Time", "Hurdles"),
    ("Long Jump", "Distance", "Jumps"),
    ("High Jump", "Distance", "Jumps"),
    ("Triple Jump", "Distance", "Jumps"),
    ("Shot Put", "Distance", "Throws"),
    ("Discus", "Distance", "Throws"),
    ("Javelin", "Distance", "Throws"),
    ("Turbo Javelin", "Distance", "Throws"),
    ("Vortex", "Distance", "Throws"),
)

# Sample Implements rows (optional seed): (event name, grade, division, weight). Sample values
# from published rules; the owner adjusts them in Grist.
# Built from (grade, girls, boys) per event, Grades 7-15. No Open rows.
_SAMPLE_DISCUS = (
    (7, "500g", "500g"),
    (8, "500g", "500g"),
    (9, "500g", "500g"),
    (10, "750g", "750g"),
    (11, "750g", "750g"),
    (12, "750g", "1.000kg"),
    (13, "1.000kg", "1.000kg"),
    (14, "1.000kg", "1.250kg"),
    (15, "1.000kg", "1.250kg"),
)
_SAMPLE_SHOT_PUT = (
    (7, "1.000kg", "1.000kg"),
    (8, "1.500kg", "1.500kg"),
    (9, "1.500kg", "1.500kg"),
    (10, "2.000kg", "2.000kg"),
    (11, "2.000kg", "3.000kg"),
    (12, "3.000kg", "3.000kg"),
    (13, "3.000kg", "4.000kg"),
    (14, "3.000kg", "5.000kg"),
    (15, "3.000kg", "5.000kg"),
)
SAMPLE_IMPLEMENTS = tuple(
    (event, f"Grade {grade}", division, weight)
    for event, rows in (("Discus", _SAMPLE_DISCUS), ("Shot Put", _SAMPLE_SHOT_PUT))
    for grade, girls, boys in rows
    for division, weight in (("Girls", girls), ("Boys", boys))
)

# Demo data (init script `--demo-data`): obviously fictional. Events are named as in
# EXAMPLE_EVENTS and the Discus grades and divisions have rows in SAMPLE_IMPLEMENTS, so the demo
# rows resolve their Implement. Dates are ISO text.
DEMO_ATHLETES = (  # (name, grade, default division)
    ("Athlete A", "Grade 8", "Girls"),
    ("Athlete B", "Grade 9", "Boys"),
    ("Athlete C", "Grade 9", "Girls"),
)
DEMO_MEETS = (  # (name, ISO date, location)
    ("Demo Meet 1", "2026-03-07", "Demo Field"),
    ("Demo Meet 2", "2026-04-18", "Demo Stadium"),
)
# (athlete, event, meet, mark, place). Two results for the same athlete, event and implement
# show a personal best (Athlete C's two Long Jump marks tie); Discus is a throwing event with an
# implement.
DEMO_RESULTS = (
    ("Athlete A", "100m", "Demo Meet 1", "13.45", 2),
    ("Athlete A", "100m", "Demo Meet 2", "13.20", 1),
    ("Athlete A", "800m", "Demo Meet 2", "2:15.30", 3),
    ("Athlete B", "Discus", "Demo Meet 1", "21.50", 2),
    ("Athlete B", "Discus", "Demo Meet 2", "23.10", 1),
    ("Athlete C", "Long Jump", "Demo Meet 1", "4.52", 1),
    ("Athlete C", "Long Jump", "Demo Meet 2", "4.52", 3),
    ("Athlete C", "100m", "Demo Meet 2", "14.02", 4),
)


def contract_tables(label_key_end: date = DEFAULT_LABEL_KEY_END) -> tuple[Table, ...]:
    """`TABLES`, with the Meets.Label formula counted back from `label_key_end`."""
    formula = label_formula(label_key_end)
    return tuple(
        replace(
            t,
            columns=tuple(
                replace(c, formula=formula) if (t.id, c.id) == ("Meets", "Label") else c
                for c in t.columns
            ),
        )
        for t in TABLES
    )


def table(name: str) -> Table:
    """Return the table with this (case sensitive) id; raise KeyError if unknown."""
    for t in TABLES:
        if t.id == name:
            return t
    raise KeyError(name)


def required_columns(table_id: str) -> tuple[str, ...]:
    """Ids of the columns a document must have in this table."""
    return tuple(c.id for c in table(table_id).columns)
