import dataclasses
from datetime import date

import httpx
import pytest
from fake_grist import BASE, DOC, KEY, FakeGrist
from init_helpers import ENV, run, source_files

from bestyet import StartupError, create_app, schema
from bestyet.check import (
    FIX_HINT,
    MEET_LABEL_SUGGESTION,
    MEET_LABEL_TIP,
    ContractError,
    check_document,
    fix_hint,
    has_page,
    keep_warnings,
    page_names,
    require_contract,
)
from bestyet.config import Config
from bestyet.grist import GristClient
from bestyet.init_grist import main

CONFIG = Config.from_env(ENV)


def initialised():
    """A document the init script has fully set up (through the fake)."""
    fake = FakeGrist(new_doc_tables={})
    run(fake, "--create", "--workspace", "Work")
    fake.tables.pop("Table1", None)
    return fake


def findings(fake, keep=(), end=schema.DEFAULT_LABEL_KEY_END):
    with GristClient(BASE, DOC, CONFIG.grist_api_key, transport=fake.transport) as client:
        return check_document(client, keep, end)


def differences(fake):
    """The differences, with no suggestions alongside."""
    found = findings(fake)
    assert found.suggestions == []
    return found.differences


def suggestions(fake, keep=()):
    """The suggestions, with no differences alongside."""
    found = findings(fake, keep)
    assert found.differences == []
    return found.suggestions


def test_initialised_document_passes():
    assert differences(initialised()) == []


def test_missing_column_is_named():
    fake = initialised()
    del fake.tables["Results"]["Mark"]
    assert differences(fake) == ["Results: column 'Mark' is missing"]


def test_every_difference_is_reported():
    fake = initialised()
    del fake.tables["Results"]["Mark"]
    del fake.tables["Athletes"]["Grade"]
    del fake.tables["Meets"]
    fake.tables["Events"]["Kind"]["type"] = "Text"
    found = differences(fake)
    assert "Results: column 'Mark' is missing" in found
    assert "Athletes: column 'Grade' is missing" in found
    assert "table 'Meets' is missing" in found
    assert "Events.Kind has type Text, contract says Choice (fix in Grist)" in found
    assert len(found) == 4


def test_missing_events_category_is_named():
    fake = initialised()
    del fake.tables["Events"]["Category"]
    assert differences(fake) == ["Events: column 'Category' is missing"]


def test_missing_division_column_is_named_and_labels_are_not_checked():
    fake = initialised()
    del fake.tables["Athletes"]["Division"]
    fake.tables["Results"]["Division"]["label"] = "Something else"
    assert differences(fake) == ["Athletes: column 'Division' is missing"]


def test_missing_table_does_not_also_report_its_columns():
    fake = initialised()
    del fake.tables["Implements"]
    assert differences(fake) == ["table 'Implements' is missing"]


def test_case_only_names_are_differences():
    fake = initialised()
    fake.tables["Results"]["mark"] = fake.tables["Results"].pop("Mark")
    fake.tables["athletes"] = fake.tables.pop("Athletes")
    assert differences(fake) == [
        "table 'athletes' exists, contract says 'Athletes' (fix in Grist)",
        "Results: column 'mark' exists, contract says 'Mark' (fix in Grist)",
    ]


def test_missing_summary_table_and_page_are_named():
    fake = initialised()
    del fake.tables[schema.SUMMARY.id]
    fake.summary_tables.clear()
    fake.views.clear()
    assert differences(fake) == [
        f"table {schema.SUMMARY.id!r} is missing",
        f"page {schema.SUMMARY.page!r} is missing",
    ]


def test_missing_page_alone_and_missing_best_column():
    fake = initialised()
    fake.views.clear()
    del fake.tables[schema.SUMMARY.id]["Best"]
    assert differences(fake) == [
        f"{schema.SUMMARY.id}: column 'Best' is missing",
        f"page {schema.SUMMARY.page!r} is missing",
    ]


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("Meets", "ResultCount"),
        ("Results", "IsNewPB"),
        (schema.SUMMARY.id, "BestDate"),
        (schema.SUMMARY.id, "BestMeet"),
    ],
)
def test_a_missing_pb_detail_column_fails_the_check(table, column):
    fake = initialised()
    assert differences(fake) == []
    del fake.tables[table][column]
    assert differences(fake) == [f"{table}: column {column!r} is missing"]


