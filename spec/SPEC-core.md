# Spec: core — V1

Status: proposed (revised 18 Dec: budgets removed, chat-correction support added)
Module of [capability-map.md](capability-map.md). Shared stack, commands, structure, style and boundaries are defined there.

## Objective

One place that holds every user's data and the rules that keep it correct: money in paise, dates in IST, each row owned by one user, nothing hard-deleted. `bot` and `dashboard` only touch the database through `app/core/repo.py`.

Covers PRD: F3 (fixed category list, "Other"), F10 data rules, F11 defaults, F12 allow-list, and the Data integrity, Privacy and Scalability requirements.

## Data Model (`app/core/schema.sql`)

| Table | Columns | Rules |
|---|---|---|
| `users` | `id`, `phone` (unique, digits with country code), `created_at` | |
| `categories` | `id`, `user_id`, `name`, `is_other` (bool), `deleted_at`, `icon` (its picture on the dashboard) | Unique `(user_id, lower(name))` among non-deleted rows. Exactly one `is_other` per user. |
| `expenses` | `id`, `user_id`, `category_id`, `amount_paise` (int, > 0), `label`, `spent_on` (date, IST), `source` (`text`/`voice`/`dashboard`), `raw_message`, `transcript`, `wa_message_id` (the user's message), `reply_wa_id` (the bot's confirmation), `created_at`, `updated_at`, `deleted_at` | Index on `(user_id, spent_on)` and on `reply_wa_id` |
| `processed_messages` | `wa_message_id` (PK), `user_id`, `created_at` | Dedupe of WhatsApp redeliveries |
| `login_tokens` | `token_hash` (PK, sha256 hex), `user_id`, `expires_at`, `used_at` | Raw token is never stored |

Every table has row level security on with no policies, so Supabase's public REST API cannot read or write them; the app connects as the table owner and is not limited. `expenses (category_id, user_id)` is a foreign key to `categories (id, user_id)`, so an expense can never point at another user's category.

A **batch** is the set of expenses logged from one user message (same `wa_message_id`). The bot's confirmation for that batch has the id `reply_wa_id`; a chat correction finds its target through it.

## Interface (`app/core/repo.py`, `app/core/rules.py`)

Every repo function takes `user_id` first, except the ones that find the user.

- `is_allowed(phone) -> bool` — phone is in `ALLOWED_NUMBERS`.
- `get_or_create_user(phone) -> User` — new users get the default categories: Food, Groceries, Transport, Rent, Shopping, Bills, Entertainment, Health, Other (Other has `is_other = true`).
- `mark_processed(wa_message_id, user_id) -> bool` — `insert ... on conflict do nothing`; true only the first time.
- `list_categories(user_id)`; `add_category`, `rename_category`, `set_category_icon`, `delete_category`.
- `add_expenses(user_id, items) -> list[Expense]` — all items in one transaction.
- `set_reply_id(user_id, wa_message_id, reply_wa_id)` — record the bot's confirmation id on a batch.
- `batch_by_reply(user_id, reply_wa_id) -> list[Expense]` — live expenses of the batch the user replied to.
- `latest_batch(user_id) -> list[Expense]` — live expenses of the user's most recent WhatsApp batch.
- `update_expense`, `delete_expense` (soft), `list_expenses(user_id, month, category_id=None)`.
- `spend_total(user_id, start, end, category_id=None) -> int` — paise, both dates inclusive.
- `month_summary(user_id, month)` — total, per-category totals, per-day totals.
- `create_login_token(user_id) -> str` — returns raw token (`secrets.token_urlsafe(32)`), stores its hash, valid 15 minutes.
- `redeem_login_token(raw) -> user_id | None` — one `update ... set used_at = now() where token_hash = ? and used_at is null and expires_at > now() returning user_id`, so two clicks cannot both win.
- `rules.to_paise(rupees: str | Decimal) -> int` — Decimal, round half up; rejects ≤ 0 and > ₹10,00,000.
- `rules.today_ist()`, `rules.month_start(d)`, `rules.month_range(month)`, `rules.week_start(d)` (Monday).

## Behavior Rules

- A category id or expense id that belongs to another user is treated as not found.
- `delete_category`: refused for "Other". Otherwise, in one transaction, moves the category's expenses to the user's "Other" and sets `deleted_at`.
- `rename_category` / `add_category`: refused if the name (case-insensitive) is already used by another live category of that user; names are trimmed and non-empty.
- `update_expense` into a category of another user, or a deleted category: refused.
- Soft-deleted expenses and categories never appear in lists, batches or totals.
- Month means calendar month in IST, starting on the 1st. Week starts Monday.

## Testing (`tests/test_core.py`)

- User A cannot read, edit or delete user B's expense or category (each function), and `batch_by_reply` with B's reply id returns nothing for A.
- New user gets exactly the 9 defaults, one of them `is_other`.
- `to_paise`: `"230"` → 23000, `"1.5"` → 150, `"0.005"` → 1, `"0"` and `"-5"` and `"1000001"` rejected.
- Deleting a category moves its expenses to Other; deleting Other is refused.
- `latest_batch` returns the newest batch only and skips deleted rows; `batch_by_reply` finds a batch after `set_reply_id`.
- `mark_processed` returns true once, then false.
- Token: redeems once; second redeem returns None; expired token returns None.
- `month_summary` and `spend_total` ignore soft-deleted rows, rows outside the range and other users' rows.

## Success Criteria

- `pytest tests/test_core.py` passes on the empty test project.
- `schema.sql` can be applied twice without error.
- No query in `repo.py` touches `expenses` or `categories` without a `user_id` filter (checked in review).
