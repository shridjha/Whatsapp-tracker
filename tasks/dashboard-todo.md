# Tasks: dashboard — V1

Plan: [dashboard-plan.md](dashboard-plan.md) · Spec: [spec/SPEC-dashboard.md](../spec/SPEC-dashboard.md)
Test command: `set -a && . ./.env && set +a && .venv/bin/pytest -q tests/test_dashboard.py`

## D1: Login, session and page layout

**Description:** The one-time link from the bot logs you in for 30 days. Pages without a login show how to get one. One shared page layout with the menu (Month · Entries · Categories · Log out). Needs `SESSION_SECRET` in `.env` first (asked for separately).

**Acceptance criteria:**
- [x] `GET /login?t=…` with a fresh token sets the session cookie and redirects to `/`; the same token a second time, an expired token, or a made-up one shows "This link has expired or was already used. Ask the bot anything on WhatsApp for a new link."
- [x] Without a session, `/` (and later `/entries`, `/categories`, checked in D4 and D5) shows "Ask the bot anything on WhatsApp to get a login link." and no data; `POST /logout` ends the session.
- [x] The cookie is `HttpOnly` and `SameSite=Lax`, and `Secure` when `BASE_URL` is `https://`; the app refuses to start without `SESSION_SECRET`.
- [x] Forged, tampered and 30-day-old cookies are refused; the access log hides the token (checked with a real running server too).

**Verification:**
- [x] Tests pass: `tests/test_dashboard.py -k login`

**Dependencies:** none (core and bot done)
**Files:** `app/dashboard/routes.py`, `app/dashboard/templates/base.html`, `app/dashboard/templates/message.html`, `app/dashboard/templates/month.html` (placeholder until D2), `app/main.py`, `tests/test_dashboard.py`, `tests/conftest.py`
**Scope:** M

## D2: Month view: numbers and tables

**Description:** `GET /` shows one month (`?month=YYYY-MM`, default this IST month): total, change vs last month, daily average, a table by category, a table by day, and the latest 10 entries. Previous/next month links.

**Acceptance criteria:**
- [x] For a seeded month: the total, "▲ ₹X (+Y%) vs <last month>" (running month: vs the same days of last month) (or "—" when last month is ₹0), and the daily average (÷ days so far this month, ÷ all days for a past month) are right.
- [x] Category table (amount, share %) and day table match `month_summary`; latest 10 entries shown newest first.
- [x] A bad `?month=` value shows this month instead of an error; another user's expenses never appear.

**Verification:**
- [x] Tests pass: `tests/test_dashboard.py -k month`

**Dependencies:** D1
**Files:** `app/dashboard/routes.py`, `app/dashboard/templates/month.html`, `tests/test_dashboard.py`
**Scope:** S

## Checkpoint A
- [x] Full suite green; login works once and a month's numbers are right

## D3: Month view: charts

**Description:** Ranked bars by category and columns by day, in plain HTML and CSS (no chart library, no scripts). Changed from Chart.js + doughnut on 18 Dec: bars compare better, and no outside script is needed.

**Acceptance criteria:**
- [x] Category bars largest first, scaled to the largest; one column per day of the month, scaled to the biggest day; a tiny non-zero amount still shows.
- [x] The page has no scripts; the day chart has a text label, and every amount is also in text.

**Verification:**
- [x] Tests pass: `tests/test_dashboard.py -k chart`
- [x] Looked at in the browser pane at phone width with made-up data (dark mode); full look-through in D6

**Dependencies:** D2
**Files:** `app/dashboard/routes.py`, `app/dashboard/templates/month.html`, `app/dashboard/templates/base.html`, `tests/test_dashboard.py`
**Scope:** S

## D4: Entries: list, add, edit, delete

**Description:** `/entries` lists the month's entries (optional category filter) and lets you add, edit and delete them. Needs `repo.get_expense` in core.

**Acceptance criteria:**
- [x] Add (date, label, amount in rupees, category) saves with source `dashboard`; edit changes any of those; delete (after a browser confirm) hides it; the month total changes each time.
- [x] An invalid amount ("abc", 0, too large) or a missing field re-shows the form with an error and saves nothing.
- [x] Another user's entry id gives 404 for view, edit and delete.

**Verification:**
- [x] Tests pass: `tests/test_dashboard.py -k entries` and `tests/test_core.py -k get_expense`

**Dependencies:** D2
**Files:** `app/core/repo.py`, `app/dashboard/routes.py`, `app/dashboard/templates/entries.html`, `entry_edit.html`, `_entry_fields.html`, `_months.html`, `base.html`, `tests/test_dashboard.py`, `tests/test_core.py`

Also fixed: database totals came back as decimals, so any total with paise crashed `format_inr` (bot and dashboard); now cast to whole numbers, with a core test.
**Scope:** M

## D5: Categories: add, rename, delete

**Description:** `/categories` lists your categories with this month's spend, and lets you add, rename and delete them (entries move to Other).

**Acceptance criteria:**
- [x] Add and rename work; a duplicate name (any letter case) or an empty name shows an error and changes nothing.
- [x] Delete (after a confirm that says entries move to Other) moves its entries to Other; "Other" has no delete button and the route refuses it.
- [x] Another user's category id gives 404.

**Verification:**
- [x] Tests pass: `tests/test_dashboard.py -k categories`

**Dependencies:** D2
**Files:** `app/dashboard/routes.py`, `app/dashboard/templates/categories.html`, `tests/test_dashboard.py`
**Scope:** S

## Checkpoint B
- [x] Full suite green; another user's entries and categories give 404 everywhere

## D6: Phone-size look-through

**Description:** Ran the app on the Mac against the test database (wiped by every test run) with made-up expenses and fake settings, in the browser pane at phone width (375 px) and computer width (1280 px), light and dark.

**Acceptance criteria:**
- [x] Login link → month view → last month → fix a category → totals update, at phone width with no sideways scrolling on any page.
- [x] Every input has a label; every link and button is at least 24 px tall (fixed: "All entries ›" and "Cancel"); text is readable in light and dark.

**Fixes made:** empty comparison now reads "Nothing logged in <month> to compare"; dark-mode button text contrast (D4); category names in screen-reader labels (D5); bigger tap areas for two links.

**Verification:**
- [x] Screenshots at phone and computer width
- [x] Full suite still green after fixes (216)

## Checkpoint C (dashboard done)
- [x] Every test in SPEC-dashboard passes
- [x] Look-through done; fixes made
- [ ] Human review before going live
