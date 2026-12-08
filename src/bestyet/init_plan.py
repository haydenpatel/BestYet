"""Init script plan building: diff the contract against the document into steps.

No questions and no output: the plan is data that the output module prints and the CLI applies.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from bestyet import schema
from bestyet.check import drifts, has_page
from bestyet.init_steps import (
    AddColumns,
    ChangeColumns,
    ColumnChange,
    CreateSummaryPage,
    CreateTable,
    LoadDemoData,
    SeedEvents,
    SeedImplements,
    SetVisibleCols,
    Step,
    _missing_events,
    _missing_implements,
    _norm,
)


@dataclass
class Plan:
    steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # reported, never acted on
    conflicts: list[str] = field(default_factory=list)  # case-only id clashes: the run fails
    kept: list[str] = field(default_factory=list)  # differ, but listed in the keep setting


def _is_plain(column: schema.Column) -> bool:
    return column.formula is None


def _unset(fields: Mapping) -> bool:
    return not fields.get("visibleCol")


def _visible_items(
    table_id: str,
    columns: Sequence[schema.Column],
    have: Mapping[str, Mapping] | None,
    keep: Collection[str],
) -> tuple[tuple[str, str, str], ...]:
    """Ref columns that should show names (those with `visibleCol` unset and not kept)."""
    return tuple(
        (c.id, c.ref_table, c.visible_col)
        for c in columns
        if c.visible_col
        and c.ref_table
        and (have is None or _unset(have.get(c.id, {})))
        and f"{table_id}.{c.id}" not in keep
    )


def _diff_columns(
    plan: Plan, table: schema.Table, actual_cols: Mapping[str, Mapping]
) -> list[schema.Column]:
    """The contract columns missing from `actual_cols`; notes and conflicts go on `plan`."""
    have = {c.lower(): c for c in actual_cols}
    missing = []
    for c in table.columns:
        found = have.get(c.id.lower())
        if found is None:
            missing.append(c)
        elif found != c.id:
            plan.conflicts.append(f"{table.id}: column {found!r} exists, contract says {c.id!r}")
        elif actual_cols[found].get("type") != c.type:
            plan.notes.append(
                f"{table.id}.{c.id} has type {actual_cols[found].get('type')}, "
                f"the contract says {c.type}"
            )
    return missing


def _column_changes(
    plan: Plan,
    table_id: str,
    columns: Sequence[schema.Column],
    have: Mapping[str, Mapping],
    actual: Mapping[str, Mapping[str, Mapping]],
    keep: Collection[str],
) -> ChangeColumns | None:
    """A ChangeColumns step for the existing `columns` whose formula, trigger settings or shown
    column differ from the contract, or None. Left alone: a column of another type (noted
    already), a formula of the wrong kind (formula or not: changing that would change the data
    in it; noted here) and the columns in `keep` (listed in `plan.kept`)."""
    changes = []
    for c in columns:
        f = have.get(c.id)
        if f is None or f.get("type") != c.type:
            continue
        name = f"{table_id}.{c.id}"
        if c.formula is not None and bool(f.get("isFormula")) != c.is_formula:
            kind = "a formula column" if c.is_formula else "a trigger-formula column"
            plan.notes.append(f"{name} should be {kind}")
        found = drifts(c, f, have, actual.get(c.ref_table) if c.ref_table else None)
        # An unset shown column is an addition (SetVisibleCols), not a change.
        found = [d for d in found if d.kind != "shows" or d.before]
        if found and name in keep:
            plan.kept.append(name)
            continue
        changes.extend(ColumnChange(c, d.kind, d.before, d.after) for d in found)
    return ChangeColumns(table_id, tuple(changes)) if changes else None


def build_plan(
    actual: Mapping[str, Mapping[str, Mapping]],
    pages: Collection[str] = (),
    summary_tables: Collection[str] = (),
    events: Sequence[Mapping] | None = None,
    implements: Sequence[Mapping] | None = None,
    seed_implements: bool = False,
    demo_data: bool = False,
    seed_events: bool = False,
    keep: Collection[str] = (),
    label_key_end: date = schema.DEFAULT_LABEL_KEY_END,
) -> Plan:
    """Diff the contract against `actual` (table id -> {column id: fields}): what to add, and
    what to change in existing contract columns (formulas, trigger settings, the column a Ref
    shows), except for the "Table.Column" names in `keep`. Types, rows and other tables are
    never changed.

    `pages` and `summary_tables` are the page names and real summary table ids; `events` and
    `implements` the existing rows (None: no such table yet). Each seed adds only what it
    needs; `demo_data` adds its step last and the caller checks the tables are empty. Ids are
    matched ignoring case: a case-only difference is a conflict for the owner to fix in Grist.
    The Meets.Label formula counts its key back from `label_key_end`.
    """
    plan = Plan()
    tables = {t.lower(): t for t in actual}
    formula_steps: list[Step] = []
    visible_steps: list[Step] = []
    change_steps: list[Step] = []
    for table in schema.contract_tables(label_key_end):
        actual_id = tables.get(table.id.lower())
        if actual_id is None:
            plan.steps.append(CreateTable(table, tuple(c for c in table.columns if _is_plain(c))))
            missing = [c for c in table.columns if not _is_plain(c)]
            have = None
        elif actual_id != table.id:
            plan.conflicts.append(f"table {actual_id!r} exists, contract says {table.id!r}")
            continue
        else:
            have = actual[actual_id]
            missing = _diff_columns(plan, table, have)
        plain = tuple(c for c in missing if _is_plain(c))
        if plain and actual_id is not None:
            plan.steps.append(AddColumns(table.id, plain))
        if formulas := tuple(c for c in missing if not _is_plain(c)):
            formula_steps.append(AddColumns(table.id, formulas))
        if items := _visible_items(table.id, table.columns, have, keep):
            visible_steps.append(SetVisibleCols(table.id, items))
        if have and (change := _column_changes(plan, table.id, table.columns, have, actual, keep)):
            change_steps.append(change)
    plan.steps.extend(formula_steps)
    plan.steps.extend(visible_steps)
    if not plan.conflicts:
        _plan_summary(plan, actual, pages, summary_tables, change_steps, keep)
    if not plan.conflicts:  # nothing is changed or seeded in a document that needs a manual fix
        plan.steps.extend(change_steps)  # after the additions: a change can use an added column
        _plan_seeds(
            plan,
            events or [],
            implements or [],
            _needed_events(seed_events, seed_implements, demo_data),
            seed_implements or demo_data,
            demo_data,
        )
        if demo_data:
            plan.steps.append(LoadDemoData())
    return plan


def implement_event_names() -> tuple[str, ...]:
    """The events the sample Implements rows use, in order (from the schema)."""
    return tuple(dict.fromkeys(i[0] for i in schema.SAMPLE_IMPLEMENTS))


def _needed_events(seed_events: bool, seed_implements: bool, demo_data: bool) -> tuple[str, ...]:
    """The default events a run adds: all for `--seed-events`, else those the seeds use."""
    if seed_events:
        return tuple(n for n, *_ in schema.EXAMPLE_EVENTS)
    wanted: set[str] = set()
    if seed_implements or demo_data:
        wanted |= {_norm(n) for n in implement_event_names()}
    if demo_data:
        wanted |= {_norm(r[1]) for r in schema.DEMO_RESULTS}
    return tuple(n for n, *_ in schema.EXAMPLE_EVENTS if _norm(n) in wanted)


def _plan_seeds(
    plan: Plan,
    events: Sequence[Mapping],
    implements: Sequence[Mapping],
    needed: Sequence[str],
    implements_too: bool,
    demo: bool = False,
) -> None:
    """Add only the default Events `needed` that are missing, and the Implements if asked."""
    missing_events = tuple(e for e in _missing_events(events) if e[0] in needed)
    if missing_events:
        plan.steps.append(
            SeedEvents(
                tuple(needed),
                tuple(n for n, *_ in missing_events),
                len(needed) - len(missing_events),
                demo,
            )
        )
    # An Implements row of an Event that is not in the document yet counts as missing too.
    missing_implements = _missing_implements(events, implements)
    if implements_too and missing_implements:
        total = len(schema.SAMPLE_IMPLEMENTS)
        plan.steps.append(SeedImplements(len(missing_implements), total - len(missing_implements)))


def _plan_summary(
    plan: Plan,
    actual: Mapping[str, Mapping[str, Mapping]],
    pages: Collection[str],
    summary_tables: Collection[str],
    change_steps: list[Step],
    keep: Collection[str],
) -> None:
    s = schema.SUMMARY
    exists = {t.lower(): t for t in actual}.get(s.id.lower())
    if exists is not None and (exists != s.id or exists not in summary_tables):
        plan.conflicts.append(f"table {exists!r} exists but is not the summary table {s.id!r}")
        return
    page_exists = has_page(pages, s.page)
    if page_exists and exists is None:
        plan.conflicts.append(
            f"page {s.page!r} exists but summary table {s.id!r} does not; "
            "add the summary table in Grist"
        )
        return
    if not page_exists:
        plan.steps.append(CreateSummaryPage(s))
    have = actual.get(s.id)
    missing = tuple(c for c in s.columns if have is None or c.id not in have)
    if missing:
        plan.steps.append(AddColumns(s.id, missing))
    shown = [*schema.SUMMARY_GROUP_COLUMNS, *s.columns]
    if items := _visible_items(s.id, shown, have, keep):
        plan.steps.append(SetVisibleCols(s.id, items))
    if have and (change := _column_changes(plan, s.id, shown, have, actual, keep)):
        change_steps.append(change)
