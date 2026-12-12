"""The page and `/health` while the Grist document cannot be used, and recovery from it."""

import threading

import httpx
import pytest
from app_fixtures import CONFIG
from fake_grist import DOC, KEY

from bestyet import create_app, status
from bestyet.check import IN_GRIST

HOST = "grist.example.test"
NOT_SAVED = "BestYet-Not-Saved"


class Switch(httpx.BaseTransport):
    """The fake Grist, or whatever `answer` does instead of it. Counts the calls made."""

    def __init__(self, fake):
        self.fake, self.answer, self.calls = fake, None, 0

    def handle_request(self, request):
        self.calls += 1
        if self.answer:
            return self.answer(request)
        return self.fake.handle(request)


def refuse(request):
    raise httpx.ConnectError("refused", request=request)


@pytest.fixture
def switch(fake):
    return Switch(fake)


@pytest.fixture
def app(switch):
    """An app that checked a good document at startup; tests then check again by hand."""
    app = create_app(CONFIG, transport=switch)
    yield app
    app.extensions["bestyet_monitor"].stop()


def check(app):
    app.extensions["bestyet_monitor"].check()


def health(app):
    return app.test_client().get("/health").status_code


def status_answer(code):
    return lambda request: httpx.Response(code, json={"error": "no"})


def time_out(request):
    raise httpx.ReadTimeout("slow", request=request)


TRANSIENT = [refuse, time_out, status_answer(429), status_answer(500), status_answer(503)]


def assert_says_nothing_private(text):
    assert not any(secret in text for secret in (KEY, DOC, HOST, "Bearer", "Traceback"))


def test_unreachable_at_startup_the_app_starts_and_says_so(switch, caplog):
    switch.answer = refuse
    app = create_app(CONFIG, transport=switch)
    web = app.test_client()
    health = web.get("/health")
    assert health.status_code == 503
    assert health.json == {
        "status": "error",
        "reason": "BestYet can't reach Grist. Check that Grist is running and GRIST_URL is right.",
    }
    page = web.get("/")
    assert page.status_code == 503 and "BestYet can&#39;t reach Grist." in page.text
    assert page.headers["Cache-Control"] == "no-store"
    for text in (health.text, page.text, caplog.text):
        assert_says_nothing_private(text)


@pytest.mark.parametrize(
    "answer, reason",
    [
        (lambda r: httpx.Response(401, json={"error": KEY}), "rejected the API key (HTTP 401)"),
        (lambda r: httpx.Response(403, json={"error": "no"}), "denied access"),
        (lambda r: httpx.Response(404, json={"error": "no"}), "could not find the document"),
        (lambda r: httpx.Response(500, json={"error": DOC + " " + HOST}), "(HTTP 500)"),
        (lambda r: httpx.Response(302, headers={"Location": "/x"}), "did not answer as expected"),
        (lambda r: httpx.Response(200, text="<html>"), "did not answer as expected"),
        (lambda r: httpx.Response(200, json={}), "could not check the Grist document"),
    ],
)
def test_grist_failures_are_told_in_fixed_words(app, switch, caplog, answer, reason):
    switch.answer = answer
    check(app)
    check(app)  # a passing error counts the second time
    health = app.test_client().get("/health")
    page = app.test_client().get("/meets")
    assert health.status_code == page.status_code == 503
    assert reason in health.json["reason"]
    for text in (health.text, page.text, caplog.text):
        assert_says_nothing_private(text)


@pytest.mark.parametrize(
    "path", ["/", "/meets", "/meets/new", "/meets/1", "/meets/1/add", "/results/1/edit", "/nope"]
)
def test_every_page_says_what_is_wrong_and_reads_nothing(app, switch, fake, path):
    del fake.tables["Results"]["Mark"]
    check(app)
    calls = switch.calls
    response = app.test_client().get(path)
    assert response.status_code == 503
    assert "needs - 1 difference:" in response.text
    assert "To fix it, run <code>bestyet-init</code>." in response.text
    assert "Not saved." not in response.text
    assert NOT_SAVED not in response.headers
    assert switch.calls == calls  # no request waits on Grist
    assert app.test_client().get("/health").status_code == 503
    assert switch.calls == calls


