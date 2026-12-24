# Capability Map: WhatsApp Expense Tracker — V1

Status: approved (18 Dec 2026), revised the same day after the intent interview
Source: PRD "WhatsApp Expense Tracker Bot", 17 Dec 2026. V1 = PRD phase 1 (owner only, multi-user data model), with three changes the owner confirmed:
- Mistakes are fixed by replying in the chat (was a non-goal). The dashboard can still edit everything.
- Any question gets one text reply: a short answer, the month's total and top categories, and the dashboard link. No separate `spending` / `dashboard` commands to remember. (Chart image dropped from V1 the same day; see Deferred.)
- Budgets and budget alerts move out of V1, to after the 30-day trial.
- 23 Dec: V1 goes live on Telegram, because Meta restricted the WhatsApp account until a business is verified. The WhatsApp code stays and can be switched on by adding its keys.

| Module id | Responsibility | Depends on |
|---|---|---|
| `core` | Postgres schema and shared rules: users, categories, expenses, login tokens, allow-list, money and date helpers | — |
| `bot` | WhatsApp and Telegram webhooks: capture by text and voice, categorize, confirm, corrections by chat reply, answers to questions (short answer + top categories + dashboard link), `help` | `core` |
| `dashboard` | One-time-link login, month view, entries and category management | `core` |

Build order: `core` → `bot` → `dashboard`.
`bot` and `dashboard` never import each other. The login token lives in `core`: `bot` creates it, `dashboard` redeems it.

Module specs: [SPEC-core.md](SPEC-core.md), [SPEC-bot.md](SPEC-bot.md), [SPEC-dashboard.md](SPEC-dashboard.md).

---

The sections below apply to every module. Module specs only add to them.

## Tech Stack

- Python 3.12, one FastAPI app (webhook + dashboard + `/health`), served by uvicorn on Render free tier.
- Postgres (Supabase free tier), plain SQL with `psycopg` 3. No ORM.
- Gemini via `google-genai`, one call per message for both transcription and understanding. Model name is config.
- WhatsApp Cloud API (official Meta API) and Telegram Bot API, both over `httpx`.
- Dashboard: Jinja2 templates rendered on the server; charts are plain HTML and CSS. No frontend build; one tiny inline script, for tap feedback.

Dependencies (the complete list; adding one needs approval):
`fastapi`, `uvicorn`, `psycopg[binary]`, `jinja2`, `python-multipart`, `itsdangerous`, `httpx`, `google-genai`, `pydantic`, `pytest`, pinned to exact versions in `requirements.txt` (upgrade on purpose, then run the tests).

## Configuration (environment variables)

| Name | Used by | Meaning |
|---|---|---|
| `DATABASE_URL` | all | Postgres connection string |
| `ALLOWED_NUMBERS` | bot | Comma-separated phone numbers, digits only with country code (`919812345678`) |
| `TELEGRAM_TOKEN`, `TELEGRAM_ID` | bot | Bot token from @BotFather; the owner's numeric Telegram id. Both or neither |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID` | bot | Cloud API access. All four WhatsApp keys or none; at least one app must be set up |
| `WHATSAPP_APP_SECRET` | bot | Webhook signature check |
| `WHATSAPP_VERIFY_TOKEN` | bot | Webhook setup handshake |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | bot | Gemini access and model id |
| `GEMINI_FALLBACK_MODEL` (optional) | bot | Tried once when the main model is busy, rate-limited, gone or slow; default `gemini-3.5-flash-lite` |
| `BASE_URL` | bot | Public URL used in the login link. On Render it defaults to the service's own address (`RENDER_EXTERNAL_URL`) |
| `SESSION_SECRET` | dashboard | Signs the session cookie |
| `TEST_DATABASE_URL` | tests | Test-only database (local Postgres); wiped by every test run |

`.env` is git-ignored. Missing variables fail at startup with a clear message.

