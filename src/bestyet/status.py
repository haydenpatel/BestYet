"""Whether the Grist document can be used, checked at startup and then every minute.

While it cannot, the app shows what is wrong instead of its pages, and `/health` says so. Only one
thread checks, so requests never wait for a check: they read what the last one found.

After a good check, one check that fails for a reason that may pass by itself (`transient`) changes
nothing: it takes two in a row. Any other failure counts at once, and one good check recovers.

What is wrong is told in fixed words, with the check's own findings (table and column names): never
the API key, the document id, the server's address or what Grist replied.
"""

import logging
import re
import threading
import traceback
from dataclasses import dataclass

import httpx
from markupsafe import Markup, escape

from bestyet.check import (
    IN_GRIST,
    ContractError,
    format_differences,
    format_suggestions,
    require_contract,
)
from bestyet.config import Config
from bestyet.grist import GristClient, GristError

RECHECK_SECONDS = 60.0
# The command and setting names that the page sets as code. The text itself stays plain, for
# `/health` and the log.
_CODE = re.compile(r"\b(bestyet-init|(?:GRIST|BESTYET)(?:_[A-Z]+)+)\b")


def as_code(text: str) -> Markup:
    """The text escaped for a page, with those names marked as code."""
    return Markup(_CODE.sub(r"<code>\1</code>", str(escape(text))))


@dataclass(frozen=True)
class Problem:
    what: str  # what is wrong
    todo: str  # what to do about it
    differences: tuple[str, ...] = ()  # the contract check's findings
    unlisted_todo: str = ""  # `todo` where it cannot refer to the list of findings

    @property
    def statement(self) -> str:
        """`what` as the page says it: running into the list of findings, if there is one."""
        if not (count := len(self.differences)):
            return self.what
        noun = "difference" if count == 1 else "differences"
        return f"{self.what.removesuffix('.')} - {count} {noun}:"

    @property
    def reason(self) -> str:
        """For `/health`: without the findings, which the page and the log list."""
        return f"{self.what} {self.unlisted_todo or self.todo}"


def contract_problem(differences: list[str]) -> Problem:
    manual = sum(d.endswith(IN_GRIST) for d in differences)  # bestyet-init does not change these
    them = "it" if len(differences) == 1 else "them"
    if not manual:
        todo = f"To fix {them}, run bestyet-init."
        unlisted = "To fix it, run bestyet-init."
    elif manual == len(differences):
        todo = f"To fix {them}, edit the document in Grist."
        unlisted = "To fix it, edit the document in Grist."
    else:
        todo = (
            f"For the ones marked{IN_GRIST}, edit the document in Grist. "
            "For the others, run bestyet-init."
        )
        unlisted = "To fix it, run bestyet-init and edit the document in Grist."
    what = "The Grist document isn't set up the way BestYet needs."
    return Problem(what, todo, tuple(differences), unlisted)


def grist_problem(e: GristError) -> Problem:
    if e.status == 401:
        return Problem("Grist rejected the API key (HTTP 401).", "Check GRIST_API_KEY.")
    if e.status == 403:
        return Problem(
            "Grist denied access to the document (HTTP 403).",
            "Check that the API key's user can open it.",
        )
    if e.status == 404:
        return Problem("Grist could not find the document (HTTP 404).", "Check GRIST_DOC_ID.")
    if e.cause in ("redirect", "invalid_json"):
        return Problem("Grist did not answer as expected.", "Check GRIST_URL.")
    if e.status == 0:
        return Problem(
            "BestYet can't reach Grist.", "Check that Grist is running and GRIST_URL is right."
        )
    return Problem(f"Grist reported an error (HTTP {e.status}).", "Check Grist.")


def transient(e: GristError) -> bool:
    """Whether it may pass by itself: no answer (a timeout included), 429 or a server error."""
    return e.status in (0, 429) or e.status >= 500


class Monitor:
    """`problem` is None while the document can be used; `suggestions` are the last check's."""

    def __init__(
        self, config: Config, logger: logging.Logger, transport: httpx.BaseTransport | None = None
    ):
        self.problem: Problem | None = None
        self.suggestions: list[str] = []
        self._config = config
        self._logger = logger
        self._transport = transport
        self._stopped = threading.Event()
        self._may_miss = False  # True after a good check: one transient failure is let pass

    def check(self) -> None:
        """Check the document (read only, as `bestyet-init --check` does) and keep what was
        found. Logs what changed, and never raises."""
        config, failure, passing = self._config, "", False
        try:
            # The check may wait as long as the init script; requests give up sooner.
            with GristClient(
                config.grist_url,
                config.grist_doc_id,
                config.grist_api_key,
                transport=self._transport,
            ) as client:
                suggestions = require_contract(client, config.keep_columns, config.label_key_end)
            problem = None
        except ContractError as e:
            suggestions, problem = [], contract_problem(e.differences)
            failure = format_differences(e.differences)
        except GristError as e:
            suggestions, problem = self.suggestions, grist_problem(e)
            failure = f"{problem.reason} (status {e.status}, {e.cause or 'http'})"
            passing = transient(e)
        except Exception as e:  # noqa: BLE001 - the thread must go on checking
            suggestions = self.suggestions
            problem = Problem("BestYet could not check the Grist document.", "See the app log.")
            # Where it was raised, without its message, which could hold reply data.
            where = "".join(traceback.format_tb(e.__traceback__))
            failure = f"{problem.what} {type(e).__name__} raised at:\n{where}"
        if passing and self._may_miss:
            self._may_miss = False
            self._logger.warning("%s Not shown unless the next check fails too.", failure)
            return
        self._may_miss = problem is None
        if problem != self.problem:
            self._logger.warning(failure or "The Grist document can be used again.")
        if suggestions and suggestions != self.suggestions:  # they do not stop the app
            self._logger.warning(format_suggestions(suggestions))
        self.problem, self.suggestions = problem, suggestions

    def start(self) -> None:
        """Check again every `RECHECK_SECONDS`, in the background, until `stop`."""
        threading.Thread(target=self._watch, name="bestyet-recheck", daemon=True).start()

    def stop(self) -> None:
        self._stopped.set()

    def _watch(self) -> None:
        while not self._stopped.wait(RECHECK_SECONDS):
            self.check()
