# Spec: dashboard — V1

Status: built (revised 18 Dec: budgets removed; revised 24 Dec: new design in the style of Google's Material 3, all in one green, with a category ring)
Module of [capability-map.md](capability-map.md). Depends on [core](SPEC-core.md).

## Objective

A private web page where the user sees where the money went in any month and fixes mistakes: edit, delete or add entries, and manage categories. Corrections made by chat reply show here at once, since both read the same rows. Login is a one-time link from the chat; there is no password.

Covers PRD: user stories 6–8; F7–F10; Privacy requirements.

## Login and Session (F7)

- `GET /login?t=<token>`: `redeem_login_token`. Success → set session cookie, redirect to `/`. Failure → page "This link no longer works. It has expired or was already used. Ask the bot anything in the chat for a new link." (same message for every failure). In a browser that is already logged in, a used or expired link opens `/` instead, so old buttons in the chat keep working.
- Session: a `session` cookie holding only `user_id`, signed with `itsdangerous` and `SESSION_SECRET` (read when needed, like every other setting), valid 30 days; `HttpOnly`, `SameSite=Lax`, `Secure` when `BASE_URL` is https. Pages send `Cache-Control: no-store`.
- The access log shows `/login?t=…`, never the token.
- Every page except `/login` and `/health` requires a session; without one → page "Ask the bot anything in the chat to get a login link."
- `POST /logout` clears the session.

## Look

- One stylesheet, `templates/_style.css`: colour variables and text sizes first, then one block per component. Dark colours follow the phone's own setting until the light/dark button (top of Categories) is used; `POST /theme` keeps that choice in a `theme` cookie for a year, in that browser only.
- One green for everything; red only for errors and delete. Categories have no colour of their own (decided 24 Dec): the ring uses eight greens by size, the biggest category standing out most, so a category's green can change from month to month. The live database still has a `categories.color` column from an earlier design; nothing reads it.
- Every category has a line icon: the one saved in `categories.icon`, else a guess from the words in its name (English, Hinglish, Hindi), else its first letter. Drawings and words are in `app/dashboard/icons.py`. Other is always three dots.
- Fonts (Google Sans Flex, Noto Sans Devanagari for Hindi) are served from `/static`, never from another site, and kept by the browser for a year: a changed font needs a new file name.
- A tap shows at once: a pressed colour instead of the browser's blue box and, when it opens a page, a thin line at the top until the page comes. `_tap.js` (inline, the only script) does this, and shows one of the two lists on Month at a time; every page works without it (the Today box then only scrolls to the buttons). No page transitions, preloading or animation library: the owner's phone is a budget one.
- Colour is never the only sign: names, amounts and icons are always next to it.

## Pages

Month and Entries take `?month=YYYY-MM` (default: current IST month) and have previous/next month links. A bar at the bottom links Month, Entries, Categories and the add form.

### `GET /` — Month view (F8, story 7)

- Total spent; change vs last month (₹ and %; "Nothing logged in <last month> to compare" when it is 0; for the running month, against the same days of last month, e.g. "6% more than 1–18 November", so a half month isn't compared with a whole one); daily average in whole rupees (total ÷ days elapsed for the current month, ÷ days in month for past months).
- Two boxes under the ring, both links. Left, this month: today's total, an icon per category spent on today (biggest first; from the fifth on, three icons and "+2"), "Nothing yet" on ₹0, and the daily average; past months: only the average. It switches to the "By day" tab and scrolls to it, without loading a page. Right: the change vs last month; it opens that month. Both have the same quiet green: neither is a warning or a choice.
- `?month=` outside 2000 up to this month, or malformed, shows this month.
- Ring around the total: one slice per category, biggest first, with the category's icon where it fits; very small ones are drawn wide enough to see (decided 24 Dec; the bars below stay, because they compare better).
- "By category" and "By day" are both hidden when the page opens; a tap shows one, a second tap hides it, and opening one closes the other. Tapping the ring opens (and scrolls to) or closes "By category". Without scripts the ring and both buttons still work, only not one at a time.
- "By category": ranked bars, largest first, each row with the category, amount and share %, linking to that category's entries.
- "By day": bar chart, one bar per day of the month; the list under it has only days with spending. A huge day (like rent: at least 2.5 times the next one, at most three days, with three normal days left) has its bar cut short with a gap and its amount above it, so the other days can be read.
- No single entries here; they are on the Entries page (decided 24 Dec, to keep this page calm). The page needs two database visits.
- Charts are plain HTML, CSS and SVG drawn on the server (no chart library, nothing from a CDN); every number is also in text, so they work with screen readers.

### `GET /entries` — Entries (F9, story 8)

- List of the month's entries, newest date first, grouped by day with each day's total: label, amount, category, source; a row of links filters by category (`?category=<id>`).
- `GET /entries/new` empty add form with today's date; `POST /entries` add (date, label, amount in rupees, category); `source = dashboard`.
- `GET /entries/{id}` edit form, with what you wrote or said; `POST /entries/{id}` edit any of those four fields.
- `POST /entries/{id}/delete` soft delete, after a browser `confirm()` prompt.
- Amount through `rules.to_paise`; invalid input re-shows the form with the error under its field, nothing saved.

### `GET /categories` — Categories (F10)

- List of your categories with this month's spend in each.
- `POST /categories` add; `POST /categories/{id}/rename`; `POST /categories/{id}/delete` after `confirm()`, explaining entries move to Other.
- `GET /categories/{id}/icon` — a page of icons; tapping one saves it (`POST`, `icon=<name>`, empty for automatic) and goes back to the list. Not for Other (404).
- "Other" shows no delete button and the route refuses it.

## Rules

- `user_id` comes only from the session, never from the URL or form.
- An entry or category id of another user → 404.
- After every POST, redirect back to the page (post/redirect/get).
- Plain HTML forms, readable on a phone (one column, at most 720 px wide), labels on every input.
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
- Manual check on a phone browser: login from the chat link, open last month, fix a category, totals update.