## Commands

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
set -a && . ./.env && set +a && .venv/bin/pytest -q
set -a && . ./.env && set +a && .venv/bin/uvicorn app.main:app --reload
```

`.env` (git-ignored, copied from `.env.example`) holds the variables above plus `TEST_DATABASE_URL` (local Postgres, see Testing Strategy).
Schema: paste `app/core/schema.sql` into the Supabase SQL editor (it is idempotent: `create ... if not exists`). Tests apply it themselves.

## Project Structure

```
app/
  main.py            FastAPI app, mounts bot and dashboard routes, /health
  config.py          reads env vars once
  core/schema.sql    all tables
  core/db.py         connection pool, transaction helper
  core/repo.py       every query; each takes user_id first
  core/rules.py      paise conversion, IST today/month, default categories
  bot/webhook.py     routes: /webhook (WhatsApp), /telegram
  bot/whatsapp.py    send text, download media
  bot/telegram.py    the same two, plus one-time setup
  bot/gemini.py      prompt + call + validate JSON
  bot/handle.py      message → action → reply
  dashboard/routes.py
  dashboard/templates/*.html
render.yaml          how Render runs the app (no secrets)
tests/
  conftest.py        test DB, fakes for Gemini and WhatsApp
  test_core.py  test_bot.py  test_telegram.py  test_dashboard.py
spec/                this map and module specs
```

## Code Style

Plain functions, SQL in `repo.py`, no classes unless state needs one. Type hints on public functions. Names in `snake_case`.

```python
def add_expenses(user_id: int, items: list[NewExpense]) -> list[Expense]:
    with transaction() as cur:
        return [
            _insert_expense(cur, user_id, item)
            for item in items
        ]
```

Comments say why, not what. A known limit is marked `# shortcut: <limit>, <when to upgrade>`.

## Testing Strategy

- pytest against a real Postgres: **Postgres 16 on the Mac** (`brew install postgresql@16`, `brew services start postgresql@16`, `createdb expense_test`; `TEST_DATABASE_URL=postgresql://localhost/expense_test`). Full suite runs in about a second. Each test runs on empty tables, so tests refuse to run if `TEST_DATABASE_URL` equals `DATABASE_URL`.
- Before going live, run the suite once against a Supabase test project too, since production is Supabase (pooler, RLS). Its string is kept commented in `.env`.
- Gemini and WhatsApp are replaced by fakes in `conftest.py`: the Gemini fake returns canned JSON, the WhatsApp fake records what was sent. No network in tests.
- Test what can lose or leak data or money: user scoping, paise math, IST dates, dedupe, which entry a correction changes, token single-use.
- Accuracy targets (95% amounts, 85% categories) are measured on a hand-collected set of 30+ real messages before launch, with a script run by hand, not in CI.

## Boundaries

- **Always:** filter every query by `user_id`; store money as integer paise; compute dates in `Asia/Kolkata`; soft-delete; keep the raw message and transcript with each expense; verify webhook signatures; run `pytest` before each commit; read secrets only from env.
- **Ask first:** new dependencies; schema changes after the spec is approved; deploying; anything that costs money or creates an account (Meta, Supabase, Gemini, Render).
- **Never:** commit secrets or `.env`; log tokens, login links or API keys; hard-delete expenses; let the bot create categories; use unofficial WhatsApp libraries; remove a failing test without approval.

## Out of Scope (Deferred)

- Other currencies; bank/UPI/SMS import; splitting; income and net worth — PRD non-goals.
- "Best guess, you correct it" flow — PRD phase 1.5.
- Public sign-up, onboarding, data export and deletion, paid Gemini tier — PRD phase 2.
- Chart image in WhatsApp answers (matplotlib PNG, two-step media upload) — after V1 works end to end; the dashboard has the charts, and a text Top line covers the glance. Brings matplotlib back as a dependency.
- Budgets and 80%/100% alerts (PRD F5, story 4), including the budget reset day question — after the 30-day trial, with limits based on real spending.
- Native app; lint tooling.

## Open Questions

1. Owner's final category list. Defaults (F11) are used until then; they can be changed on the dashboard, so this does not block building.
2. A first message after the free server sleeps takes about a minute, which breaks the 5 s / 10 s targets. V1 plan: an outside pinger hits `/health` every 10 minutes. Which pinger (e.g. a free cron service) is decided at deploy time.
