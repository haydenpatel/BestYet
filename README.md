# BestYet

[![Python](https://img.shields.io/badge/Python-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-000000.svg?style=flat&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)

Results end up scattered across spreadsheets and apps, and a personal best is hard to find on a phone. **BestYet** is a small mobile web app that gives a quick phone view of an athletics results document in [Grist](https://www.getgrist.com/): see each athlete's personal bests, add a meet, and enter results from inside it.

Not affiliated with Grist Labs.

> **Early development.** BestYet is not usable yet. See [Status and Limitations](#status-and-limitations).

## Features

The goals for version 1 (see [Status and Limitations](#status-and-limitations) for what works today):

- Personal bests per athlete, grouped as sprints, jumps and throws
- Meets, newest first, with their results
- Add a result from inside a meet: the meet is already chosen, and the last athlete is remembered
- Tap a result to edit or delete it
- Mobile first: big tap targets and a numeric keypad for marks
- Grist holds all the data and the rules (PB logic, defaults), so the phone and the desktop view always agree
- No database of its own: BestYet is stateless

## Getting started

1. **Settings.** Set `GRIST_URL` and `GRIST_API_KEY` (see [Configuration](#configuration)).
2. **Run `bestyet-init`** to set up the Grist document. It adds what is missing and, when BestYet's own columns have changed (a formula, say), lists the changes in its plan first, so running it again is safe. It never changes your rows.
   - **Guided:** run it with no options in a terminal. If `GRIST_DOC_ID` is set it first offers to set up that document; otherwise (or if you decline) it asks for the workspace, then which document or a new one. It shows the plan and asks before changing anything. After creating a document it prints the `GRIST_DOC_ID=...` line to add to your settings.
   - **With flags:** for scripts, containers and repeat runs. Without a terminal it never asks, so give every value as a flag. To set up an existing document this way, set `GRIST_DOC_ID` too.

| Flag | What it does | Required | Default |
| --- | --- | --- | --- |
| `--create` | Create a new document | No | off: use the document in `GRIST_DOC_ID` |
| `--workspace W` | Workspace id or name for the new document | With `--create` (asked for in a terminal) | none |
| `--org O` | Organisation id or name, to narrow `--workspace` | No | all organisations |
| `--name N` | Name of the new document; an existing name in the workspace is never duplicated | No | `BestYet` |
| `--seed-events` | Also add the default events (the standard track and field list), each in a category (Sprints, Middle distance, Hurdles, Jumps or Throws). Without it the Events table stays empty (apart from the few events `--seed-implements` or `--demo-data` need) and you add events by hand in Grist | No | off |
| `--seed-implements` | Also add sample implement weights, by grade and division (edit them in Grist) | No | off |
| `--demo-data` | Also load fictional athletes, meets and results, with the events and sample implements they use (not the full default list); refused unless those tables are empty | No | off |
| `--allow-existing-tables` | Add to a document that has tables of its own (a blank one made in Grist has an empty `Table1`; `--create` avoids this) | No | off: refused |
| `-y`, `--yes` | Apply without asking | Without a terminal, unless `--dry-run` | off: asks |
| `--dry-run` | Show the plan and change nothing | No | off |
| `--check` | Read-only (uses `GRIST_DOC_ID`): list every difference from the schema contract, or say it matches; exits non-zero on any difference. A change that only affects display (the column a Ref shows, or the `Meets.Label` column Grist's meet picker shows) is listed as a suggestion and does not fail. The app runs the same check at startup and then every minute | No | off |

A result's implement weight is looked up by event, grade and division, with an exact match; no match leaves it blank. A division is a label you set (the script creates `Girls`, `Boys` and `Open`): each athlete has a default division, and a result can override it. The sample implements are Discus and Shot Put weights for Grades 7-15, Girls and Boys. Adjust them to your own rules in Grist, and add any others by hand in the Implements table.

Once the project's container image exists (a later milestone), the same command can run as a one-off in it, with the settings passed as environment variables and nothing written to disk:

```
docker run --rm -e GRIST_URL -e GRIST_API_KEY <your-bestyet-image> bestyet-init --create --workspace Home --yes
```

Then run the app.

If the document fails the check or Grist can't be reached, the app still starts: every page says what is wrong and what to do (while running, a passing Grist error has to fail two checks in a row first), and it recovers within about a minute of the fix, with no restart. For monitoring, `/health` returns 200 `{"status": "ok"}`, or 503 with `"status": "error"` and a `reason`.

BestYet has no login: read [Privacy](#privacy) before you run it.

## Configuration

The settings the init script and the app read, as environment variables:

| Variable | Purpose | Required | Default |
|---|---|---|---|
| `GRIST_URL` | Base URL of the Grist server | Yes | |
| `GRIST_API_KEY` | API key for the Grist user BestYet acts as | Yes | |
| `GRIST_DOC_ID` | Id of the Grist document | The app: yes. The init script: only for an existing document (optional in guided mode, not used with `--create`) | |
| `PORT` | Port the container will listen on (not yet used by `flask run`; see [Development](#development)) | No | `8585` |
| `TZ` | Time zone, used for "today" | No | `UTC` |
| `BESTYET_KEEP_COLUMNS` | Columns you changed on purpose, as `Table.Column` separated by commas (for example `Meets.ResultCount`): `bestyet-init` keeps their formula, trigger settings and shown column, and the check stops reporting them. Keeping a column means you accept its values as they are | No | none |
| `BESTYET_LABEL_KEY_END` | The date (`YYYY-MM-DD`) that the sort key in Grist's meet picker counts down to. The key covers about 127 years before it. If you change it, run `bestyet-init` to update the formula | No | `2099-12-31` |

A `.env` file is not required (real environment variables work and take precedence), but it is strongly recommended for local use: copy [`.env.example`](.env.example) to `.env` and fill it in.

## Privacy

BestYet has no login: anyone who can reach it can read and change the results in the connected document. **Do not expose it to the internet.** Run it on a private network, behind your own access control. See [SECURITY.md](SECURITY.md).

- The Grist API key stays on the server. It is never sent to the browser or written to logs.
- BestYet stores nothing itself. Your browser remembers the last athlete you chose (its row id, in `localStorage`); htmx keeps the current page's address for the tab (`sessionStorage`), and no page content. Everything else works with scripting disabled.

## Testing from a phone

Put the phone on the same network as the computer, then listen on all interfaces:

```bash
flask --app bestyet run --host 0.0.0.0 --port 8585
```

Open `http://<computer-ip>:8585` on the phone. There is no login, so only do this on a network you trust, and never add `--debug` here. See [Privacy](#privacy).

## Tech Stack

- Python and Flask
- Jinja templates, with [htmx](https://htmx.org/) 2.0.11 loading pages (served by the app from `static/`, [licence](src/bestyet/static/htmx.LICENSE))
- httpx
- pytest and ruff

## Development

Assuming your environment is already configured:

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
flask --app bestyet run --debug --port 8585
ruff check . && ruff format --check . && pytest
```

`flask run` does not read `PORT`: it listens on Flask's own default (5000) unless you pass `--port`, so use `--port 8585` (or the value of `PORT`). The container work will use `PORT`.

Enable the git hooks once per clone with `git config core.hooksPath .githooks`. They refuse commits and merges on `main`: work on a branch and open a pull request. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Status and Limitations

BestYet 0.0.2 was a foundations release (the init script and the startup contract check); the app screens are being built. It works with Grist's REST API, so it is tied to the document layout described in [SPEC.md](SPEC.md).

- Personal bests, the list of meets and each meet's results are the screens so far: `flask --app bestyet run` serves them, and `/health`. Meets can be added and edited, and results added from inside a meet, edited and deleted. In Grist, the meet picker lists the newest meet first and shows each meet's date (for example "[KLT] Club night · 19 Nov"); on a document set up before that, the app and `--check` suggest running `bestyet-init`.
- No container image or compose file yet.
- No login: never expose it to the internet (see [Privacy](#privacy)).
- Grist's hosted service should work but is untested.

## License

MIT
