# GOAM on Railway with PostgreSQL

This is a separate deployment. The existing app and its data are unchanged.
The Railway version stores accounts, photos, login attempts, courses, tees,
players, pairings, scores, and scorecard rows in PostgreSQL relational tables.
JSONB attributes preserve flexible fields while the main entities and their
relationships have queryable columns and keys. Exports are generated in memory.

The Hugging Face AI chat is not included. Single-player handicap lookup and
admin-only Excel/CSV batch lookup use a headless Chromium browser hosted on Railway
to log in directly to Handicaps.co.za. HNA credentials are entered for each
lookup or batch and are not saved to PostgreSQL. Each batch lookup's spreadsheet
rows and results are retained in PostgreSQL for history; credential fields are
excluded. These runs are stored in `goam_handicap_lookup_runs`. A batch logs in
once and searches sequentially; results and errors are shown before download.
Excel membership numbers should be stored as text to preserve leading zeroes.
Course handicaps in the calculator and HNA lookup use the full calculation and
round to the nearest whole number, with half strokes rounded upwards.

Admins can use **Admin > Annual HI Caps** to retrieve and refresh provisional
caps for the coming year from November, and during January before the 31st.
These drafts do not replace the current year's caps. From 31 January, retrieve
and confirm the current HNA indexes to set final caps. Review HNA names and
values before saving. Failed lookups can be retried or entered manually;
players joining later can be processed the same way. A lookup uses the index
available at the time, not a historical snapshot; drafts are not automatically
confirmed and cannot substitute for a fresh final lookup or manual entry.
Changing a cap or membership number in Player Manager, or changing an imported cap,
marks it unconfirmed until it is confirmed through Annual HI Caps.

From 2027, HNA lookups use confirmed caps stored in GOAM; batch lookup ignores
caps in the uploaded spreadsheet. Players who cannot be uniquely matched or
lack a confirmed cap for the current year have no GOAM handicap calculated.
Lookups use the lower of the current HNA index and the annual cap. Direct score entry
requires the calculated course handicap to be entered; the cap is not a
course handicap.

Admins can add, edit, archive and restore player records in **Admin > Player
Manager**. Player records do not create or disable login accounts. Archived
players retain their accounts, scores and pairing history, but are excluded
from new pairings, new score entry and cap updates. Existing rounds can still
be corrected for players already recorded in them.

Name and nickname corrections retain former names as identity aliases; stored
historical scorecards and pairings are not rewritten. Standings and profiles
link unambiguous aliases to the current player name. Ambiguous recorded names
are reported instead of being assigned to a player automatically. A player
rename does not change their login username or account details.

Player imports preserve archived records and player name history. A full
player import cannot omit active players: include them or archive them first.
Archived records omitted from a full import are retained.

The admin-only Course Map uses optional `Latitude` and `Longitude` columns in
`Course_Information.xlsx` (decimal degrees). Include both values for each
course; they may be repeated across tee rows. Existing locations are preserved
when a full course-data upload omits the coordinate columns. Hover over a map
marker to see the logged-in player's best, worst and average strokes and IPS
from recorded rounds at that course (strokes and IPS are ranked independently).
Select a marker to view its tee names, slope ratings, course ratings and pars.
Course names are matched using known aliases and common club-name suffixes;
ambiguous course names are not linked automatically.
Admins can also create and edit courses and tees directly in Course Manager.
Archiving hides a course from the map and handicap selectors while preserving
its data and historical scores or pairings.

The admin Data Manager accepts Excel and CSV uploads for courses, players,
pairings, and scores. The uploaded records are stored in PostgreSQL relational
tables and read back from PostgreSQL; original upload columns are retained with
the records except credential-like fields. A scores CSV must contain `Month`
and `Course` columns.

New users register with their full name and password, and may provide an
optional HNA membership number. The full name must contain at least two names,
using letters and hyphens with a single space between names. A username is
created from all names, for example `Mary Anne Smith` becomes `Mary.Anne.Smith`.
The registration screen displays a read-only preview; the final username is
shown after registration. The number is stored as entered (including
leading zeroes) and shown to administrators for review. Registrations are
created as unverified member accounts and require administrator approval in
User Management before sign-in. Login is case-insensitive. If a username is
already taken, a numeric suffix is added and displayed to the user. Account
emails and email notifications are no longer used. Approved members can create
a one-time recovery code in My Profile after signing in and verifying their
current password. They must save it securely: it is shown only once and can
reset their password from the login screen. After use, they should create a new
code. Creating a code replaces the previous one; changing a password also
invalidates any saved code. Members without a saved code
and administrators must contact an administrator for a password reset in User
Management. Recovery codes cannot be used for admin accounts.

