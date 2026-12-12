"""Pages are swapped in place (see base.html), so an open page keeps the script and stylesheet it
started with. After an update, its next load is made a full one, which picks up the new ones.

The version is a hash of the static files and base.html (the part of a page that is never swapped).
It is in the address of each static file, and a page sends the one it was loaded with in a header.

Pages themselves are never stored, so Back loads them from the server, with the addresses of now.
"""

import hashlib
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import Flask, request

HEADER = "BestYet-Assets"  # set on <body> in base.html


def version_of(app: Flask) -> str:
    package = Path(app.root_path)
    digest = hashlib.sha256()
    static = sorted(p for p in Path(app.static_folder).rglob("*") if p.is_file())
    for path in [*static, package / "templates" / "base.html"]:
        digest.update(f"{path.name}\0".encode() + path.read_bytes() + b"\0")
    return digest.hexdigest()[:12]


def register(app: Flask) -> None:
    version = version_of(app)
    app.jinja_env.globals["assets_version"] = version

    @app.url_defaults
    def versioned(endpoint, values):
        if endpoint == "static":
            values.setdefault("v", version)

    @app.after_request
    def never_stored(response):
        # Also the empty HX-Redirect answer, which has the address of the page itself.
        if response.mimetype == "text/html":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.before_request
    def load_whole_page_after_an_update():
        # Only loads by htmx: a form is always taken as sent, and when it saves, htmx follows the
        # redirect with the same headers, so it is the page saying what was saved that is loaded in
        # full. A page with no version header is from before there was one.
        if request.method != "GET" or request.headers.get("HX-Request") != "true":
            return None
        if request.endpoint == "static" or request.headers.get(HEADER) == version:
            return None
        path = quote(request.script_root + request.path)
        # Choosing an athlete in Add result keeps what was typed, which a full load would lose.
        shown = urlsplit(request.headers.get("HX-Current-URL", "")).path
        if request.endpoint == "meet_add" and "added" not in request.args and shown == path:
            return None
        query = request.query_string.decode("latin-1")  # as a header takes it
        return "", {"HX-Redirect": f"{path}?{query}" if query else path}
