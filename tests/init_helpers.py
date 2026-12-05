"""Shared helpers for the init script tests: fake Grist set-ups, scripted answers, fault injection."""

import io
import sys
from pathlib import Path

import httpx
from fake_grist import BASE, DOC, KEY, FakeGrist

import bestyet
from bestyet import schema
from bestyet.init_grist import main
from bestyet.init_steps import column_payload

ENV = {"GRIST_URL": BASE, "GRIST_DOC_ID": DOC, "GRIST_API_KEY": KEY}
ENV_NO_DOC = {k: v for k, v in ENV.items() if k != "GRIST_DOC_ID"}
CREATE = ("--create", "--workspace", "Work")
DISCUS_SHOT = "Discus and Shot Put"
N_EVENTS = len(schema.EXAMPLE_EVENTS)
N_IMPLEMENTS = len(schema.SAMPLE_IMPLEMENTS)
DEFAULTS = {c: {"type": "Any"} for c in "ABC"}  # the columns of Grist's default table


def source_files():
    """Every Python file under src/bestyet, so new modules are covered."""
    files = sorted(Path(bestyet.__file__).parent.rglob("*.py"))
    assert files
    return files


class Stdin(io.StringIO):
    """Scripted answers; `tty` says whether it looks like a terminal."""

    def __init__(self, text="", tty=True):
        super().__init__(text)
        self.tty = tty

    def isatty(self):
        return self.tty


class Interrupting(Stdin):
    """Ctrl-C at the first question."""

    def readline(self, *args):
        raise KeyboardInterrupt


def _contract_fields(column, refs, table):
    """A column's fields as the init script leaves them: formula, triggers and names shown."""
    fields = dict(column_payload(column)["fields"])
    fields["colRef"] = refs[(table, column.id)]
    if column.recalc_deps:
        fields["recalcDeps"] = ["L", *(refs[(table, d)] for d in column.recalc_deps)]
    if column.visible_col:
        fields["visibleCol"] = refs[(column.ref_table, column.visible_col)]
    return fields


def full_tables():
    """A fully initialised document: contract tables, summary table, formulas set, names shown.
    Every column carries its `colRef` (full_fake keeps them)."""
    s = schema.SUMMARY
    source = {c.id: c for c in schema.table(s.source_table).columns}
    group = [
        schema.Column(
            g, source[g].type, ref_table=source[g].ref_table, visible_col=source[g].visible_col
        )
        for g in s.group_by
    ]
    layout = [(t.id, t.columns) for t in schema.TABLES]
    layout.append((s.id, (*group, schema.Column("count", "Int"), *s.columns)))
    refs = {}
    for table, columns in layout:
        for c in columns:
            refs[(table, c.id)] = len(refs) + 1
    return {
        table: {c.id: _contract_fields(c, refs, table) for c in columns}
        for table, columns in layout
    }


def full_fake(tables=None):
    """A fake with a fully initialised document, its example Events and its page."""
    fake = FakeGrist(tables if tables is not None else full_tables())
    if "Events" in fake.tables:
        fake.rows["Events"] = [
            {"id": i, "fields": {"Name": n, "Kind": k, "Category": c}}
            for i, (n, k, c) in enumerate(schema.EXAMPLE_EVENTS, 1)
        ]
    fake.summary_tables.add(schema.SUMMARY.id)
    fake.views[1] = schema.SUMMARY.page
    return fake


OLD_RESULT_COUNT = "len(Results.lookupRecords(Meet=$id)) - 1"  # invented, outdated formula


def drifted_tables():
    """A full document whose contract columns differ in each way the init script changes:
    a trigger's dependencies, a formula, and the column a Ref shows."""
    tables = full_tables()
    results = tables["Results"]
    results["Implement"]["recalcDeps"] = ["L", results["Event"]["colRef"]]
    tables["Meets"]["ResultCount"]["formula"] = OLD_RESULT_COUNT
    results["Meet"]["visibleCol"] = tables["Meets"]["Location"]["colRef"]
    return tables


def incomplete_fake(*, table="Meets", column=None):
    """A full document with a table (or one column of a table) missing: something to do."""
    fake = full_fake()
    if column:
        del fake.tables[table][column]
    else:
        del fake.tables[table]
    return fake


def workspace_with(*names):
    """The `workspaces` of a FakeGrist: one workspace, Work, holding documents DOC0, DOC1, ..."""
    docs = [{"id": f"DOC{i}", "name": n} for i, n in enumerate(names)]
    return {1: [{"id": 10, "name": "Work", "docs": docs}]}


def run(fake, *argv, env=ENV, yes=True):
    """Run the CLI. Adds --yes (the prompt has its own tests) unless yes=False."""
    if yes:
        argv += ("--yes",)
    return main(list(argv), env, fake.transport)


def answers_from(monkeypatch, text, tty=True):
    """Script stdin only: stdout stays captured, so the guided mode does not start."""
    monkeypatch.setattr(sys, "stdin", Stdin(text, tty=tty))


def terminal(monkeypatch, text="", tty=True):
    """Make stdin (with scripted `text`) and stdout look like a terminal (or not)."""
    monkeypatch.setattr(sys, "stdin", Stdin(text, tty=tty))
    monkeypatch.setattr(sys.stdout, "isatty", lambda: tty, raising=False)


def guided(monkeypatch, fake, answers, *argv, env=ENV_NO_DOC):
    """Run the CLI in a terminal with scripted answers (no argv: the guided start)."""
    terminal(monkeypatch, answers)
    return main(list(argv), env, fake.transport)


def intercept(fake, hook):
    """Route requests through hook(request) first: a response replaces the fake's answer."""
    orig = fake.handle

    def handle(request):
        response = hook(request)
        return orig(request) if response is None else response

    fake.transport = httpx.MockTransport(handle)


def server_error(fake, when):
    """Answer HTTP 500 to the requests for which when(request) is true."""
    intercept(fake, lambda r: httpx.Response(500, json={"error": "boom"}) if when(r) else None)


def before_nth_get(fake, suffix, n, action):
    """Call action() just before the nth GET of a path ending in suffix is answered."""
    seen = []

    def hook(request):
        if request.method == "GET" and request.url.path.endswith(suffix):
            seen.append(1)
            if len(seen) == n:
                action()

    intercept(fake, hook)


def reply(status, error="denied"):
    """A transport answering every request with an HTTP error."""
    return httpx.MockTransport(lambda request: httpx.Response(status, json={"error": error}))


def event_names(fake):
    return [r["fields"]["Name"] for r in fake.rows.get("Events", [])]


def implement_rows(fake, samples):
    """Implements rows for the given sample tuples, resolving the Event ids in the fake."""
    ids = {r["fields"]["Name"]: r["id"] for r in fake.rows["Events"]}
    return [
        {"id": i, "fields": {"Event": ids[e], "Grade": g, "Division": d, "Weight": w}}
        for i, (e, g, d, w) in enumerate(samples, 1)
    ]


def rename_table(tables):
    """A case-only clash: the Meets table is called meets."""
    tables["meets"] = tables.pop("Meets")


def rename_column(tables):
    """A case-only clash: the Athletes column Name is called name."""
    tables["Athletes"]["name"] = tables["Athletes"].pop("Name")
