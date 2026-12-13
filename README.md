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

The Course Map uses optional `Latitude` and `Longitude` columns in
`Course_Information.xlsx` (decimal degrees). Include both values for each
course; they may be repeated across tee rows. Existing locations are preserved
when a full course-data upload omits the coordinate columns. On the map, select
a marker to view its tee names, slope ratings, course ratings and pars.
Admins can also create and edit courses and tees directly in Course Manager.
Archiving hides a course from the map and handicap selectors while preserving
its data and historical scores or pairings.

The admin Data Manager accepts Excel and CSV uploads for courses, players,
pairings, and scores. The uploaded records are stored in PostgreSQL relational
tables and read back from PostgreSQL; original upload columns are retained with
the records except credential-like fields. A scores CSV must contain `Month`
and `Course` columns.

New users can register with their name, email and password, and may provide an
optional HNA membership number. The number is stored as entered (including
leading zeroes) and shown to administrators for review. Registrations are
created as unverified member accounts and require administrator approval in
User Management before sign-in. Email verification and password reset links are
not configured; administrators can also create verified accounts and reset
passwords in User Management.

## Email notifications

The app can send registration confirmations, new-registration alerts to
verified administrators, and account-approval notices through Resend. Configure
these Railway service variables:

- `RESEND_API_KEY`: an API key from Resend.
- `EMAIL_FROM`: a sender such as `GOAM <noreply@mail.example.com>`.
- `EMAIL_NOTIFICATIONS_ENABLED`: set to `true` to enable sending. It defaults
  to disabled, so registration and approval emails are not sent until you
  explicitly enable them.

Resend requires a domain you own to be added and verified before it can send to
members. Add the domain in Resend and publish its requested DNS records with
your domain provider. Never put the API key in source control or paste it into
chat.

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
.\.venv\Scripts\python migrate.py --data-dir ..\data
```

Alternatively, execute the importer in a trusted Railway environment with
access to both the source data and the private `DATABASE_URL`. Source data
is deliberately not bundled with this version.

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