def test_best_meet_should_show_meet_names():
    fake = initialised()
    del fake.tables[schema.SUMMARY.id]["BestMeet"]["visibleCol"]
    assert suggestions(fake) == [f"{schema.SUMMARY.id}.BestMeet should show Meets.Name"]


def test_raw_data_view_is_not_a_page():
    fake = initialised()
    fake.views.clear()
    fake.views[1] = schema.SUMMARY.page
    orig = fake.doc

    def doc(method, rest, body):
        response = orig(method, rest, body)
        if rest == "tables/_grist_Views/records":
            records = [{"id": 1, "fields": {"name": schema.SUMMARY.page, "type": "raw_data"}}]
            return type(response)(200, json={"records": records})
        return response

    fake.doc = doc
    assert differences(fake) == [f"page {schema.SUMMARY.page!r} is missing"]


@pytest.mark.parametrize(
    "name", ["Personal bests", "personal bests", " PERSONAL BESTS ", "Personal Bests"]
)
def test_page_name_matches_ignoring_case_and_spaces(name, capsys):
    fake = initialised()
    fake.views.clear()
    fake.views[1] = name
    assert differences(fake) == []
    assert main(["--check"], ENV, fake.transport) == 0


def test_page_with_another_name_is_missing():
    fake = initialised()
    fake.views.clear()
    fake.views[1] = "Personal best"
    assert differences(fake) == [f"page {schema.SUMMARY.page!r} is missing"]


def test_plain_table_with_the_summary_name_is_not_a_summary_table():
    fake = initialised()
    fake.summary_tables.clear()
    assert differences(fake) == [
        f"table {schema.SUMMARY.id!r} is not a summary table of 'Results' (fix in Grist)"
    ]


def test_formula_kind_type_and_missing_formula_are_differences():
    fake = initialised()
    results = fake.tables["Results"]
    results["Value"]["formula"] = " "
    results["IsPB"]["isFormula"] = False
    results["Grade"]["isFormula"] = True
    results["Date"]["type"] = "Any"
    results["Date"]["formula"] = "0"  # its type differs: no suggestion as well
    assert findings(fake).differences == [
        "Results.Grade should be a trigger-formula column (fix in Grist)",
        "Results.Value has no formula",
        "Results.Date has type Any, contract says Date (fix in Grist)",
        "Results.IsPB should be a formula column (fix in Grist)",
    ]
    assert findings(fake).suggestions == []


def test_a_different_formula_or_trigger_is_a_difference_for_bestyet_init():
    fake = initialised()
    fake.tables["Meets"]["ResultCount"]["formula"] = "0"
    results = fake.tables["Results"]
    results["Grade"]["recalcDeps"] = ["L", fake.ref("Results", "Event")]
    del results["Implement"]["recalcDeps"]
    fake.tables[schema.SUMMARY.id]["Best"]["formula"] = "None"
    assert differences(fake) == [
        "Meets.ResultCount has a different formula from the contract",
        "Results.Grade should recalculate when Athlete changes",
        "Results.Implement should recalculate when Event or Division changes",
        f"{schema.SUMMARY.id}.Best has a different formula from the contract",
    ]
    assert fix_hint(differences(fake)) == FIX_HINT


def test_a_shown_column_is_a_suggestion():
    fake = initialised()
    results = fake.tables["Results"]
    del results["Athlete"]["visibleCol"]
    results["Event"]["visibleCol"] = fake.ref("Events", "Kind")
    del fake.tables[schema.SUMMARY.id]["Event"]["visibleCol"]
    assert suggestions(fake) == [
        "Results.Athlete should show Athletes.Name",
        "Results.Event should show Events.Name",
        f"{schema.SUMMARY.id}.Event should show Events.Name",
    ]


def test_a_display_only_formula_is_a_suggestion(monkeypatch):
    meets = schema.table("Meets")
    columns = tuple(
        dataclasses.replace(c, display_only=True) if c.id == "ResultCount" else c
        for c in meets.columns
    )
    tables = tuple(
        dataclasses.replace(t, columns=columns) if t.id == "Meets" else t for t in schema.TABLES
    )
    monkeypatch.setattr(schema, "TABLES", tables)
    fake = initialised()
    fake.tables["Meets"]["ResultCount"]["formula"] = "0"
    assert suggestions(fake) == ["Meets.ResultCount has a different formula from the contract"]