@pytest.mark.parametrize(
    "path",
    ["/meets/new", "/meets/1/edit", "/meets/1/add", "/results/1/edit", "/results/1/delete"],
)
def test_a_form_is_refused_and_nothing_is_written(app, switch, fake, path):
    fake.tables["Results"]["IsPB"]["formula"] = "True"
    check(app)
    calls = switch.calls
    data = {"name": "Demo Meet 9", "date": "2026-05-01", "event": "1", "mark": "13.45"}
    response = app.test_client().post(f"{path}?athlete=1", data=data)
    assert response.status_code == 503
    assert response.headers[NOT_SAVED] == "1"
    assert "Not saved." in response.text
    assert switch.calls == calls and fake.writes == []


def test_the_static_files_are_still_served(app, switch):
    switch.answer = status_answer(401)
    check(app)
    response = app.test_client().get("/static/app.css")
    assert response.status_code == 200
    response.close()


def test_a_fixed_document_works_again_and_changes_are_logged_once(app, fake, caplog):
    mark = fake.tables["Results"].pop("Mark")
    check(app)
    check(app)
    assert caplog.text.count("does not match the BestYet contract") == 1
    fake.tables["Results"]["Mark"] = mark
    check(app)
    web = app.test_client()
    assert web.get("/health").json == {"status": "ok"}
    assert web.get("/meets").status_code == 200
    assert "The Grist document can be used again." in caplog.text


def test_the_meet_tip_follows_the_latest_check(app, fake):
    label = fake.tables["Meets"].pop("Label")
    check(app)
    web = app.test_client()
    assert "The Grist document needs an update" in web.get("/meets").text
    fake.tables["Meets"]["Label"] = label
    check(app)
    assert "The Grist document needs an update" not in web.get("/meets").text


def test_it_checks_again_by_itself(switch, monkeypatch):
    monkeypatch.setattr(status, "RECHECK_SECONDS", 0.01)
    switch.answer = refuse
    app = create_app(CONFIG, transport=switch)
    monitor = app.extensions["bestyet_monitor"]
    recovered = threading.Event()
    real_check = monitor.check

    def check_and_tell():
        real_check()
        if monitor.problem is None:
            recovered.set()

    monkeypatch.setattr(monitor, "check", check_and_tell)
    try:
        switch.answer = None
        assert recovered.wait(5)
        assert app.test_client().get("/health").status_code == 200
    finally:
        monitor.stop()


def test_a_request_does_not_wait_for_a_check_in_progress(app, switch):
    switch.answer = status_answer(401)
    check(app)
    asked, release = threading.Event(), threading.Event()

    def hang(request):
        asked.set()
        release.wait(5)
        return refuse(request)

    switch.answer = hang
    checking = threading.Thread(target=check, args=(app,))
    checking.start()
    try:
        assert asked.wait(5)
        calls = switch.calls
        web = app.test_client()
        assert web.get("/health").status_code == 503
        assert web.get("/").status_code == 503
        assert checking.is_alive() and switch.calls == calls
    finally:
        release.set()
        checking.join()


@pytest.mark.parametrize("answer", TRANSIENT)
def test_one_passing_failure_after_a_good_check_changes_nothing(app, switch, caplog, answer):
    switch.answer = answer
    check(app)
    assert "Not shown unless the next check fails too." in caplog.text
    assert_says_nothing_private(caplog.text)
    switch.answer = None
    assert health(app) == 200
    assert app.test_client().get("/meets").status_code == 200


@pytest.mark.parametrize("answer", TRANSIENT)
def test_two_passing_failures_in_a_row_show_the_failure(app, switch, answer):
    switch.answer = answer
    check(app)
    check(app)
    assert health(app) == 503


