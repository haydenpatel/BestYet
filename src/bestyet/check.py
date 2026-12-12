"""Contract check: compare a Grist document with ``schema`` and report every difference.

Read-only. Used by ``bestyet-init --check`` and by the app (at startup, then every minute), so
both judge the same things. Findings are plain sentences that name the table, column or page, in
two kinds:

- differences, which fail the check: anything that would make BestYet show wrong data (a
  missing table or column, a wrong type, a formula or trigger setting that differs, ...). One
  that ``bestyet-init`` does not change ends with ``IN_GRIST``;
- suggestions, which do not: display only (the column a Ref shows, or a ``display_only``
  column that is missing or has another formula). The ones about the meet label read as
  ``MEET_LABEL_SUGGESTION``, listed once.

The Meets.Label formula is built from the ``BESTYET_LABEL_KEY_END`` setting (``label_key_end``).

``bestyet-init`` changes formulas, trigger settings and shown columns (``drifts``). A column
listed in ``BESTYET_KEEP_COLUMNS`` is left out of both: its values are accepted as they are.

A table or column whose id differs only in case counts as a difference (Grist ids are case
sensitive in the contract). Tables that are not part of the contract are ignored.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

from bestyet import schema
from bestyet.grist import GristClient

IN_GRIST = " (fix in Grist)"  # ends a difference that bestyet-init does not change
KEEP_SETTING = "BESTYET_KEEP_COLUMNS"

FIX_HINT = "To fix them, run bestyet-init: it shows its plan before changing anything."
SUGGESTION_HINT = (
    "To apply them, run bestyet-init: it shows its plan before changing anything. To keep a "
    f"column as it is, list it in {KEEP_SETTING}."
)


MEET_LABEL_SUGGESTION = "Grist's meet picker can't tell same-named meets apart"
# What the app shows for that suggestion; the log, with SUGGESTION_HINT, says what to do.
MEET_LABEL_TIP = "The Grist document needs an update. See the app log for details."
# Suggestions that read as MEET_LABEL_SUGGESTION: Meets.Label missing, Results.Meet not showing it.
_TIPS = {
    ("Meets.Label", "missing"): MEET_LABEL_SUGGESTION,
    ("Results.Meet", "shows"): MEET_LABEL_SUGGESTION,
}


@dataclass
class Findings:
    differences: list[str] = field(default_factory=list)  # fail the check
    suggestions: list[str] = field(default_factory=list)  # do not

    def suggest(self, name: str, kind: str, text: str) -> None:
        """Add a suggestion about column `name` (`kind`: "missing" or a Drift kind), once."""
        text = _TIPS.get((name, kind), text)
        if text not in self.suggestions:
            self.suggestions.append(text)


class ContractError(Exception):
    """The document does not match the contract. `differences` lists every one."""

    def __init__(self, differences: list[str]):
        self.differences = list(differences)
        super().__init__(format_differences(self.differences))


def fix_hint(differences: Collection[str]) -> str:
    """What to do about the differences: run bestyet-init, fix them in Grist, or both."""
    manual = [d for d in differences if d.endswith(IN_GRIST)]
    if not manual:
        return FIX_HINT
    if len(manual) == len(differences):
        return "bestyet-init does not change these: fix them in Grist."
    return (
        f"Fix the ones marked{IN_GRIST}; for the others, run bestyet-init: it shows its plan "
        "before changing anything."
    )


def format_differences(differences: list[str]) -> str:
    """The differences and what to do about them."""
    noun = "difference" if len(differences) == 1 else "differences"
    lines = [f"The Grist document does not match the BestYet contract ({len(differences)} {noun}):"]
    lines += [f"  - {d}" for d in differences]
    lines.append(fix_hint(differences))
    return "\n".join(lines)


def format_suggestions(suggestions: list[str]) -> str:
    return "\n".join(["Suggestions:", *(f"  - {s}" for s in suggestions), SUGGESTION_HINT])


# Columns whose formula, trigger settings or shown column bestyet-init may change.
KEEPABLE = frozenset(
    f"{table}.{c.id}"
    for table, columns in (
        *((t.id, t.columns) for t in schema.TABLES),
        (schema.SUMMARY.id, (*schema.SUMMARY_GROUP_COLUMNS, *schema.SUMMARY.columns)),
    )
    for c in columns
    if c.formula is not None or c.visible_col
)


def keep_warnings(keep: Iterable[str]) -> list[str]:
    """One line per entry of the keep setting that names no such column (it is ignored)."""
    return [
        f"{KEEP_SETTING}: {k!r} is not a BestYet column with a formula or a shown column; ignored"
        for k in keep
        if k not in KEEPABLE
    ]


def _find(ids: Collection[str], wanted: str) -> tuple[str | None, str | None]:
    """Return (exact id, case-only match). At most one is set."""
    if wanted in ids:
        return wanted, None
    other = next((i for i in ids if i.lower() == wanted.lower()), None)
    return None, other


def same_formula(have: object, want: str) -> bool:
    """Whether two formulas match, ignoring surrounding blank space and line ends."""

    def norm(text: object) -> list[str]:
        return [line.rstrip() for line in str(text or "").strip().splitlines()]

    return norm(have) == norm(want)


def dep_refs(fields: Mapping) -> list[int]:
    """The sorted column refs of a trigger column's `recalcDeps` (Grist sends ["L", ref, ...])."""
    return sorted(d for d in fields.get("recalcDeps") or [] if isinstance(d, int))


