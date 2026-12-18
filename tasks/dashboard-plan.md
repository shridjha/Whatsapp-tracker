# Implementation Plan: dashboard — V1

Source spec: [spec/SPEC-dashboard.md](../spec/SPEC-dashboard.md) (shared rules in [spec/capability-map.md](../spec/capability-map.md))
Tasks: [tasks/dashboard-todo.md](dashboard-todo.md) · Bot plan (T7 still open): [tasks/plan.md](plan.md)

## Overview

The private web page behind the link the bot sends. You open the link once, stay logged in for 30 days on that phone or computer, and can: see any month's spending (total, change from last month, daily average, by category, by day, recent entries), add, edit and delete entries, and add, rename and delete categories. It is part of the same app as the bot and reads the same database, so a fix made in WhatsApp shows here at once and the other way round.

No new installs and no new accounts: FastAPI, Jinja2, `itsdangerous` (signed cookies) and `python-multipart` (forms) are already installed. One new setting, `SESSION_SECRET`.

## What you will see

```
┌─────────────────────────────────────┐
│ ‹ November   December 2026   January › │
│                                     │
│  ₹12,340 spent                      │
│  ▲ ₹1,200 (+11%) vs November        │
│  ₹685 a day on average              │
│                                     │
│  [ bars: by category ]              │
│  Rent      ₹5,000   41%             │
│  Food      ₹3,240   26%             │
│  …                                  │
│                                     │
│  [ bars: by day ]                   │
│                                     │
│  Recent                             │
│  18 Dec  Chai    ₹20   Food         │
│  …                       All entries ›│
│                                     │
│  Month · Entries · Categories · Log out │
└─────────────────────────────────────┘
```

One column, made for a phone; the same page widens on a computer.

## Dependency Graph

```
D1 login, session, page layout
 └── D2 month view: numbers and tables
      ├── D3 month view: charts
      ├── D4 entries: list, add, edit, delete
      └── D5 categories: add, rename, delete
           └── D6 look-through on a phone-sized screen
```

D3, D4 and D5 each need D2's layout, not each other.

## Architecture Decisions

- **Server-rendered pages, no frontend build.** Jinja2 templates in `app/dashboard/templates/`, one `base.html` with the menu and a small block of CSS. Every page works as plain HTML forms and links.
- **Charts in plain HTML and CSS** (changed in D3, 18 Dec). Ranked bars by category and columns by day are styled elements, not a chart library: no outside script, nothing to pin or keep safe, and they show even with scripts off. Every number is also in text. (Chart.js 4.6.3 was the alternative.)
- **Login session in a signed cookie.** A `session` cookie signed with `itsdangerous` (installed; what Starlette's session middleware uses underneath, without its need for the secret at import time) stores only `user_id`, with `SESSION_SECRET`, for 30 days; `HttpOnly`, `SameSite=Lax`, and `Secure` whenever `BASE_URL` starts with `https://` (so it also works on `http://localhost` while building).
- **One check for "who is this".** A small `current_user` helper reads the session; every page except `/login`, `/logout` and `/health` uses it, and without a session shows "Ask the bot anything on WhatsApp to get a login link."
- **Everything through `core`.** The dashboard never writes SQL. It needs one new core function, `repo.get_expense(user_id, id)`, for the edit form. Month numbers come from `month_summary` and `spend_total`, which already exist and are tested.
- **Same money and date rules.** Amounts typed into forms go through `rules.to_paise`; money is shown with `rules.format_inr` (as a template filter); "this month" is the IST month.
- **Post, then redirect.** Every form submit redirects back to a normal page, so refreshing never submits twice.
- **`bot` and `dashboard` never import each other**; both use `core` only (from the capability map).

## Task List

### Phase 1: See your month
- [x] D1: Login, session and page layout
- [x] D2: Month view: numbers and tables

### Checkpoint A
- [x] Full suite green; login works once and a month's numbers are right

### Phase 2: Charts and changes
- [x] D3: Month view: charts (plain HTML/CSS)
- [x] D4: Entries: list, add, edit, delete
- [x] D5: Categories: add, rename, delete

### Checkpoint B
- [x] Full suite green; another user's entries and categories give 404 everywhere

### Phase 3: Look-through
- [x] D6: Phone-size look-through

### Checkpoint C (dashboard done)
- [x] Every test in SPEC-dashboard passes
- [x] Look-through done; fixes made
- [ ] Human review before going live

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| `SESSION_SECRET` leaks or is weak | High: anyone could make a login cookie | Long random value, only in `.env` and later Render's settings; app refuses to start without it |
| Someone gets hold of a login link | Med: access to your spending | Links work once and for 15 minutes (core); the session cookie can't be read by page scripts (`HttpOnly`) |
| No CSRF token on forms | Low for one user | `SameSite=Lax` blocks forms posted from other sites in current browsers; `# shortcut:` in code, add tokens before phase 2 |
| Totals with paise crashed `format_inr` (Postgres sums bigint as numeric; found in D4, 18 Dec) | High: month page and the bot's "This month" line would fail once any amount had paise | Fixed in core: sums cast to bigint; core test with ₹150.50 |
| Login links written to the server's access log (found 18 Dec while building D1) | Med: a log reader could use an unclicked link | Fixed in D1: the log shows `/login?t=…`; checked against a real running server |
| Can't check the look without real data | Med: a page that only "passes tests" | D6 ran the app on the Mac against the test database with made-up expenses and settings, in the browser pane at phone and computer size, light and dark (no extra database needed) |

## Open Questions

Both resolved 18 Dec: D6 used the test database with made-up settings, so no `expense_dev` database and no `.env` change were needed. A real `SESSION_SECRET` goes into `.env` (and Render) when the app first runs for real, at go-live.