## Migrating existing accounts to usernames

This is an offline, one-time migration. Stop the Railway application and any
other writers first, take and verify a database backup, and keep the app stopped
until the migration and deployment are complete. Existing passwords, photos,
roles and approval status are preserved. Login-attempt history is cleared.

On a trusted machine, create a private JSON file outside the repository. Include
**every** existing account exactly once, with its old email as key and the
manually assigned unique username and full player name as values:

```json
{
  "old-address@example.invalid": {
    "username": "Example.Player",
    "name": "Example Player"
  }
}
```

Use the existing account list from a trusted administrator or database client;
do not post or commit the mapping. Assigned usernames must be unique ignoring
case; numeric suffixes can be specified manually for duplicates. The name
links the account to player statistics. Account email fields are removed;
player datasets and backups are not modified.

With `DATABASE_URL` set securely to the existing PostgreSQL database, run from
this folder:

```powershell
.\.venv\Scripts\python migrate_usernames.py --mapping C:\private\goam-usernames.json
```

The migration validates the complete mapping and requires a verified admin
before modifying anything. It runs in a single transaction. Deploy this app
version after it succeeds; the old app cannot use the migrated schema and this
version will not start against the old schema. Tell each user their assigned
username securely and verify admin sign-in before reopening the app. Securely
remove the mapping when no longer needed. Backups and the PostgreSQL storage
system may still retain old email data.

## Deploy

1. Create a Railway project with a PostgreSQL service and an application
   service from this repository. Set the application's root directory to
   `railway_postgres` so Railway builds its `Dockerfile`.
2. Set the application's `DATABASE_URL` to the PostgreSQL service's
   `DATABASE_URL` reference. Railway supplies `PORT`; the container binds to it.
3. Generate a public domain for the application service. Run one instance
   initially. The app creates its tables on startup, but no accounts are
   provisioned automatically.
4. Import your existing data once, as described below, then sign in using an
   imported verified admin account. Never place the database URL in source code.

## One-time import

Back up the database and source files first. The importer refuses a nonempty
database, imports in one transaction, and stores the canonical JSON datasets
as relational rows. It preserves bcrypt password hashes and does not copy login
attempts, verification/reset tokens, or the legacy `password` field. Existing
`.jpg` profile photos are imported for matching accounts. It requires
`user.json`, `course_data.json`, `players.json`, `pairings.json`,
`goam_scores.json`, and `scorecard_template.json`; it also imports
`generated_scorecard.json` and `goam_rounds.json` when present. On startup,
legacy document rows are converted to relational rows and removed from the
document table automatically.

The one-time import treats these JSON files as canonical; separate CSV/XLSX
variants are not imported independently. Later Excel or CSV uploads through
the admin data manager update PostgreSQL relational tables. The app reads these
datasets from those tables; original upload columns are retained with each
record, except credential-like columns. A GOAM Scores CSV must include `Month`
and `Course` columns; Excel score workbooks use worksheet names.

Legacy `NaN` values are imported as JSON `null` because PostgreSQL does not
support `NaN` in JSON. At least one imported admin must already be verified.

Run the import from a trusted machine that can reach the Railway database.
Use Railway's public TCP proxy connection URL when running outside Railway's
private network, and keep it secret. In PowerShell, from this folder:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:DATABASE_URL = '<Railway PostgreSQL public connection URL>'
.\.venv\Scripts\python migrate.py --data-dir ..\data --mapping C:\private\goam-usernames.json
```

Alternatively, execute the importer in a trusted Railway environment with
access to both the source data and the private `DATABASE_URL`. Source data
is deliberately not bundled with this version. The mapping has the same
format as above and must cover every account in `user.json`.

## Local development

Use Python 3.11 and a PostgreSQL database. For local access, copy `.env.example`
to `.env` and set `DATABASE_URL` to the Railway PostgreSQL public TCP proxy URL.
The local `.env` file is git-ignored; never commit or share it. The app reads
`DATABASE_URL` from the process environment first, then from `.env`. After installing requirements, run
`python -m playwright install chromium` to install the browser; Linux may also
require Playwright's system dependencies. The importer and app use the same
`DATABASE_URL`; start with `streamlit run app.py` from this folder. Set up regular
PostgreSQL backups before using the Railway deployment for live data.
Avoid simultaneous edits of the same generated scorecard: it is a shared
document and a later save can overwrite another user's edits.

## Verification

`python -m unittest discover -s tests` runs focused tests. PostgreSQL
integration tests require `GOAM_TEST_DATABASE_URL` pointing to a **disposable
empty database**; they create and remove test data. Never use a production
database for tests.