def column_id(ref: object, cols: Mapping[str, Mapping] | None) -> str | None:
    """The id of the column with this colRef, if any."""
    return next((i for i, f in (cols or {}).items() if f.get("colRef") == ref), None)


# Grist's recalcWhen values: 0 on new rows or when a dependency changes, 1 never, 2 on new rows
# and any manual change.
_RECALC_NEVER, _RECALC_ANY = 1, 2


def recalc_text(fields: Mapping, cols: Mapping[str, Mapping]) -> str:
    """When a trigger column recalculates, in words: "when Event changes"."""
    when = fields.get("recalcWhen") or 0
    if when == _RECALC_NEVER:
        return "never"
    if when == _RECALC_ANY:
        return "when any column changes"
    deps = [column_id(r, cols) or f"column {r}" for r in dep_refs(fields)]
    return f"when {' or '.join(deps)} changes" if deps else "for new rows only"


@dataclass(frozen=True)
class Drift:
    """One way an existing column differs from the contract that bestyet-init can change.
    `kind` is "formula", "recalc" or "shows"; `before` is "" when nothing is set."""

    kind: str
    before: str
    after: str


def drifts(
    column: schema.Column,
    fields: Mapping,
    cols: Mapping[str, Mapping],
    target_cols: Mapping[str, Mapping] | None,
) -> list[Drift]:
    """How an existing column of the contract's type differs in its formula, trigger settings
    or shown column. `cols` are its table's columns, `target_cols` the Ref target table's (None:
    no such table). The formula is left out when the column is the wrong kind (formula or not)."""
    out = []
    if column.formula is not None and bool(fields.get("isFormula")) == column.is_formula:
        formula = str(fields.get("formula") or "").strip()
        if not same_formula(formula, column.formula):
            out.append(Drift("formula", formula, column.formula))
        deps = sorted(str(column_id(r, cols)) for r in dep_refs(fields))
        if column.recalc_deps and (
            fields.get("recalcWhen") != column.recalc_when or deps != sorted(column.recalc_deps)
        ):
            after = f"when {' or '.join(column.recalc_deps)} changes"
            out.append(Drift("recalc", recalc_text(fields, cols), after))
    if column.visible_col and column.ref_table and target_cols is not None:
        have = fields.get("visibleCol")
        if have != target_cols.get(column.visible_col, {}).get("colRef"):
            shown = column_id(have, target_cols)
            before = (f"{column.ref_table}.{shown}" if shown else "another column") if have else ""
            out.append(Drift("shows", before, f"{column.ref_table}.{column.visible_col}"))
    return out


def _suggestion(name: str, drift: Drift) -> str:
    if drift.kind == "formula":
        return f"{name} has a different formula from the contract"
    if drift.kind == "recalc":
        return f"{name} should recalculate {drift.after}"
    return f"{name} should show {drift.after}"


def _check_column(
    where: str,
    column: schema.Column,
    columns: Mapping[str, Mapping[str, Mapping]],
    keep: Collection[str],
    out: Findings,
) -> None:
    name = f"{where}.{column.id}"
    fields = columns[where][column.id]
    if fields.get("type") != column.type:
        out.differences.append(
            f"{name} has type {fields.get('type')}, contract says {column.type}{IN_GRIST}"
        )
        return
    kept = name in keep
    if column.formula is not None:
        if bool(fields.get("isFormula")) != column.is_formula:
            kind = "a formula column" if column.is_formula else "a trigger-formula column"
            out.differences.append(f"{name} should be {kind}{IN_GRIST}")
        elif not str(fields.get("formula") or "").strip():
            out.differences.append(f"{name} has no formula" + (IN_GRIST if kept else ""))
    if kept:
        return
    target = columns.get(column.ref_table) if column.ref_table else None
    for d in drifts(column, fields, columns[where], target):
        if d.kind == "formula" and not d.before:  # already a difference: no formula
            continue
        # Only what changes the data BestYet shows blocks; the rest is display.
        if d.kind == "shows" or column.display_only:
            out.suggest(name, d.kind, _suggestion(name, d))
        else:
            out.differences.append(_suggestion(name, d))


