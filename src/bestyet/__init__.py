"""BestYet: a small mobile web app in front of a Grist document."""

from urllib.parse import urlsplit

import click
import httpx
from flask import Flask, abort, redirect, render_template, request, url_for

from bestyet import dates, errors, marks, meet_form, meets, pbs, result_form
from bestyet.check import (
    MEET_LABEL_SUGGESTION,
    MEET_LABEL_TIP,
    ContractError,
    format_suggestions,
    keep_warnings,
    require_contract,
)
from bestyet.config import Config, ConfigError
from bestyet.data import Data, Meet, current_data
from bestyet.grist import REQUEST_TIMEOUT, GristClient, GristError


class StartupError(click.ClickException):
    """The app cannot start; the message is printed as is (`flask run` shows `Error: ...`)."""


def create_app(
    config: Config | None = None,
    *,
    verify: bool = True,
    transport: httpx.BaseTransport | None = None,
) -> Flask:
    """Create the app.

    With no `config`, it is read from the environment. Unless `verify` is False, the Grist
    document is checked against the schema contract first (read only, the same check as
    `bestyet-init --check`), and a missing or invalid setting or a difference raises
    `StartupError` with a message naming every problem; suggestions are logged as warnings
    (and the meet-label tip shows on the Meets screen).
    `transport` is for tests.
    """
    try:
        config = config or Config.from_env()
    except ConfigError as e:
        raise StartupError(str(e)) from None
    suggestions: list[str] = []
    if verify:
        # The check may wait as long as the init script; requests later give up sooner.
        with GristClient(
            config.grist_url, config.grist_doc_id, config.grist_api_key, transport=transport
        ) as check:
            try:
                suggestions = require_contract(check, config.keep_columns, config.label_key_end)
            except ContractError as e:
                raise StartupError(str(e)) from None
            except GristError as e:
                raise StartupError(f"Could not check the Grist document: {e}") from None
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
    if suggestions:  # they do not stop the app
        app.logger.warning(format_suggestions(suggestions))
    meet_tip = MEET_LABEL_TIP if MEET_LABEL_SUGGESTION in suggestions else None
    app.extensions["bestyet_data"] = Data(client)
    errors.register(app, config)
    app.add_template_filter(marks.format_value, "mark")
    app.add_template_filter(dates.display, "day")
    app.add_template_filter(meets.ordinal, "place")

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
            tip=meet_tip,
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

    def meet_view(meet_id: int, adding: bool = False) -> dict:
        """What the meet screen shows, read from Grist: the meet and its results by athlete.
        `adding` opens the Add result panel, with the form's choices for the athlete in
        `?athlete=`; `?added=` there names a result just added, to confirm it."""
        data = current_data()
        meet = find_meet(meet_id, data.meets())
        events, results = data.events(), data.results()
        wanted = request.args.get("athlete", type=int)
        view = {
            "meet": meet,
            "athletes": meets.by_athlete(meet.id, results, events),
            "adding": adding,
            "wanted": wanted,
            "added": None,
        }
        if not adding:
            return view
        athletes = data.athletes()
        selected = next((a for a in athletes if a.id == wanted), None)
        added = request.args.get("added", type=int)
        view.update(
            everyone=athletes,
            selected=selected,
            event_groups=result_form.event_groups(
                events, data.categories(), results, selected and selected.id
            ),
            hints={e.id: result_form.hint(e) for e in events},
            kinds={e.id: e.kind for e in events},
            added=selected
            and next(
                (
                    r
                    for r in meets.results_of(meet.id, results)
                    if r.id == added and r.athlete_id == selected.id
                ),
                None,
            ),
        )
        return view

    def meet_page(view: dict, form=None, status=200, problem=None):
        page = render_template(
            "meet.html",
            **view,
            form=form or result_form.ResultForm(),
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

    @app.get("/health")
    def health():
        return render_template("health.html")

    return app
