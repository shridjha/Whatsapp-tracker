# Spec: dashboard — V1

Status: proposed (revised 18 Dec: budgets removed)
Module of [capability-map.md](capability-map.md). Depends on [core](SPEC-core.md).

## Objective

A private web page where the user sees where the money went in any month and fixes mistakes: edit, delete or add entries, and manage categories. Corrections made by chat reply show here at once, since both read the same rows. Login is a one-time link from WhatsApp; there is no password.

Covers PRD: user stories 6–8; F7–F10; Privacy requirements.

## Login and Session (F7)

- `GET /login?t=<token>`: `redeem_login_token`. Success → set session cookie, redirect to `/`. Failure → page "This link has expired or was already used. Ask the bot anything on WhatsApp for a new link." (same message for every failure).
- Session: Starlette `SessionMiddleware` signed with `SESSION_SECRET`, holding only `user_id`; `max_age` 30 days; cookie `HttpOnly`, `Secure` (off only in local dev), `SameSite=Lax`.
- Every page except `/login` and `/health` requires a session; without one → page "Ask the bot anything on WhatsApp to get a login link."
- `POST /logout` clears the session.

## Pages

All pages take `?month=YYYY-MM` (default: current IST month) and have previous/next month links.

### `GET /` — Month view (F8, story 7)

- Total spent; change vs last month (₹ and %; "—" when last month is 0); daily average (total ÷ days elapsed for the current month, ÷ days in month for past months).
- Category breakdown: doughnut chart plus a table (category, amount, share %).
- Daily trend: bar chart, one bar per day of the month.
- Recent entries: latest 10 of that month, linking to the entries page.
- Charts use Chart.js from a CDN; each chart also has the same numbers as a table, so the page works without JS and with screen readers.

### `GET /entries` — Entries (F9, story 8)

- List of the month's entries, newest date first: date, label, amount, category, source; optional `?category=<id>` filter.
- `POST /entries` add (date, label, amount in rupees, category); `source = dashboard`.
- `POST /entries/{id}` edit any of those four fields.
- `POST /entries/{id}/delete` soft delete, after a browser `confirm()` prompt.
- Amount through `rules.to_paise`; invalid input re-shows the form with an error, nothing saved.

### `GET /categories` — Categories (F10)

- List of your categories with this month's spend in each.
- `POST /categories` add; `POST /categories/{id}/rename`; `POST /categories/{id}/delete` after `confirm()`, explaining entries move to Other.
- "Other" shows no delete button and the route refuses it.

## Rules

- `user_id` comes only from the session, never from the URL or form.
- An entry or category id of another user → 404.
- After every POST, redirect back to the page (post/redirect/get).
- Plain HTML forms, readable on a phone (single column under 600 px), labels on every input.
- `# shortcut:` no CSRF token; `SameSite=Lax` blocks cross-site POSTs in current browsers. Add tokens before the public launch.

## Testing (`tests/test_dashboard.py`)

FastAPI `TestClient` against the test DB.
- Token redeems once; second use and expired token show the failure page; session cookie set on success.
- Pages without a session do not show data.
- User A's session cannot view, edit or delete user B's entry or category (404).
- Month view numbers for a seeded month: total, vs last month, daily average for past and current month.
- Add, edit, delete entry change the totals; invalid amount saves nothing.
- Delete category moves its entries to Other; deleting Other is refused; duplicate category name is refused.

## Success Criteria

- All tests above pass.
- Manual check on a phone browser: login from the WhatsApp link, open last month, fix a category, totals update.