def find_differences(
    tables: list[Mapping],
    columns: Mapping[str, Mapping[str, Mapping]],
    pages: Collection[str],
    keep: Collection[str] = (),
    label_key_end: date = schema.DEFAULT_LABEL_KEY_END,
) -> Findings:
    """Pure comparison. `tables` is Grist's table list, `columns` maps table id to
    {column id: fields} for the tables in the document, `pages` are non-raw page names,
    `keep` the "Table.Column" names whose formula, trigger and shown column are left alone and
    `label_key_end` the end date of the Meets.Label key."""
    out = Findings()
    ids = {t["id"]: t for t in tables}
    s = schema.SUMMARY
    page = has_page(pages, s.page)

    def table_cols(wanted: str) -> Mapping[str, Mapping] | None:
        exact, other = _find(ids, wanted)
        if other:
            out.differences.append(f"table {other!r} exists, contract says {wanted!r}{IN_GRIST}")
        elif exact is None:
            # bestyet-init creates the summary table only with its page.
            manual = IN_GRIST if wanted == s.id and page else ""
            out.differences.append(f"table {wanted!r} is missing{manual}")
        return columns.get(exact) if exact else None

    def missing_column(where: str, column: schema.Column, cols: Mapping[str, Mapping]) -> bool:
        wanted = column.id
        exact, other = _find(cols, wanted)
        if exact:
            return False
        if other:
            out.differences.append(
                f"{where}: column {other!r} exists, contract says {wanted!r}{IN_GRIST}"
            )
        elif column.display_only:  # BestYet does not read it
            out.suggest(f"{where}.{wanted}", "missing", f"{where}: column {wanted!r} is missing")
        else:
            out.differences.append(f"{where}: column {wanted!r} is missing")
        return True

    for table in schema.contract_tables(label_key_end):
        cols = table_cols(table.id)
        if cols is None:
            continue
        for column in table.columns:
            if not missing_column(table.id, column, cols):
                _check_column(table.id, column, columns, keep, out)

    cols = table_cols(s.id)
    if cols is not None:
        source = next((t for t in tables if t["id"] == s.source_table), None)
        source_ref = (source or {}).get("fields", {}).get("tableRef")
        if not source_ref or ids[s.id].get("fields", {}).get("summarySourceTable") != source_ref:
            out.differences.append(
                f"table {s.id!r} is not a summary table of {s.source_table!r}{IN_GRIST}"
            )
        summary_columns = (
            *schema.SUMMARY_GROUP_COLUMNS,
            schema.Column("count", "Int"),  # Grist's own
            *s.columns,
        )
        for column in summary_columns:
            if not missing_column(s.id, column, cols):
                _check_column(s.id, column, columns, keep, out)
    if not page:
        out.differences.append(f"page {s.page!r} is missing")
    return out


def has_page(pages: Iterable[str], name: str) -> bool:
    """Whether a page called `name` exists: case and surrounding spaces do not matter."""
    wanted = name.strip().casefold()
    return any(str(p or "").strip().casefold() == wanted for p in pages)


def page_names(client: GristClient) -> list[str]:
    """Names of the document's pages (Grist's raw data views are not pages)."""
    views = [v.get("fields") or {} for v in client.records("_grist_Views")]
    return [f["name"] for f in views if f.get("type") != "raw_data" and f.get("name") is not None]


def check_document(
    client: GristClient,
    keep: Collection[str] = (),
    label_key_end: date = schema.DEFAULT_LABEL_KEY_END,
) -> Findings:
    """Read the document (GET only) and compare it with the contract."""
    tables = client.tables()
    wanted = {t.id.lower() for t in schema.TABLES} | {schema.SUMMARY.id.lower()}
    columns = {
        t["id"]: {c["id"]: c.get("fields", {}) for c in client.columns(t["id"])}
        for t in tables
        if t["id"].lower() in wanted
    }
    return find_differences(tables, columns, page_names(client), keep, label_key_end)


def require_contract(
    client: GristClient,
    keep: Collection[str] = (),
    label_key_end: date = schema.DEFAULT_LABEL_KEY_END,
) -> list[str]:
    """Raise ContractError unless the document matches the contract; return the suggestions."""
    findings = check_document(client, keep, label_key_end)
    if findings.differences:
        raise ContractError(findings.differences)
    return findings.suggestions