def test_only_the_meet_label_is_display_only():
    columns = [(t.id, c) for t in schema.TABLES for c in t.columns]
    columns += [(schema.SUMMARY.id, c) for c in schema.SUMMARY.columns]
    assert [f"{t}.{c.id}" for t, c in columns if c.display_only] == ["Meets.Label"]


def old_document():
    """A document set up before the meet label: no Meets.Label, the picker shows Meets.Name."""
    fake = initialised()
    del fake.tables["Meets"]["Label"]
    fake.tables["Results"]["Meet"]["visibleCol"] = fake.ref("Meets", "Name")
    return fake


def test_an_older_document_passes_with_the_meet_label_tip_once():
    assert suggestions(old_document()) == [MEET_LABEL_SUGGESTION]


def test_a_missing_meet_label_is_the_tip():
    fake = initialised()
    del fake.tables["Meets"]["Label"]
    assert suggestions(fake) == [MEET_LABEL_SUGGESTION]


@pytest.mark.parametrize("shown", ["Name", "Location", None])
def test_a_meet_picker_not_showing_the_label_is_the_tip(shown):
    fake = initialised()
    meet = fake.tables["Results"]["Meet"]
    meet["visibleCol"] = fake.ref("Meets", shown) if shown else 0
    assert suggestions(fake) == [MEET_LABEL_SUGGESTION]


def test_a_different_meet_label_formula_is_a_suggestion():
    fake = initialised()
    fake.tables["Meets"]["Label"]["formula"] = "$Name"
    assert suggestions(fake) == ["Meets.Label has a different formula from the contract"]


def test_the_label_formula_follows_the_key_end_setting():
    end = date(2150, 1, 1)
    fake = initialised()
    assert findings(fake, end=end).suggestions == [
        "Meets.Label has a different formula from the contract"
    ]
    fake.tables["Meets"]["Label"]["formula"] = schema.label_formula(end)
    assert findings(fake, end=end) == findings(initialised())


def test_a_kept_meet_picker_gets_no_tip():
    fake = initialised()
    fake.tables["Results"]["Meet"]["visibleCol"] = fake.ref("Meets", "Name")
    assert findings(fake, keep=["Results.Meet"]) == findings(initialised())


def test_a_meet_label_differing_in_case_is_a_difference():
    fake = initialised()
    fake.tables["Meets"]["label"] = fake.tables["Meets"].pop("Label")
    assert "Meets: column 'label' exists, contract says 'Label' (fix in Grist)" in (
        findings(fake).differences
    )


def test_a_wrong_kind_column_still_gets_its_shown_column_suggestion():
    fake = initialised()
    best_meet = fake.tables[schema.SUMMARY.id]["BestMeet"]
    best_meet["isFormula"] = False
    best_meet["visibleCol"] = fake.ref("Meets", "Date")
    found = findings(fake)
    assert found.differences == [
        f"{schema.SUMMARY.id}.BestMeet should be a formula column (fix in Grist)"
    ]
    assert found.suggestions == [f"{schema.SUMMARY.id}.BestMeet should show Meets.Name"]


def test_kept_columns_are_not_suggested():
    fake = initialised()
    fake.tables["Meets"]["ResultCount"]["formula"] = "0"
    fake.tables["Results"]["Event"]["visibleCol"] = fake.ref("Events", "Kind")
    assert suggestions(fake, keep=["Meets.ResultCount"]) == [
        "Results.Event should show Events.Name"
    ]
    assert suggestions(fake, keep=["Meets.ResultCount", "Results.Event"]) == []


def test_a_kept_column_with_no_formula_is_fixed_in_grist():
    fake = initialised()
    fake.tables["Results"]["Grade"]["formula"] = ""
    found = findings(fake, ["Results.Grade"])
    assert found.differences == ["Results.Grade has no formula (fix in Grist)"]


