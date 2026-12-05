"""Init script plan building: diff the contract against the document into steps.

No questions and no output: the plan is data that the output module prints and the CLI applies.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

from bestyet import schema
from bestyet.check import dep_refs, has_page, same_formula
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


def _is_plain(column: schema.Column) -> bool:
    return column.formula is None


def _unset(fields: Mapping) -> bool:
    return not fields.get("visibleCol")


def _visible_items(
    table: schema.Table, have: Mapping[str, Mapping] | None
) -> tuple[tuple[str, str, str], ...]:
    """Ref columns of `table` that should show names (those with `visibleCol` unset)."""
    return tuple(
        (c.id, c.ref_table, c.visible_col)
        for c in table.columns
        if c.visible_col and c.ref_table and (have is None or _unset(have.get(c.id, {})))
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


# Grist's recalcWhen values: 0 on new rows or when a dependency changes, 1 never, 2 on new rows
# and any manual change.
_RECALC_NEVER, _RECALC_ANY = 1, 2


def _recalc_text(fields: Mapping, cols: Mapping[str, Mapping]) -> str:
    """When a trigger column recalculates, in words: "when Event changes"."""
    when = fields.get("recalcWhen") or 0
    if when == _RECALC_NEVER:
        return "never"
    if when == _RECALC_ANY:
        return "when any column changes"
    deps = [_shown(r, cols) or f"column {r}" for r in dep_refs(fields)]
    return f"when {' or '.join(deps)} changes" if deps else "for new rows only"


def _shown(ref: object, cols: Mapping[str, Mapping] | None) -> str | None:
    """The id of the column with this colRef, if any."""
    return next((i for i, f in (cols or {}).items() if f.get("colRef") == ref), None)


def _column_changes(
    plan: Plan,
    table_id: str,
    columns: Sequence[schema.Column],
    have: Mapping[str, Mapping],
    actual: Mapping[str, Mapping[str, Mapping]],
) -> ChangeColumns | None:
    """A ChangeColumns step for the existing `columns` that differ from the contract, or None.
    A column that should be a formula column and is not (or the other way) goes in the notes:
    changing that would change the data in it."""
    changes = []
    for c in columns:
        f = have.get(c.id)
        if f is None:
            continue
        name = f"{table_id}.{c.id}"
        if c.formula is not None:
            if bool(f.get("isFormula")) != c.is_formula:  # never turned into or out of data
                kind = "a formula column" if c.is_formula else "a trigger-formula column"
                plan.notes.append(f"{name} should be {kind}")
                continue
            if not same_formula(f.get("formula"), c.formula):
                changes.append(ColumnChange(c, "formula", str(f.get("formula") or ""), c.formula))
            deps = sorted(str(_shown(r, have)) for r in dep_refs(f))
            if c.recalc_deps and (
                f.get("recalcWhen") != c.recalc_when or deps != sorted(c.recalc_deps)
            ):
                after = f"when {' or '.join(c.recalc_deps)} changes"
                changes.append(ColumnChange(c, "recalc", _recalc_text(f, have), after))
        if c.visible_col and c.ref_table in actual and f.get("visibleCol"):
            target = actual.get(c.ref_table, {}).get(c.visible_col, {}).get("colRef")
            if f["visibleCol"] != target:
                shown = _shown(f["visibleCol"], actual.get(c.ref_table))
                before = f"{c.ref_table}.{shown}" if shown else "another column"
                changes.append(ColumnChange(c, "shows", before, f"{c.ref_table}.{c.visible_col}"))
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
) -> Plan:
    """Diff the contract against `actual` (table id -> {column id: fields}): what to add, and
    what to change in existing contract columns (formulas, trigger settings, the column a Ref
    shows). Types, rows and other tables are never changed.

    `pages` and `summary_tables` are the page names and real summary table ids; `events` and
    `implements` the existing rows (None: no such table yet). Each seed adds only what it
    needs; `demo_data` adds its step last and the caller checks the tables are empty. Ids are
    matched ignoring case: a case-only difference is a conflict for the owner to fix in Grist.
    """
    plan = Plan()
    tables = {t.lower(): t for t in actual}
    formula_steps: list[Step] = []
    visible_steps: list[Step] = []
    change_steps: list[Step] = []
    for table in schema.TABLES:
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
        if items := _visible_items(table, have):
            visible_steps.append(SetVisibleCols(table.id, items))
        if have and (change := _column_changes(plan, table.id, table.columns, have, actual)):
            change_steps.append(change)
    plan.steps.extend(formula_steps)
    plan.steps.extend(visible_steps)
    if not plan.conflicts:
        _plan_summary(plan, actual, pages, summary_tables, change_steps)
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
    refs = {c.id: c for c in schema.table(s.source_table).columns}
    # A group-by column is a plain copy of its source column: only the column it shows counts.
    group = [
        schema.Column(g, refs[g].type, ref_table=refs[g].ref_table, visible_col=refs[g].visible_col)
        for g in s.group_by
    ]
    shown = [*group, *s.columns]
    items = tuple(
        (c.id, c.ref_table, c.visible_col)
        for c in shown
        if c.visible_col and c.ref_table and (have is None or _unset(have.get(c.id, {})))
    )
    if items:
        plan.steps.append(SetVisibleCols(s.id, items))
    if have and (change := _column_changes(plan, s.id, shown, have, actual)):
        change_steps.append(change)