def test_a_good_check_between_two_failures_starts_the_count_again(app, switch):
    for answer in (refuse, None, refuse):
        switch.answer = answer
        check(app)
    assert health(app) == 200


def test_once_failing_one_good_check_recovers_and_the_next_miss_is_let_pass(app, switch):
    switch.answer = refuse
    check(app)
    check(app)
    switch.answer = None
    check(app)
    assert health(app) == 200
    switch.answer = refuse
    check(app)
    assert health(app) == 200


@pytest.mark.parametrize("code", [401, 403, 404])
def test_other_failures_show_at_once(app, switch, code):
    switch.answer = status_answer(code)
    check(app)
    assert health(app) == 503


def test_a_contract_failure_shows_at_once_after_a_miss(app, switch, fake):
    switch.answer = refuse
    check(app)
    switch.answer = None
    del fake.tables["Results"]["Mark"]
    check(app)
    assert health(app) == 503


def test_an_unexpected_error_logs_where_it_was_raised_without_its_message(app, switch, caplog):
    def explode(request):
        raise RuntimeError(f"{KEY} {DOC} {HOST}")

    switch.answer = explode
    check(app)
    assert health(app) == 503
    assert "RuntimeError raised at:" in caplog.text and "in explode" in caplog.text
    assert not any(secret in caplog.text for secret in (KEY, DOC, HOST))


@pytest.mark.parametrize("code, name", [(401, "GRIST_API_KEY"), (404, "GRIST_DOC_ID"), (500, None)])
def test_the_page_leads_in_plain_words_and_keeps_the_rest_for_admins(app, switch, code, name):
    switch.answer = status_answer(code)
    check(app)
    check(app)
    page = app.test_client().get("/").text
    plain, admins = page.split('<section class="admins"')
    assert "BestYet isn’t working right now" in plain
    assert "Grist" not in plain.split("<header>")[1]
    assert "For admins" in admins and f"(HTTP {code})" in admins
    if name:
        assert f"Check <code>{name}</code>." in admins


def test_names_are_code_on_the_page_only(app, fake, caplog):
    del fake.tables["Results"]["Mark"]
    check(app)
    reason = app.test_client().get("/health").json["reason"]
    assert reason.endswith("needs. To fix it, run bestyet-init.")
    for text in (reason, caplog.text):
        assert "`" not in text and "<code>" not in text


def test_text_is_escaped_before_names_are_marked():
    assert status.as_code("<b> GRIST_URL") == "&lt;b&gt; <code>GRIST_URL</code>"


AUTO, MANUAL = "Results: column 'Mark' is missing", "Events.Kind has type Text" + IN_GRIST


@pytest.mark.parametrize(
    "differences, count, todo, unlisted",
    [
        (
            [AUTO],
            "1 difference",
            "To fix it, run bestyet-init.",
            "To fix it, run bestyet-init.",
        ),
        (
            [AUTO, AUTO],
            "2 differences",
            "To fix them, run bestyet-init.",
            "To fix it, run bestyet-init.",
        ),
        (
            [MANUAL],
            "1 difference",
            "To fix it, edit the document in Grist.",
            "To fix it, edit the document in Grist.",
        ),
        (
            [MANUAL, MANUAL],
            "2 differences",
            "To fix them, edit the document in Grist.",
            "To fix it, edit the document in Grist.",
        ),
        (
            [AUTO, MANUAL],
            "2 differences",
            (
                "For the ones marked (fix in Grist), edit the document in Grist. "
                "For the others, run bestyet-init."
            ),
            "To fix it, run bestyet-init and edit the document in Grist.",
        ),
    ],
)
def test_the_wording_agrees_with_the_findings(differences, count, todo, unlisted):
    problem = status.contract_problem(differences)
    what = "The Grist document isn't set up the way BestYet needs"
    assert problem.statement == f"{what} - {count}:"
    assert problem.todo == todo
    assert problem.reason == f"{what}. {unlisted}"