def test_unknown_keep_entries_are_warned_about():
    assert keep_warnings(
        ["Results.Meet", "Results.Mark", "Nope.X", schema.SUMMARY.id + ".Event"]
    ) == [
        f"BESTYET_KEEP_COLUMNS: {name!r} is not a BestYet column with a formula or a shown "
        "column; ignored"
        for name in ("Results.Mark", "Nope.X")
    ]


@pytest.mark.parametrize(
    ("differences", "hint"),
    [
        (["a"], "To fix them, run bestyet-init: it shows its plan before changing anything."),
        (["a (fix in Grist)"], "bestyet-init does not change these: fix them in Grist."),
        (["a", "b (fix in Grist)"], "Fix the ones marked (fix in Grist); for the others, run"),
    ],
)
def test_the_fix_hint_sends_each_difference_to_init_or_grist(differences, hint):
    assert fix_hint(differences).startswith(hint)


def test_unrelated_tables_and_extra_columns_are_ignored():
    fake = initialised()
    fake.tables["Notes"] = {"Text": {"type": "Text"}}
    fake.tables["Results"]["Extra"] = {"type": "Text"}
    assert differences(fake) == []


def test_check_only_reads():
    fake = initialised()
    fake.writes.clear()
    differences(fake)
    assert fake.writes == []


# CLI.


def test_cli_check_passes(capsys):
    fake = initialised()
    assert main(["--check"], ENV, fake.transport) == 0
    assert "matches the BestYet contract: no differences" in capsys.readouterr().out


def test_cli_check_lists_every_difference_and_fails(capsys):
    fake = initialised()
    del fake.tables["Results"]["Mark"]
    del fake.tables[schema.SUMMARY.id]
    fake.views.clear()
    fake.writes.clear()
    assert main(["--check"], ENV, fake.transport) == 1
    captured = capsys.readouterr()
    assert "3 differences" in captured.out
    assert "To fix them, run bestyet-init: it shows its plan" in captured.out
    assert "the document has 3 differences from the contract" in captured.err
    assert "Results: column 'Mark' is missing" in captured.out
    assert f"table {schema.SUMMARY.id!r} is missing" in captured.out
    assert f"page {schema.SUMMARY.page!r} is missing" in captured.out
    assert KEY not in captured.out + captured.err
    assert fake.writes == []


def test_cli_check_lists_suggestions_and_passes(capsys):
    fake = initialised()
    capsys.readouterr()
    fake.tables["Results"]["Event"]["visibleCol"] = fake.ref("Events", "Kind")
    assert main(["--check"], ENV, fake.transport) == 0
    assert capsys.readouterr().out == (
        "The document matches the BestYet contract: no differences.\n\n"
        "Suggestions:\n"
        "  - Results.Event should show Events.Name\n"
        "To apply them, run bestyet-init: it shows its plan before changing anything. To keep "
        "a column as it is, list it in BESTYET_KEEP_COLUMNS.\n"
    )


def test_cli_check_fails_on_a_different_formula(capsys):
    fake = initialised()
    capsys.readouterr()
    fake.tables["Meets"]["ResultCount"]["formula"] = "0"
    assert main(["--check"], ENV, fake.transport) == 1
    captured = capsys.readouterr()
    assert captured.out == (
        "The Grist document does not match the BestYet contract (1 difference):\n"
        "  - Meets.ResultCount has a different formula from the contract\n"
        f"{FIX_HINT}\n"
    )


def test_cli_check_lists_suggestions_under_differences_and_fails(capsys):
    fake = initialised()
    capsys.readouterr()
    del fake.tables["Results"]["Mark"]
    fake.tables["Results"]["Event"]["visibleCol"] = fake.ref("Events", "Kind")
    env = {**ENV, "BESTYET_KEEP_COLUMNS": "Meets.Nope"}
    assert main(["--check"], env, fake.transport) == 1
    out = capsys.readouterr().out
    assert out.startswith("warning: BESTYET_KEEP_COLUMNS: 'Meets.Nope' is not")
    assert "(1 difference):\n  - Results: column 'Mark' is missing\nTo fix them" in out
    assert "\n\nSuggestions:\n  - Results.Event should show Events.Name" in out


