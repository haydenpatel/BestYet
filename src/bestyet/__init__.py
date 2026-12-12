"""BestYet: a small mobile web app in front of a Grist document."""

from urllib.parse import urlsplit

import click
import httpx
from flask import Flask, abort, redirect, render_template, request, url_for

from bestyet import assets, dates, errors, marks, meet_form, meets, pbs, result_form
from bestyet.check import MEET_LABEL_SUGGESTION, MEET_LABEL_TIP, keep_warnings
from bestyet.config import Config, ConfigError
from bestyet.data import Data, Meet, Result, current_data
from bestyet.grist import REQUEST_TIMEOUT, GristClient, GristError
from bestyet.status import Monitor, as_code

LABEL_MOST = 60  # characters of a deleted result's description kept in the address
NOT_SAVED_HEADER = "BestYet-Not-Saved"  # a form refused while the document cannot be used


class StartupError(click.ClickException):
    """The app cannot start; the message is printed as is (`flask run` shows `Error: ...`)."""


def create_app(
    config: Config | None = None,
    *,
    verify: bool = True,
    transport: httpx.BaseTransport | None = None,
) -> Flask:
    """Create the app.

    With no `config`, it is read from the environment; a missing or invalid setting raises
    `StartupError` with a message naming every problem. Unless `verify` is False, the Grist
    document is checked against the schema contract (read only, the same check as
    `bestyet-init --check`), now and then every minute (status.py): while it fails or Grist
    cannot be reached, every page says so instead. Suggestions are logged as warnings (and the
    meet-label tip shows on the Meets screen).
    `transport` is for tests.
    """
    try:
        config = config or Config.from_env()
    except ConfigError as e:
        raise StartupError(str(e)) from None
    # One client for the app's lifetime; it makes no request until it is used.
    client = GristClient(
        config.grist_url,
        config.grist_doc_id,
        config.grist_api_key,
        timeout=REQUEST_TIMEOUT,
        transport=transport,
    )

    app = Flask(__name__)
    app.config["BESTYET"] = config
    for warning in keep_warnings(config.keep_columns):
        app.logger.warning(warning)
    monitor = Monitor(config, app.logger, transport)
    app.extensions["bestyet_monitor"] = monitor
    if verify:
        monitor.check()
        monitor.start()
    app.extensions["bestyet_data"] = Data(client)
    errors.register(app, config)
    assets.register(app)
    app.add_template_filter(marks.format_value, "mark")
    app.add_template_filter(dates.display, "day")
    app.add_template_filter(meets.ordinal, "place")
    app.add_template_filter(as_code, "code")

    @app.before_request
    def same_origin_only():
        # There is no login, so a page on another site must not be able to send the forms.
        # Browsers say where a request comes from in Sec-Fetch-Site, older ones in Origin.
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return
        site = request.headers.get("Sec-Fetch-Site")
        origin = request.headers.get("Origin")
        if site is not None:
            allowed = site in ("same-origin", "none")
        else:
            allowed = origin is None or urlsplit(origin).netloc == request.host
        if not allowed:
            abort(403, errors.OTHER_SITE)

    @app.before_request
    def say_what_is_wrong():
        # Instead of every page, and before a form is taken: nothing is read or saved.
        problem = monitor.problem
        if problem is None or request.endpoint in ("health", "static"):
            return None
        sent = request.method not in ("GET", "HEAD", "OPTIONS")
        page = render_template("unavailable.html", problem=problem, sent=sent)
        # app.js keeps a sent form as it was rather than show this page.
        return page, 503, {NOT_SAVED_HEADER: "1"} if sent else {}

    def find_meet(meet_id: int, all_meets: list[Meet]) -> Meet:
        """The named meet with this id, else 404."""
        meet = next((m for m in all_meets if m.id == meet_id and m.name), None)
        if meet is None:
            abort(404)
        return meet

    def form_page(form, all_meets, meet_id=None, status=200, problem=None):
        page = render_template(
            "meet_form.html",
            form=form,
            meet_id=meet_id,
            locations=meet_form.locations(all_meets),
            problem=problem,
            today=dates.today(config.tz),
        )
        return page, status

    def save_meet(meet_id: int | None = None):
        """Check and save a sent form, then open the meet; or show the form again as sent."""
        data = current_data()
        form = meet_form.MeetForm.sent(request.form)
        all_meets = []  # no suggestions if Grist could not be read
        try:
            all_meets = data.meets(unnamed=True)
            if meet_id is not None:
                find_meet(meet_id, all_meets)
            day = form.check([m for m in all_meets if m.name], meet_id)
            if day is None:
                return form_page(form, all_meets, meet_id, 422)
            if meet_id is not None:
                data.update_meet(meet_id, form.name, day, form.location)
            else:
                meet_id = data.add_meet(form.name, day, form.location)
        except GristError as e:
            app.logger.warning("Grist request failed (status %s, %s)", e.status, e.cause or "http")
            return form_page(form, all_meets, meet_id, 502, errors.grist_message(e, config))
        return redirect(url_for("meet_detail", meet_id=meet_id), 303)

    @app.get("/")
    def home():
        data = current_data()
        athletes = data.athletes()
        wanted = request.args.get("athlete", type=int)
        selected = next((a for a in athletes if a.id == wanted), None)
        groups = selected and pbs.by_category(
            selected.id,
            data.personal_bests(),
            data.events(),
            data.results(),
            data.categories(),
        )
        return render_template(
            "home.html",
            athletes=athletes,
            selected=selected,
            groups=groups,
            today=dates.today(config.tz),
        )

    @app.get("/meets")
    def meet_list():
        return render_template(
            "meets.html",
            meets=meets.newest_first(current_data().meets()),
            today=dates.today(config.tz),
            tip=MEET_LABEL_TIP if MEET_LABEL_SUGGESTION in monitor.suggestions else None,
        )

    @app.get("/meets/new")
    def new_meet():
        all_meets = current_data().meets(unnamed=True)
        return form_page(meet_form.new(dates.today(config.tz)), all_meets)

    @app.post("/meets/new")
    def add_meet():
        return save_meet()

    @app.get("/meets/<int:meet_id>/edit")
    def edit_meet(meet_id: int):
        all_meets = current_data().meets(unnamed=True)
        meet = find_meet(meet_id, all_meets)
        return form_page(meet_form.MeetForm.of(meet), all_meets, meet_id)

    @app.post("/meets/<int:meet_id>/edit")
    def update_meet(meet_id: int):
        return save_meet(meet_id)

    def describe(r: Result, kinds: dict, place: bool = True) -> str:
        """A result as the screens say it: "100m: 13.20 s, 1st". With no mark (or place), those
        parts are left out."""
        mark = marks.format_value(r.value, kinds.get(r.event_id)) if r.value is not None else r.mark
        said = f"{r.event or 'Result'}: {mark}" if mark else r.event or "Result"
        return f"{said}, {meets.ordinal(r.place)}" if place and r.place and r.place > 0 else said

    def notice(meet: Meet, results: list[Result], kinds: dict):
        """What a save or delete of a result says on its meet (`?saved=`, `?deleted=`, `?gone=`),
        and the result to light up. A result moved to another meet says where it went."""
        if request.args.get("gone"):
            return errors.GONE, None
        if deleted := request.args.get("deleted"):
            return f"Deleted {deleted[:LABEL_MOST]}." if deleted != "1" else "Result deleted.", None
        saved = next((r for r in results if r.id == request.args.get("saved", type=int)), None)
        if saved is None:
            return None, None
        text = f"Saved {describe(saved, kinds)}."
        if saved.meet_id != meet.id:
            return f"{text} Moved to {saved.meet or 'another meet'}.", None
        return text, saved

    def meet_view(
        meet_id: int | None,
        adding: bool = False,
        editing: int | None = None,
        form: result_form.ResultForm | None = None,
    ) -> dict:
        """What the meet screen shows, read from Grist: the meet and its results by athlete.
        `adding` opens the Add result panel, with the form's choices for the athlete in
        `?athlete=`; `?added=` there names a result just added, to confirm it. `editing` opens
        the panel for that result instead (`form` as sent, else as Grist holds it), on its own
        meet when `meet_id` is None; `gone` is set when it no longer exists. Closed, the panel
        is replaced by what a save or delete said."""
        data = current_data()
        all_meets = data.meets()
        events, results = data.events(), data.results()
        result = next((r for r in results if r.id == editing), None)
        if editing is not None and meet_id is None:
            meet_id = result and result.meet_id
        meet = find_meet(meet_id or 0, all_meets)
        kinds = {e.id: e.kind for e in events}
        wanted = request.args.get("athlete", type=int)
        view = {
            "meet": meet,
            "athletes": meets.by_athlete(meet.id, results, events),
            "adding": adding,
            "editing": editing,
            "gone": editing is not None and result is None,
            "wanted": wanted,
            "added": None,
            "saved": None,
            "notice": None,
        }
        if not (adding or editing is not None):
            view["notice"], view["saved"] = notice(meet, results, kinds)
            return view
        athletes = data.athletes()
        if editing is not None:
            form = form or (result and result_form.ResultForm.of(result))
            if form is None:
                return view
            selected = None
            picker = result_form.parse_id(form.athlete)
            view.update(
                form=form,
                meets=meets.newest_first(all_meets),
                label=describe(result, kinds, place=False) if result else "",
            )
        else:
            selected = next((a for a in athletes if a.id == wanted), None)
            picker = selected and selected.id
            added = request.args.get("added", type=int)
            view["added"] = selected and next(
                (
                    r
                    for r in meets.results_of(meet.id, results)
                    if r.id == added and r.athlete_id == selected.id
                ),
                None,
            )
        view.update(
            everyone=athletes,
            selected=selected,
            event_groups=result_form.event_groups(events, data.categories(), results, picker),
            hints={e.id: result_form.hint(e) for e in events},
            kinds=kinds,
        )
        return view

    def meet_page(view: dict, form=None, status=200, problem=None):
        shown = {"form": result_form.ResultForm(), **view}
        if form:
            shown["form"] = form
        page = render_template(
            "meet.html",
            **shown,
            problem=problem,
            hint=result_form.HINT,
            not_saved=errors.NOT_SAVED,
            today=dates.today(config.tz),
        )
        return page, status

    @app.get("/meets/<int:meet_id>")
    def meet_detail(meet_id: int):
        return meet_page(meet_view(meet_id))

    @app.get("/meets/<int:meet_id>/add")
    def meet_add(meet_id: int):
        """The meet with the Add result panel open: its own page without scripting."""
        return meet_page(meet_view(meet_id, adding=True))

    @app.post("/meets/<int:meet_id>/add")
    def add_result(meet_id: int):
        """Check and save a sent result, then open the panel again for the same athlete; or show
        it with the form as sent. Before saving, only what the check needs is read, so the save
        is not kept waiting; the whole page is read only to show it again. Any failed Grist call
        keeps the form with the same message; if the page cannot be read to show it, the
        message is shown alone (with scripting, app.js keeps the page as it was).
        """
        data = current_data()
        form = result_form.ResultForm.sent(request.form)
        wanted = request.args.get("athlete", type=int)
        status, problem = 422, None
        try:
            find_meet(meet_id, data.meets())
            if all(a.id != wanted for a in data.athletes()):
                problem = result_form.NO_ATHLETE
            elif entry := form.check(data.events()):
                added = data.add_result(meet_id, wanted, entry.event_id, entry.mark, entry.place)
                target = url_for("meet_add", meet_id=meet_id, athlete=wanted, added=added)
                return redirect(target, 303)
        except GristError as e:
            app.logger.warning("Grist request failed (status %s, %s)", e.status, e.cause or "http")
            status, problem = 502, errors.NOT_SAVED
        try:
            view = meet_view(meet_id, adding=True)
        except GristError as e:
            app.logger.warning("Grist request failed (status %s, %s)", e.status, e.cause or "http")
            abort(502, errors.NOT_SAVED)
        return meet_page(view, form, status, problem)

    def after_result(meet_id: int | None, athlete_id: int | None, **args):
        """The meet a result was in, closed, saying what was done; Meets when there is no meet."""
        if not meet_id:
            return redirect(url_for("meet_list"), 303)
        target = url_for("meet_detail", meet_id=meet_id, athlete=athlete_id or None, **args)
        return redirect(target, 303)

    def panel_again(meet_id: int | None, result_id: int, form=None, status=422, problem=None):
        """The Edit result panel again, as sent or as Grist holds the result, with a message. If
        the page cannot be read to show it, "Could not save…" is shown alone (with scripting,
        app.js keeps the page as it was); a result gone meanwhile is said so."""
        try:
            view = meet_view(meet_id, editing=result_id, form=form)
        except GristError as e:
            app.logger.warning("Grist request failed (status %s, %s)", e.status, e.cause or "http")
            abort(502, errors.NOT_SAVED)
        if view["gone"]:
            return after_result(meet_id, None, gone=1)
        return meet_page(view, form, status, problem)

    @app.get("/results/<int:result_id>/edit")
    def edit_result(result_id: int):
        """The result's own meet with the Edit result panel open: its own page without
        scripting."""
        view = meet_view(None, editing=result_id)
        if view["gone"]:
            abort(404)
        return meet_page(view)

    @app.post("/results/<int:result_id>/edit")
    def update_result(result_id: int):
        """Check and save an edited result, then close the panel on the meet it was opened on,
        saying so; or show the panel again as sent. Only what was changed is sent, and only a
        changed athlete, event or meet is read from Grist first, so the save is not kept
        waiting. A failed Grist call keeps the form with "Could not save…", as Add result does;
        a result that no longer exists is said so."""
        data = current_data()
        form = result_form.ResultForm.sent(request.form)
        opened_on = request.form.get("was_meet", type=int)
        status, writing = 422, False
        try:
            changes = form.changes(data.athletes, data.events, data.meets)
            if changes is not None:
                writing = True
                if changes:
                    data.update_result(result_id, changes)
                return after_result(opened_on, int(form.athlete), saved=result_id)
        except GristError as e:
            app.logger.warning("Grist request failed (status %s, %s)", e.status, e.cause or "http")
            status = 502
            if writing:  # a failed write: was the result there to change?
                try:
                    if all(r.id != result_id for r in data.results()):
                        return after_result(opened_on, None, gone=1)
                except GristError:
                    pass
        problem = errors.NOT_SAVED if status == 502 else None
        return panel_again(opened_on, result_id, form, status, problem)

    @app.post("/results/<int:result_id>/delete")
    def delete_result(result_id: int):
        """Delete a result, then close the panel on its meet, saying what was deleted. Nothing is
        read first: Grist takes the delete of a row that is already gone, so one deleted
        elsewhere, or sent twice, is said as deleted too. If Grist could not be asked, the panel
        shows again with "Could not save…"."""
        data = current_data()
        meet_id = request.form.get("meet", type=int)
        athlete_id = request.form.get("athlete", type=int)
        try:
            data.delete_result(result_id)
        except GristError as e:
            app.logger.warning("Grist request failed (status %s, %s)", e.status, e.cause or "http")
            page = panel_again(meet_id, result_id, None, 502, errors.NOT_SAVED)
            if isinstance(page, tuple):  # shown again: at the address of the page, which loads
                page += ({"HX-Replace-Url": url_for("edit_result", result_id=result_id)},)
            return page
        label = request.form.get("label", "").strip()[:LABEL_MOST]
        return after_result(meet_id, athlete_id, deleted=label or 1)

    @app.get("/results/<int:result_id>/delete")
    def delete_address(result_id: int):
        """The delete form's own address, from a failed delete sent without scripting: the edit
        page."""
        return redirect(url_for("edit_result", result_id=result_id), 303)

    @app.get("/health")
    def health():
        """For monitoring and a container healthcheck; answered from the last check."""
        if problem := monitor.problem:
            return {"status": "error", "reason": problem.reason}, 503
        return {"status": "ok"}

    return app
