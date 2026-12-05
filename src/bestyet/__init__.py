"""BestYet: a small mobile web app in front of a Grist document."""

from urllib.parse import urlsplit

import click
import httpx
from flask import Flask, abort, redirect, render_template, request, url_for

from bestyet import dates, errors, marks, meet_form, meets, pbs, result_form
from bestyet.check import ContractError, format_suggestions, keep_warnings, require_contract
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
    `StartupError` with a message naming every problem; suggestions are logged as warnings.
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
                suggestions = require_contract(check, config.keep_columns)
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

    def meet_view(meet_id: int) -> dict:
        """What the meet screen shows, read from Grist: the meet, its results by athlete and,
        for the athlete in `?athlete=`, the Add result form's choices. `?added=` names a result
        just added, to confirm it."""
        data = current_data()
        meet = find_meet(meet_id, data.meets())
        athletes, events, results = data.athletes(), data.events(), data.results()
        wanted = request.args.get("athlete", type=int)
        selected = next((a for a in athletes if a.id == wanted), None)
        added = request.args.get("added", type=int)
        added = selected and next(
            (
                r
                for r in meets.results_of(meet.id, results)
                if r.id == added and r.athlete_id == selected.id
            ),
            None,
        )
        return {
            "meet": meet,
            "athletes": meets.by_athlete(meet.id, results, events),
            "everyone": athletes,
            "selected": selected,
            "event_groups": selected
            and result_form.event_groups(events, data.categories(), results, selected.id),
            "kinds": {e.id: e.kind for e in events},
            "added": added,
        }

    def meet_page(view: dict, form=None, status=200, problem=None):
        page = render_template(
            "meet.html",
            **view,
            form=form or result_form.ResultForm(),
            problem=problem,
            today=dates.today(config.tz),
        )
        return page, status

    @app.get("/meets/<int:meet_id>")
    def meet_detail(meet_id: int):
        return meet_page(meet_view(meet_id))

    @app.post("/meets/<int:meet_id>")
    def add_result(meet_id: int):
        """Check and save a sent result, then show the meet again for the same athlete; or show
        it with the form as sent. Before saving, only what the check needs is read, so the save
        is not kept waiting; the whole page is read only to show it again. A failed read shows
        the error page, as loading the meet would.
        """
        data = current_data()
        form = result_form.ResultForm.sent(request.form)
        find_meet(meet_id, data.meets())
        wanted = request.args.get("athlete", type=int)
        if all(a.id != wanted for a in data.athletes()):
            return meet_page(meet_view(meet_id), form, 422, result_form.NO_ATHLETE)
        entry = form.check(data.events())
        if entry is None:
            return meet_page(meet_view(meet_id), form, 422)
        try:
            added = data.add_result(meet_id, wanted, entry.event_id, entry.mark, entry.place)
        except GristError as e:
            app.logger.warning("Grist request failed (status %s, %s)", e.status, e.cause or "http")
            return meet_page(meet_view(meet_id), form, 502, errors.grist_message(e, config))
        target = url_for("meet_detail", meet_id=meet_id, athlete=wanted, added=added)
        return redirect(target, 303)

    @app.get("/health")
    def health():
        return render_template("health.html")

    return app
