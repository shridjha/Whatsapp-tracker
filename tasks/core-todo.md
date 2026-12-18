# Tasks: core — V1

Plan: [tasks/core-plan.md](core-plan.md) · Spec: [spec/SPEC-core.md](../spec/SPEC-core.md)
Test command used below: `set -a && . ./.env && set +a && .venv/bin/pytest -q` (`.env` holds `TEST_DATABASE_URL` for the test-only Supabase project)

## T1: Schema, DB helper and test harness

**Description:** Create the project skeleton so tests can run against a real Postgres: dependency list, config reading, the full schema, a `transaction()` helper and the pytest fixtures.

**Acceptance criteria:**
- [x] `schema.sql` creates the five tables from SPEC-core, with the partial unique indexes (live category name per user, one Other per user), `amount_paise > 0` check and `(user_id, spent_on)` and `reply_wa_id` indexes, the same-user category foreign key and row level security on every table; it runs twice without error.
- [x] `transaction()` commits on success and rolls back on an exception.
- [x] Tests truncate all tables before each test and skip clearly when `TEST_DATABASE_URL` is missing, and stop when it equals `DATABASE_URL`.

**Verification:**
- [x] Tests pass: one smoke test (insert in a failed transaction is rolled back)
- [x] Tests pass: a test applies `schema.sql` twice with no error

**Dependencies:** None

**Files:** `requirements.txt`, `.env.example`, `app/config.py`, `app/core/schema.sql`, `app/core/db.py`, `tests/conftest.py`

**Scope:** M

## T2: Money and date rules

**Description:** Pure functions for paise conversion and IST calendar math, used by every module.

**Acceptance criteria:**
- [x] `to_paise`: `"230"`→23000, `"1.5"`→150, `"0.005"`→1, `Decimal("99.99")`→9999; `"0"`, `"-5"`, `"1000001"`, `"abc"` raise `ValueError`. No `float` anywhere.
- [x] `today_ist()` uses `Asia/Kolkata`; at 23:30 UTC on 31 Dec it returns 1 Jan.
- [x] `month_start(d)` and `month_range("2026-02")` give 1–28 Feb; leap year Feb 2028 ends on 29.

**Verification:**
- [x] Tests pass: `tests/test_core.py -k rules`

**Dependencies:** T1 (test harness only)

**Files:** `app/core/rules.py`, `tests/test_core.py`

**Scope:** S

## Checkpoint A
- [x] Full test run green
- [x] Schema applied twice without error

## T3: Users, allow-list and categories

**Description:** Find or create a user with default categories, check the allow-list, and manage categories with the ownership and naming rules.

**Acceptance criteria:**
- [x] `get_or_create_user` creates the 9 defaults once (Other has `is_other`); a second call returns the same user without duplicates. `is_allowed` ignores `+`, spaces and dashes in `ALLOWED_NUMBERS`.
- [x] Add/rename refuse a duplicate name (case-insensitive, trimmed) and empty names.
- [x] `delete_category` moves its expenses to Other in one transaction; refuses Other; any function given another user's category id behaves as not found.

**Verification:**
- [x] Tests pass: `tests/test_core.py -k "user or categor"`

**Dependencies:** T1

**Files:** `app/core/repo.py`, `tests/test_core.py`

**Scope:** S

## T4: Expenses and correction batches

**Description:** Save, edit, soft-delete and list expenses, and find the batch a chat correction is allowed to change.

**Acceptance criteria:**
- [x] `add_expenses` saves all items in one transaction (one bad item saves none) with `source`, `raw_message`, `transcript`, `wa_message_id`; `set_reply_id` stores the bot's confirmation id on that batch.
- [x] `update_expense` / `delete_expense` on another user's expense, or moving an expense into another user's or a deleted category, change nothing and report not found.
- [x] `batch_by_reply` returns that batch's live rows (nothing for another user's reply id); `latest_batch` returns only the newest WhatsApp batch and skips deleted rows and dashboard entries.

**Verification:**
- [x] Tests pass: `tests/test_core.py -k "expense or batch"`

**Dependencies:** T2, T3

**Files:** `app/core/repo.py`, `tests/test_core.py`

**Scope:** S

## T5: Totals

**Description:** The sums behind the bot's confirmation, its answers to questions, and the dashboard.

**Acceptance criteria:**
- [x] `spend_total` sums paise over an inclusive date range, optionally for one category; `week_start` is Monday.
- [x] `month_summary` returns total, per-category totals and per-day totals.
- [x] Both exclude soft-deleted rows, rows outside the range and other users' rows.

**Verification:**
- [x] Tests pass: `tests/test_core.py -k "total or summary"`

**Dependencies:** T2, T4

**Files:** `app/core/repo.py`, `app/core/rules.py`, `tests/test_core.py`

**Scope:** S

## T6: Dedupe and login tokens

**Description:** The two "only once" guards, each a single SQL statement so two concurrent calls cannot both succeed.

**Acceptance criteria:**
- [x] `mark_processed` returns `True` the first time and `False` after.
- [x] `create_login_token` stores only the sha256 hash; the raw token is ≥ 32 bytes of `secrets` randomness.
- [x] `redeem_login_token` returns the user once, then `None`; an expired token (`expires_at` in the past) returns `None`.

**Verification:**
- [x] Tests pass: `tests/test_core.py -k "processed or token"`

**Dependencies:** T3

**Files:** `app/core/repo.py`, `tests/test_core.py`

**Scope:** S

## Checkpoint B (core done)
- [x] Full test run green on the test Supabase project
- [x] Review: every query on `expenses` and `categories` filters by `user_id`
- [x] Human review before planning `bot` (approved 18 Dec)