@pytest.mark.parametrize(
    "flag",
    [["--create", "--workspace", "Work"], ["--dry-run"], ["--yes"], ["--allow-existing-tables"]],
)
def test_cli_check_rejects_write_options(flag, capsys):
    with pytest.raises(SystemExit):
        main(["--check", *flag], ENV, initialised().transport)
    assert "read-only" in capsys.readouterr().err


def test_cli_check_needs_a_document_id(capsys):
    env = {k: v for k, v in ENV.items() if k != "GRIST_DOC_ID"}
    assert main(["--check"], env, initialised().transport) == 1
    assert "GRIST_DOC_ID" in capsys.readouterr().err


def test_cli_check_grist_failure_is_one_line(capsys):
    fake = initialised()
    fake.fail_on = "/tables"
    assert main(["--check"], ENV, fake.transport) == 1
    err = capsys.readouterr().err
    assert err.startswith("error:") and KEY not in err


# App startup.


def test_require_contract_raises_with_all_differences():
    fake = initialised()
    del fake.tables["Results"]["Mark"]
    del fake.tables["Athletes"]
    client = GristClient(BASE, DOC, CONFIG.grist_api_key, transport=fake.transport)
    with client, pytest.raises(ContractError) as e:
        require_contract(client)
    assert len(e.value.differences) == 2
    assert "2 differences" in str(e.value)


def test_app_starts_on_a_matching_document():
    app = create_app(CONFIG, transport=initialised().transport)
    assert app.test_client().get("/health").status_code == 200


def test_the_check_waits_15_s_a_call_and_requests_5_s(monkeypatch):
    waits = []
    monkeypatch.setattr(
        "bestyet.status.require_contract",
        lambda client, *_: waits.append(client._http.timeout) or [],
    )
    app = create_app(CONFIG, transport=initialised().transport)
    assert waits == [httpx.Timeout(15.0)]
    assert app.extensions["bestyet_data"]._client._http.timeout == httpx.Timeout(5.0)


NOT_SET_UP = "The Grist document isn't set up the way BestYet needs."


def failing(fake, caplog):
    """The reason `/health` gives and the log, for a document that fails the check."""
    app = create_app(CONFIG, transport=fake.transport)
    response = app.test_client().get("/health")
    assert response.status_code == 503 and response.json["status"] == "error"
    page = app.test_client().get("/")
    assert page.status_code == 503
    for text in (response.text, page.text, caplog.text):
        assert KEY not in text and DOC not in text
    return response.json["reason"], page.text, caplog.text


def test_app_shows_a_mismatch_instead_of_the_app(caplog):
    fake = initialised()
    del fake.tables["Results"]["Mark"]
    reason, page, logged = failing(fake, caplog)
    assert reason == f"{NOT_SET_UP} To fix it, run bestyet-init."
    assert "Results: column &#39;Mark&#39; is missing" in page
    assert "Results: column 'Mark' is missing" in logged


def test_app_points_to_the_init_script_without_the_summary_table(caplog):
    fake = initialised()
    del fake.tables[schema.SUMMARY.id]
    fake.views.clear()  # with the page there, the summary table needs a fix in Grist
    reason, page, _ = failing(fake, caplog)
    assert f"table &#39;{schema.SUMMARY.id}&#39; is missing" in page
    assert reason == f"{NOT_SET_UP} To fix it, run bestyet-init."


def test_app_says_which_differences_to_fix_in_grist(caplog):
    fake = initialised()
    fake.tables["Events"]["Kind"]["type"] = "Text"
    reason, page, _ = failing(fake, caplog)
    assert "Events.Kind has type Text, contract says Choice (fix in Grist)" in page
    assert reason == f"{NOT_SET_UP} To fix it, edit the document in Grist."


def test_app_starts_with_suggestions_and_logs_them(caplog):
    fake = initialised()
    fake.tables["Results"]["Event"]["visibleCol"] = fake.ref("Events", "Kind")
    config = Config.from_env({**ENV, "BESTYET_KEEP_COLUMNS": "Results.Nope"})
    app = create_app(config, transport=fake.transport)
    assert app.test_client().get("/health").status_code == 200
    logged = caplog.text
    assert "Suggestions:\n  - Results.Event should show Events.Name" in logged
    assert "To apply them, run bestyet-init" in logged
    assert "BESTYET_KEEP_COLUMNS: 'Results.Nope' is not a BestYet column" in logged
    assert KEY not in logged


