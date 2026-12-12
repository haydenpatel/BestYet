# BestYet: specification

A small, stateless mobile web app that fronts a [Grist](https://www.getgrist.com/) document used to track athletics results. Grist is the only datastore and the desktop UI. This app is the quick phone view.

## Goal

Let a parent or coach, from a phone:

1. View personal bests (PBs) per athlete.
2. View, add and edit a meet.
3. Add results from inside a meet, so the meet is already chosen and never re-selected for each result.

## Principles

- **Stateless.** No database, no files, no sessions beyond what is needed to render a page. Deleting and recreating the container loses nothing.
- **Grist owns the logic.** Mark parsing, PB rules and defaults live in Grist formulas. The app reads computed columns (including the PB summary table) and writes raw inputs, so the phone and the desktop view can never disagree.
- **No built-in login.** The app is meant to run on a private network behind whatever access control the owner already uses. Do not build user accounts.
- **Secrets stay server-side.** The Grist API key is read from the environment and must never reach the browser, logs or rendered HTML.
- **Small and readable.** A few hundred lines. Prefer boring tools over frameworks.

## Architecture

- Grist (full or core edition, REST API available) holds all data.
- This app is a separate service. It calls Grist's REST API server-side.
- Suggested stack: Python (FastAPI or Flask) with server-rendered templates and HTMX, plus a web app manifest and icons so it installs to a phone home screen. Avoid a heavy single-page-app framework.
- Updates need nothing cleared by hand: static files have content-versioned addresses, and after an update an open page makes its next load a full one. A form is still sent and saved as usual, with its message shown on the page loaded after. Choosing an athlete in Add result does not reload, so what was typed is kept. Pages are sent with `Cache-Control: no-store`, so Back loads them from the server.

### Configuration (environment variables)

| Variable | Purpose | Secret |
|---|---|---|
| `GRIST_URL` | Base URL of the Grist server (no trailing slash) | No |
| `GRIST_DOC_ID` | Id of the Grist document | No |
| `GRIST_API_KEY` | API key for the Grist user the app acts as | Yes |
| `PORT` | Port the app listens on | No |
| `TZ` | Time zone used to work out today's date (default for a new meet, and which year a date can omit) | No |
| `BESTYET_KEEP_COLUMNS` | Comma-separated `Table.Column` names whose formula, trigger settings and shown column are kept as they are (for example `Meets.ResultCount,Results.Implement`). Keeping a column means accepting its values as they are: the check no longer reports it. An unknown name is warned about and ignored | No |
| `BESTYET_LABEL_KEY_END` | End date (`YYYY-MM-DD`, default `2099-12-31`) the `Meets.Label` sort key counts back from; it covers about 127 years before it. `bestyet-init` writes it into the formula; a changed setting is a suggestion until `bestyet-init` updates the formula. Anything other than a valid date is a startup error | No |

`GRIST_URL` must be overridable per environment (for example a public URL in development and an internal service URL in production). Nothing may be hardcoded. Ship a `.env.example` with placeholders only, and gitignore `.env`.

## Grist data model (the contract)

Table and column ids are case sensitive. At startup and then every minute, read the schema from `GET /api/docs/{doc}/tables` and `.../columns`, and fail loudly with a clear message (see "When the document cannot be used") on anything that would make BestYet show wrongly calculated data: a missing table or column, a wrong type, or a formula or trigger setting that differs from the contract. The message ends with the same hint as `--check`: run `bestyet-init`, or fix in Grist what it does not change. A display-only difference (the column a Ref shows, or a column marked display-only in the contract that is missing or has another formula) is a suggestion: logged, it does not stop the app.

### Athletes
- `Name` (Text)
- `Grade` (Choice, for example "Grade 9"): current grade. New results default to it.
- `Division` (Choice, label "Default division"): the athlete's usual division. New results default to it.

### Events
- `Name` (Text)
- `Kind` (Choice: `Time` or `Distance`). Time: lower is better. Distance: higher is better.
- `Category` (Choice: `Sprints`, `Middle distance`, `Hurdles`, `Jumps` or `Throws`): the group the app shows the event under. The choices are deployment data, so a deployment can add its own. A blank category is allowed and shown as "Other".
- Example seed: 60m, 80m, 100m, 200m, 400m, 800m, 1500m, 3000m, 80m Hurdles, 100m Hurdles, Long Jump, High Jump, Triple Jump, Shot Put, Discus, Javelin, Turbo Javelin, Vortex.
- The default event list is opt-in (`--seed-events` in the init script), not loaded by default. It assigns Sprints (60m to 400m), Middle distance (800m, 1500m, 3000m), Hurdles (80m Hurdles, 100m Hurdles), Jumps (Long Jump, High Jump, Triple Jump) and Throws (Shot Put, Discus, Javelin, Turbo Javelin, Vortex). An existing event keeps its category.

### Meets
- `Name` (Text, for example "Club night"). The same name may be used on another date; the app refuses a second meet with the same name and date (see Validation).
- `Date` (Date)
- `Location` (Text)
- `ResultCount` (Int, formula, read only): the number of results in the meet.
- `Label` (Text, formula, display-only): a sort key, the name and the date, for example "[KLT] Club night · 19 Nov" (the year shows when it is not this year, by Grist's `TODAY()`). The key is the number of days from the meet's date to an end date (setting `BESTYET_LABEL_KEY_END`, default 2099-12-31), as 3 base-36 characters (0-9, then A-Z), so Grist's A-Z sorted meet picker lists the newest first. It covers about 127 years (46,654 days) back from the end date: an older meet gets `ZZY`, a meet after the end date `000`. An undated meet (or one with text in `Date`) is `[ZZZ] Name` and goes last. Grist's meet picker shows it. The app never reads it.

### Implements (lookup table)
- `Event` (Ref to Events), `Grade` (Choice), `Division` (Choice), `Weight` (Text, for example "500g", "1.500kg").
- Maps an event, grade and division to the implement used for throws, matched exactly. Events with no implement (sprints, jumps) have no row.
- A division is a label the user sets (the init script creates the choices `Girls`, `Boys` and `Open`; the choices are deployment data). Rows are only found for the divisions they are entered for: there is no fallback from one division to another.

### Results (one row per result)
Writable by the app:
- `Athlete` (Ref to Athletes), `Event` (Ref to Events), `Meet` (Ref to Meets)
- `Mark` (Text, as typed: `2.98`, `13.45`, `2:15.30`)
- `Place` (Int, optional)
- `Grade` (Choice) and `Implement` (Text): leave these out of the payload for normal entry so Grist fills them in.
- `Division` (Choice): not sent on create (a create call that sets `Athlete` recomputes it). To override the athlete's default division for one result, edit `Division` on the result afterwards.

Computed by Grist, read only (never write these):
- `Value` (Numeric): `Mark` parsed to a number (seconds for times, metres for distances). Errors if `Mark` cannot be parsed.
- `Date` (Date): formula `$Meet.Date`.
- `IsPB` (Bool): true if this row is the athlete's best for that Event and Implement.
- `IsNewPB` (Bool): `IsPB` is true, the result is in the most recent meet that has results (the latest result date), and no tied result is earlier (a result that only ties an earlier PB is not new).

### Trigger formulas that supply defaults
- `Results.Grade` = `$Athlete.Grade`, recalculated when `Athlete` is set. Changing an athlete's grade later does not alter old results.
- `Results.Division` = `$Athlete.Division`, recalculated when `Athlete` is set. It can be overridden per result.
- `Results.Implement` = lookup in `Implements` by Event, Grade and Division (exact match, blank when there is no row), recalculated when `Event` or `Division` is set.
- Limitation: `Grade` and `Division` are triggered by `Athlete` only, and `Implement` by `Event` and `Division` only. Send `Athlete` and `Event` in the same create call so all the defaults resolve. Editing the `Athlete` field of an existing result recomputes its `Grade` and `Division` (replacing a division override); editing its `Grade` alone does not recompute `Implement`: edit `Event` or `Division` to refresh it. Editing an athlete's own default `Division` or `Grade` in the Athletes table changes no existing result (its `Division`, `Grade`, `Implement` and any override stay as they were).

### PB summary table
`Results_summary_Athlete_Event_Implement` has one row per Athlete, Event and Implement, with `count`, `Best` (Numeric), `BestMeet` (Ref to Meets, shows names) and `BestDate` (Date). `BestMeet` and `BestDate` are the meet and date of the best result; on a tie, the earliest dated one (`BestDate` is empty when the best result's meet has no date). It is part of the contract, and the app reads personal bests from it: the app never calculates them. If it is missing or renamed, the document check fails.

Grist keeps a summary table only while a view section uses it. The contract therefore also includes a page named `Personal Bests` (the desktop view of personal bests) that shows the summary table. Do not delete the page.

### Ref columns show names
`Results.Athlete`, `Results.Event` and `Implements.Event` show the target's `Name`, not the row id (Grist `visibleCol`), and so do the summary table's Athlete, Event and `BestMeet` columns. `Results.Meet` shows `Meets.Label`, so meets with the same name can be told apart.

On a document without `Meets.Label`, or whose `Results.Meet` shows another column, the app log and `--check` list the suggestion "Grist's meet picker can't tell same-named meets apart" with the hint to run `bestyet-init`, and the Meets screen shows "The Grist document needs an update. See the app log for details." The app still works. The tip goes at the first check after `bestyet-init`.

### Reference formulas (to recreate the schema in a fresh document)

`Results.Value` (regular formula, Numeric):
```python
s = str($Mark).strip().lower().rstrip("ms").replace(",", ".")
if not s:
  return None
if ":" in s:
  m, sec = s.split(":")
  return int(m) * 60 + float(sec)
return float(s)
```

`Results.IsPB` (regular formula, Bool):
```python
if $Value is None or not $Event:
  return False
vals = [r.Value for r in Results.lookupRecords(Athlete=$Athlete, Event=$Event, Implement=$Implement) if r.Value is not None]
best = min(vals) if $Event.Kind == "Time" else max(vals)
return $Value == best
```

`Results.Date` (regular formula): `$Meet.Date`

`Results.IsNewPB` (regular formula, Bool):
```python
latest = max((r.Date for r in Results.all if r.Date), default=None)
if not ($IsPB and $Date and $Date == latest):
  return False
tied = Results.lookupRecords(Athlete=$Athlete, Event=$Event, Implement=$Implement, Value=$Value)
return all(not r.Date or r.Date >= $Date for r in tied)
```

`Meets.ResultCount` (regular formula, Int): `len(Results.lookupRecords(Meet=$id))`

`Meets.Label` (regular formula, Text, display-only; the number in the key line is the `BESTYET_LABEL_KEY_END` setting as a day count, so the check and the init script use the formula built from the setting, and a changed setting is a differing formula):
```python
try:
  days = 766644 - $Date.toordinal()  # days to 2099-12-31
except (AttributeError, ValueError):  # empty, or text in the Date cell
  return "[ZZZ] %s" % $Name
n = min(max(days, 0), 36 ** 3 - 2)
key = ""
for _ in range(3):
  n, d = divmod(n, 36)
  key = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[d] + key
day = "%d %s" % ($Date.day, $Date.strftime("%b"))
if $Date.year != TODAY().year:
  day += " %d" % $Date.year
return "[%s] %s · %s" % (key, $Name, day)
```

`Results.Grade` (trigger formula, recalculate when `Athlete` changes): `$Athlete.Grade`

`Results.Division` (trigger formula, recalculate when `Athlete` changes): `$Athlete.Division`

`Results.Implement` (trigger formula, recalculate when `Event` or `Division` changes):
```python
g = $Grade or $Athlete.Grade
d = $Division or $Athlete.Division
match = Implements.lookupOne(Event=$Event, Grade=g, Division=d)
return match.Weight if match else ""
```
(Do not name a variable `rec`; Grist reserves it.)

`Results_summary_Athlete_Event_Implement.Best` (summary table, grouped by Athlete, Event, Implement):
```python
vals = [r.Value for r in $group if r.Value is not None]
if not vals:
  return None
return min(vals) if $Event.Kind == "Time" else max(vals)
```

`Results_summary_Athlete_Event_Implement.BestMeet` (summary table, Ref to Meets):
```python
if $Best is None:
  return None
tied = [r for r in $group if r.Value == $Best]
dated = [r for r in tied if r.Date]
return min(dated, key=lambda r: r.Date).Meet if dated else tied[0].Meet
```

`Results_summary_Athlete_Event_Implement.BestDate` (summary table, Date): `$BestMeet.Date`

## Grist API notes

- Auth header: `Authorization: Bearer <GRIST_API_KEY>`.
- Records: `GET /api/docs/{doc}/tables/{table}/records` (optional `filter` JSON and `sort`), `POST .../records` with `{"records":[{"fields":{...}}]}`, `PATCH .../records` with `{"records":[{"id":N,"fields":{...}}]}`, and `POST .../data/delete` with a JSON array of ids.
- SQL (SELECT only): `POST /api/docs/{doc}/sql` with `{"sql":"...","args":[...]}`.
- Ref columns are numeric row ids in both directions. Resolve names to ids by loading Athletes, Events and Meets per request, or cache briefly in memory with a short TTL (data is edited directly in Grist too).
- Date columns are Unix seconds at UTC midnight (for example 1 Nov 2026 is `1793491200`). Convert with no time zone applied, so the date entered is the date stored and shown; the configured time zone is only used to work out today's date.
- Setting up a column: `recalcDeps` of a trigger column is sent as `["L", colRef, ...]` in an update after the column is created, not in the create call. `visibleCol` needs a display column too: set it, then apply `SetDisplayFormula` (for example `$Athlete.Name`). Both were checked against a running Grist.
- Verify behaviour against the running Grist version rather than assuming newer endpoints.

## Screens (mobile first, thumb friendly)

1. **Home / PBs**
   - Athlete switcher at the top: chips, replaced by a dropdown when they would need a third row (without scripting the chips just wrap). After a dropdown choice by touch it drops focus; keyboard and other input keep it.
   - PBs grouped by `Events.Category` (a blank category shows as "Other"), each showing event, best mark, implement if any, and the date and meet of the PB result (`BestDate`, `BestMeet`).
   - A small "new PB" badge for results where `IsNewPB` is true.
   - A card per category (heading in capitals), two lines per best: event (and implement) with the mark on the right, then date and meet. The badge sits just left of the mark, or under it when space is tight.
   - Marks: at least two decimals, extra ones kept; `s` under 60 seconds, `m:ss.ss` from 60, `m` for distances, no unit for a blank `Kind`.
   - Dates: `18 Apr`, with the year only when it is not the current year (in `TZ`).
   - Order: categories as the `Category` choices, then any that is not a choice, then "Other". Events with a number in their name first, by number, then by name. One event's implements newest best first, then by implement text.
   - A row with no event or best is hidden, and a missing date or meet is left out. With nothing to show: "No personal bests yet." Rows are not tappable and nothing collapses.
2. **Meets**
   - Newest first, showing name, date, location and result count (`ResultCount`).
   - Tabs "PBs" (read out as "Personal Bests") and "Meets"; the list is at `/meets`. All meets, in one flat card: no athlete switcher, year headings or paging.
   - Two lines per meet: name with the count on the right (under the name, still on the right, when they do not fit side by side), then date and location. Dates as on Personal Bests.
   - Order: by date, future meets included as they are, so at the top. Meets with no date go last. Same date (or none): most recently added first.
   - Count: "5 results", "1 result" or "No results"; left out when the cell is empty or an error.
   - A missing date or location is left out. A meet with a blank name is hidden. With nothing to show: "No meets yet. Add one with + New." A row opens the meet.
   - A row is read out as the meet's name, with the count, date and location as its description.
   - Back to Meets shows fresh data at the scroll position it was left at.
   - A compact "+ New" button (read out as "New meet") right of the "Meets" heading opens New meet at `/meets/new`: name, date (native date input, today in `TZ`), location (optional, empty). "Add meet" and "Cancel" side by side. After saving, the new meet opens in place of the form in history.
   - Location offers past locations as it is typed (a `datalist`): each non-empty `Meets.Location` once, ignoring case, in the Meets order (most recent first). Any other location can still be typed.
3. **Meet detail**
   - Header with name, date and location, plus edit.
   - Results grouped by athlete, with PB badges and place.
   - At `/meets/<id>`, with the Meets tab marked (read out only as "Meets"), a "‹ Meets" link above the name and "Edit" on its right. The name is the heading; date and location go under it as on Meets, and a missing one is left out. An unknown meet, or one with a blank name, is "That page does not exist." (404).
   - "‹ Meets", and the Meets tab here and on the meet forms, go up as Back does: back in history to the nearest Meets entry when one is behind, however many steps (reached from it in this tab, and that entry is still there), else Meets replaces the page in history. So Back from Meets never lands on a meet. Without scripting it is a plain link to Meets. The "‹" is not read out.
   - Edit meet at `/meets/<id>/edit`: the same form, filled in, with "Save" and "Cancel" side by side. After saving, the meet opens: back in history to the meet when it is the page behind, loaded fresh and still with Meets behind it, else in place of the form.
   - Cancel goes up as "‹ Meets" does, to Meets (New meet) or the meet (Edit meet): back in history to the nearest entry for it, else in place of the form.
   - The forms are plain forms, so they work without scripting: saving opens the meet (303) and Cancel is a plain link. With scripting, the button is off while a form is sent, and a form waits 20 s before "Could not save. Check the connection and try again." with what was typed kept. Pages wait 10 s. While the app serves a page or a form, each Grist call gives up after 5 s; the init script and the document check wait 15 s, so a slow write is not given up half-done.
   - A card per athlete (heading in capitals), athletes by name. Rows as on Personal Bests: event (and implement) with the mark on the right, then the place ("1st", "2nd"), left out when empty or below 1.
   - One badge: "New PB" when `IsNewPB` is true, otherwise an outlined "PB" when `IsPB` is true.
   - Order within an athlete: events as on Personal Bests, then by implement. A result with no athlete, event or `Value` is hidden. With nothing to show: "No results yet."
   - A persistent "Add result" bar. Flow: athlete chip (remember the last athlete), event picker (grouped by `Events.Category`, recent events first), mark field with `inputmode="decimal"` (with an "m:ss.ss" helper for times), optional place. Save returns to the same screen with athlete and meet kept, ready for the next result. The meet is never asked for.
   - A "+ Add result" bar sits above the tabs. It opens a panel above it, over the results (sliding up; not with reduced motion), headed "Add result" with a × to close it; Escape closes it too (not from inside a dropdown, which it may only be closing). While it is open the bar is hidden. Opening and closing add no history entry and keep the scroll. Open, the meet is at `/meets/<id>/add`, so without scripting the bar and × are links to the page with the panel open or closed.
   - The panel: the athlete chips (as on Personal Bests, the same remembered athlete, in the address as `?athlete=`), then event, mark and place, and "Save". The whole form shows with no athlete chosen (none remembered); saving then says "Choose an athlete." Choosing an athlete keeps what was typed (without scripting it loads the form empty). The picker's first group, "Recent", is the athlete's last five events, most recently entered first; then the categories as on Personal Bests, without the events already under "Recent" and without a category that leaves empty. Opened from the bar, the event picker has the focus, or the athletes with none chosen (the picker once one is).
   - The mark's hint follows the event: "Seconds, like 13.45" for an event in the `Sprints` category, "Seconds, or 2.15.30 for 2:15.30" for any other `Time` event, "Metres, like 4.52" for a `Distance` event, and "Like 13.45, or m:ss.ss" with no event chosen or a blank `Kind` (and always, without scripting, until the form is sent).
   - After saving, the panel stays open for the same athlete, saying "Added 100m: 13.20 s, 1st." (read out), with the event picker focused for the next result. The new result is lit up for a moment in the list, scrolled into view above the panel (marked with a bar instead, with reduced motion). The form is sent as the meet form is.
   - Tap a result to edit or delete it: its row opens the Edit result panel (below).
4. **Edit result:** Athlete, Event, Mark, Place. Meet shown but changeable.
   - A row opens the same panel as Add result, filled in, headed "Edit result" with a ×, over the meet (sliding up, the row marked while it is open). Open, the meet is at `/results/<id>/edit` (the result's own meet), so without scripting the row is a link to that page. The "+ Add result" bar is hidden while it is open. Opening and closing add no history entry and keep the scroll; Escape and × close it, and the focus goes back to the row (the "+ Add result" bar if the row is gone). Opened, the athlete dropdown has the focus. An unknown result, or one with no meet, is "That page does not exist." (404).
   - The panel: athlete (dropdown), event (the same picker, with Recent for the result's own athlete; changing the athlete dropdown does not refresh it), mark (with the hint for the event) and place, then meet (dropdown, newest first, as "Name · 18 Apr"), "Save", and "Delete".
   - Only the fields that were changed are sent (the form carries how it opened), so a result keeps its `Grade`, `Division` and `Implement` unless its athlete or event changes. Nothing changed writes nothing and just closes the panel, quietly, even if the result was deleted elsewhere meanwhile.
   - After saving, the panel closes and the meet stays, refreshed, with "Saved 100m: 13.20 s, 1st." (read out) and the row lit up as for Add. If the meet was changed, the row leaves the list and the message says where it went: "Saved 100m: 13.20 s, 1st. Moved to Demo Meet 1."
   - Delete asks first: tapping "Delete" shows a red "Delete this result?", which deletes, and "Cancel" beside it, which goes back to "Delete" (as does closing the panel and opening it again). Nothing else turns it back. Without scripting a fold-out under the form holds the question and the button. Nothing is read from Grist before deleting. After deleting, the meet stays with "Deleted 100m: 13.20 s." (the text travels in the address as `?deleted=`, shortened to 60 characters, shown as text only).
   - The forms are sent as the meet form is.

Out of scope for v1: charts, offline queue, multi-user accounts, editing Athletes, Events or Implements (done in Grist).

## Validation and errors

- Validate `Mark` before sending. Accept a number such as `2.98` or `13.45`, or `m:ss.ss` such as `2:15.30`. Strip a trailing `m` or `s`. A decimal keypad has no colon, so `m.ss.ss` (`2.15.30`) is taken as `m:ss.ss` and stored with the colon: exactly two separators (`.` or `,`), 1 to 4 digits of minutes, exactly two digits of seconds below 60, then at least one digit. Anything else with two or more separators (`1.2.3`, `2.15.30.5`, `2.15.`) is rejected, as is a unit on it; `2.15` alone is a number (2.15). For a `Distance` event minutes and seconds, typed either way, are refused: "A distance is metres, like 4.52." Reject anything else with a clear inline message, because the Grist `Value` formula throws on junk.
- A mark with more than two decimals should warn but is allowed. The form comes back with the warning, and sending the same mark again saves it.
- Add result: an event is needed ("Choose an event."); a place, if given, is a whole number from 1 ("Enter a place as a whole number, like 3."). Athlete, Event, Meet, Mark and Place (when given) go in one create call.
- Edit result: the same checks, plus an athlete ("Choose an athlete.") and a meet ("Choose a meet."). Only a changed athlete, event or meet is checked against Grist (a changed mark with minutes also reads the events, to refuse it for a distance); nothing else is read before saving. A mark stored with more than two decimals is not warned about again. An emptied place is stored empty. Any failed Grist call, a read before the save or the rebuilding of the form included, keeps the form as typed with "Could not save. Check the connection and try again." (with scripting the page is not replaced at all), as for Add result. Saving a change to a result that no longer exists is "This result no longer exists.", the panel closes and the meet is refreshed. Deleting one that is already gone (deleted elsewhere, or a delete sent twice) is not an error in Grist, so it says "Deleted …" as any delete does.
- Show Grist API errors as readable messages, never as raw tracebacks, and never include headers or keys. A form that Grist could not save is shown again as sent, with the message above it. For Add result, any failed Grist call while saving, a read before the add included, keeps the form as typed with "Could not save. Check the connection and try again." (with scripting the page is not replaced at all).
- Meet form: a name and a date are needed ("Enter a name.", "Enter a date."); text is trimmed, and runs of spaces inside a name are stored as one. A meet with the same name (ignoring case and all extra spaces) and date as another is refused: "There is already a meet called “Name” on 18 Apr." with a link to it. The same name on another date is allowed.
- Forms are only taken from the app's own pages: a request whose `Sec-Fetch-Site` is not `same-origin` or `none` (or, without it, whose `Origin` names another host) is refused (403), as there is no login.

### When the document cannot be used

- The app starts even when the check fails or Grist cannot be reached; only a missing or invalid setting stops it.
- While it fails, every page says, with status 503, that BestYet isn't working right now and will come back once fixed, then in a secondary "For admins" block what is wrong and what to do (the check's findings included), with command and setting names set as code. Nothing is read or saved: with scripting a sent form stays as typed with "Not saved: …", without it the page says "Not saved."
- The check runs every minute in the background, so no page waits for it, and the app recovers without a restart, at the first good check.
- After a good check, a failure that may pass by itself (no answer, a timeout, HTTP 429 or 5xx) counts only when the next check fails too. A document that fails the contract, and any other failure, counts at once.
- `/health` answers from the last check: 200 `{"status": "ok"}`, or 503 `{"status": "error", "reason": "..."}`. The reason says what is wrong and what to do, without the findings.
- Neither shows the API key, the document id, the Grist address or what Grist replied.

## Environments and document initialisation

Run the app against a separate Grist document per environment. Development and tests use a TEST document with invented data. Production uses its own document. The document id is just `GRIST_DOC_ID`, so switching environments is a configuration change with no code change.

### Init script (a deliverable)

The repo must include a script, with documentation in the README, that sets up a document so the schema contract above is satisfied. It is the executable form of this spec, and it is how anyone installs the app on a fresh Grist document.

Requirements:
- Guided mode: run with no options in a terminal, it asks for what it needs (the document, or the workspace and name for a new one), shows the plan and asks before changing anything. Options skip the questions (it still asks for a value that is missing, such as `--create` without `--workspace`). It never prompts without a terminal or with `--check`.
- Uses Grist's REST API only, with the same `GRIST_URL` and `GRIST_API_KEY` settings as the app.
- Can create a new empty document in a given workspace (for example `--create --workspace <id-or-name> --name "..."`), or set up an existing empty document given by `GRIST_DOC_ID`.
- Creates the tables, columns, Choice lists, Ref links, the computed and trigger formulas from "Reference formulas", column labels where the contract names one (`Athletes.Division`: "Default division"; the check matches on column id only), and the PB summary table with its `Best` column. The summary table is created through a view section on the `Personal Bests` page, only if that page is missing; an existing page is never changed. Page names match ignoring case and surrounding spaces, so an existing `Personal bests` page counts (here, in `--check` and in the app's document check). It sets `visibleCol` on the Ref columns listed under "Ref columns show names", and creates no other pages or forms (the other pages are Grist's own raw-data views).
- Optionally seeds the Events table (`--seed-events`, the default event list with each event's category) and the Implements table (`--seed-implements`, sample weights by grade and division). Both are opt-in, so a user can end up with empty tables. Each seed adds only the events it needs: `--seed-implements` the events its rows use (Discus and Shot Put), `--demo-data` the events its results and those implements use. Existing rows (including their category) are never changed or duplicated.
- Optional `--demo-data`: loads a few fictional athletes, meets and results so the app has something to show. It is a plan step like the others and also seeds the Implements and the events it needs. The demo data must be obviously fake. It only loads into a document whose Athletes, Meets and Results tables are all empty (or one the script has just created), and otherwise refuses. This protects real data without restricting what the document is called.
- `--create` never creates a second document with the same name in a workspace: in a terminal it asks whether to use the existing one instead, and without a terminal (or with `--yes`) it refuses.
- Makes no assumptions about the environment: it works on a document with any name, against any Grist server. `--create` defaults to the name "BestYet" and accepts any `--name`. Nothing in the script or the app may require a particular name or marker, so anyone can set up a fresh production document with it.
- Idempotent: running it again on an already initialised document makes no changes and says so. It never drops or renames anything, never changes rows, and never changes a column's type or whether it is a formula column (those are listed for a fix in Grist).
- Brings an existing document up to the contract: where a contract column's formula, trigger settings (`recalcWhen`, `recalcDeps`) or shown column (`visibleCol`) differs from the contract, the plan lists it under "Changes to existing columns" with what it is now and what it will be. Nothing changes until the user confirms; one confirmation covers the whole plan, and `--yes` applies it too. A column of another type gets no change, and the columns in `BESTYET_KEEP_COLUMNS` are listed as kept and left as they are.
- Optional `--check`: validates an existing document against the contract and reports every difference (exit non-zero), marking those `bestyet-init` does not change "(fix in Grist)". A differing formula or trigger setting is a difference too. A display-only difference (a shown column, or a display-only column that is missing or has another formula) is listed under `Suggestions:` instead, with the hint to run `bestyet-init`, and does not fail the check. Kept columns are not reported. The app reuses the same check, at startup and then every minute.
- Refuses to modify a document that already has unrelated tables unless the owner passes an explicit flag. The one exception is Grist's empty default table (`Table1`, columns A, B, C) in a document the script has just created: it is removed only if it is the only table, has only the default columns and has no rows, and otherwise left with a warning.
- Prints the whole plan before changing anything and asks for confirmation (`--yes` skips the prompt; `--dry-run` only prints the plan). Without a terminal and without `--yes` or `--dry-run` it refuses. Suitable as a one-off container command: configuration from environment variables only, output on stdout/stderr, nothing written to disk.
- Prints what it did, never prints the API key, and exits non-zero on failure.

The script is exercised by its own tests: initialise a fresh TEST document, then run the contract check against it, then run the app's integration tests against it.

## Testing

- Unit tests for mark validation and Ref resolution.
- An integration test script that creates a throwaway meet and a throwaway result, checks that `Value`, `Grade`, `Division`, `Implement`, `IsPB`, `IsNewPB` and the meet's `ResultCount` come back as expected, then deletes exactly what it created. Never leave test rows behind and never touch other rows.
- Safety guard (test suite only): any test that writes, deletes or loads demo data must first read the target document's name and refuse to run unless the name contains `TEST`. Integration tests run against the TEST document only, and are skipped by default in CI. This guard lives in the test fixtures and contributor tooling. The app and the init script must not depend on it, so they stay usable on any document, including a production one. Document the guard in CONTRIBUTING, not in the user-facing setup instructions.

## Packaging

- A small, non-root image with a healthcheck (`/health`), writing nothing to disk.
- Public defaults must be sensible for any user, not tied to one setup. The image, service and container are all named `bestyet`. `compose.example.yml` uses placeholder values (`GRIST_URL`, `GRIST_DOC_ID`, a secret `GRIST_API_KEY` from `.env`), a default `PORT` of 8585, no host-specific labels, no fixed `user:` unless the image needs one, and no volumes. Reverse-proxy and platform labels are optional extras shown as commented examples. Container naming conventions, hostnames and platform labels belong only in a private, untracked deployment file.
- A README covering local development, environment variables, how to test from a phone, and deployment.

## Possible later work

- A progress sparkline per event (data: Results filtered by athlete, event and implement, ordered by `Date`).
- An offline queue for entry with no signal.