def test_cli_check_on_an_older_document_shows_the_tip_and_passes(capsys):
    fake = old_document()
    capsys.readouterr()
    assert main(["--check"], ENV, fake.transport) == 0
    assert f"Suggestions:\n  - {MEET_LABEL_SUGGESTION}\n" in capsys.readouterr().out


def test_app_starts_on_an_older_document_and_shows_the_tip(caplog):
    fake = old_document()
    fake.writes.clear()
    app = create_app(CONFIG, transport=fake.transport)
    assert f"Suggestions:\n  - {MEET_LABEL_SUGGESTION}" in caplog.text
    assert "To apply them, run bestyet-init" in caplog.text  # what the screen sends admins to
    page = app.test_client().get("/meets")
    assert page.status_code == 200
    assert (
        '<p class="note tip">The Grist document needs an update. See the app log for details.</p>'
        in page.text
    )
    assert fake.writes == []


def test_app_checks_the_label_formula_built_from_the_setting(caplog):
    config = Config.from_env({**ENV, "BESTYET_LABEL_KEY_END": "2150-01-01"})
    create_app(config, transport=initialised().transport)
    assert "Meets.Label has a different formula from the contract" in caplog.text


def test_the_meets_screen_has_no_tip_for_other_suggestions():
    fake = initialised()
    fake.tables["Results"]["Event"]["visibleCol"] = fake.ref("Events", "Kind")
    page = create_app(CONFIG, transport=fake.transport).test_client().get("/meets")
    assert page.status_code == 200 and MEET_LABEL_TIP not in page.text


def test_app_shows_a_different_formula(caplog):
    fake = initialised()
    fake.tables["Results"]["IsPB"]["formula"] = "True"
    reason, page, _ = failing(fake, caplog)
    assert "Results.IsPB has a different formula from the contract" in page
    assert reason == f"{NOT_SET_UP} To fix it, run bestyet-init."


def test_app_logs_nothing_for_a_kept_column(caplog):
    fake = initialised()
    fake.tables["Meets"]["ResultCount"]["formula"] = "0"
    config = Config.from_env({**ENV, "BESTYET_KEEP_COLUMNS": " Meets.ResultCount , "})
    assert config.keep_columns == ("Meets.ResultCount",)
    create_app(config, transport=fake.transport)
    assert "Suggestions" not in caplog.text and "BESTYET_KEEP_COLUMNS" not in caplog.text


def test_app_startup_loads_config_from_the_environment(monkeypatch):
    for k in ("GRIST_URL", "GRIST_DOC_ID", "GRIST_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir("/")  # no dev .env here
    with pytest.raises(StartupError) as e:
        create_app()
    assert "GRIST_URL is missing" in e.value.format_message()


def test_app_and_script_have_no_test_name_logic():
    for path in source_files():
        assert "TEST" not in path.read_text(), path.name


@pytest.mark.parametrize(
    "pages, expected",
    [
        (["Personal Bests"], True),
        (["Personal bests"], True),
        (["  personal BESTS\t"], True),
        (["Other", None, "", 5, "Personal Bests"], True),
        (["Personal Bests", "Personal Bests"], True),
        (["Personal  Bests"], False),  # inner whitespace differs
        (["PersonalBests"], False),
        ([None, "", 5], False),
        ([], False),
    ],
)
def test_has_page(pages, expected):
    assert has_page(pages, "Personal Bests") is expected


def test_page_names_tolerates_malformed_views():
    fake = initialised()
    orig = fake.doc

    def doc(method, rest, body):
        response = orig(method, rest, body)
        if rest == "tables/_grist_Views/records":
            records = [
                {"id": 1},
                {"id": 2, "fields": None},
                {"id": 3, "fields": {"type": "raw_data", "name": "Raw"}},
                {"id": 4, "fields": {}},
                {"id": 5, "fields": {"name": "Personal bests"}},
            ]
            return type(response)(200, json={"records": records})
        return response

    fake.doc = doc
    with GristClient(BASE, DOC, CONFIG.grist_api_key, transport=fake.transport) as client:
        assert page_names(client) == ["Personal bests"]
