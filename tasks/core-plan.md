# Implementation Plan: core — V1

Source spec: [spec/SPEC-core.md](../spec/SPEC-core.md) (shared rules in [spec/capability-map.md](../spec/capability-map.md))
Tasks: [tasks/core-todo.md](core-todo.md)

## Overview

Build the data layer every other module uses: the Postgres schema, the rules for money and dates, and `repo.py` functions for users, categories, expenses, correction batches, totals, dedupe and login tokens. Budgets are out of V1. No HTTP, WhatsApp or Gemini code in this plan; `bot` and `dashboard` get their own plans after this one ships.

## Dependency Graph

```
schema.sql + db.py + test harness (T1)
   ├── rules.py: paise, IST dates (T2)   ← no DB, used by T4
   ├── users + categories (T3)
   │      └── expenses + correction batches (T4)
   │             └── totals (T5)
   └── dedupe, login tokens (T6)   ← needs users only
```

## Architecture Decisions

- **No connection pool in V1.** `db.py` opens one connection per `transaction()` call. A pool needs the extra `psycopg_pool` package, which the spec's dependency list does not have. `# shortcut: one connection per call, fine for one user; add psycopg_pool before phase 2.`
- **Prepared statements off** (`prepare_threshold=None`), so the same code works through Supabase's transaction pooler (port 6543), which Render will likely need.
- **Constraints in the database, not only in Python.** Partial unique indexes enforce "one live category name per user (case-insensitive)" and "one Other per user"; `check (amount_paise > 0)` on expenses. Python checks give friendly errors; the database stops anything that slips past.
- **Ownership checks in SQL.** Every update and delete has `where id = %s and user_id = %s`; zero rows affected means "not found". Moving an expense to a category also checks that category belongs to the same user.
- **Plain dataclasses** (`User`, `Category`, `Expense`, `NewExpense`, `MonthSummary`) in `repo.py` for return values; rows come back with `psycopg.rows.class_row`.
- **Test isolation:** `conftest.py` applies `schema.sql` once per session to `TEST_DATABASE_URL` and truncates all tables before each test. Tests skip with a clear message if `TEST_DATABASE_URL` is not set, and stop if it equals `DATABASE_URL`, because truncating the real data would lose it.

## Task List

### Phase 1: Foundation
- [x] T1: Schema, DB helper and test harness
- [x] T2: Money and date rules

### Checkpoint A
- [x] `pytest -q` green; `schema.sql` applied twice without error

### Phase 2: Data functions
- [x] T3: Users, allow-list and categories
- [x] T4: Expenses and correction batches
- [x] T5: Totals
- [x] T6: Dedupe and login tokens

### Checkpoint B (core done)
- [x] All SPEC-core tests pass on the test Supabase project
- [x] Review: every query on `expenses`/`categories` filters by `user_id`
- [x] Human review before planning `bot` (approved 18 Dec)

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| **Decided 18 Dec:** no Docker or local Postgres on this Mac | — | Tests use a separate free Supabase project (owner creates it) |
| Tests run against the production database by mistake | High: real data wiped | Separate project; tests stop if `TEST_DATABASE_URL` equals `DATABASE_URL` |
| Tests over the network are slower (~50–150 ms per query) | Low | Fine for a few dozen tests; truncate all tables in one statement |
| This Mac has only Python 3.9 | High: T1 cannot start | Install `python@3.12` with Homebrew; needs the owner's OK |
| Supabase direct connection is IPv6-only on free tier; Render may not reach it | Med: found only at deploy | Prepared statements off now, so the pooler URL works without code change |
| Paise rounding mistakes | High: wrong money | `Decimal` only, never `float`; T2 tests the edge cases |
| A query forgets `user_id` | High: data leak in phase 2 | Cross-user test per function in T3–T6, plus the Checkpoint B review |

## Open Questions

- None blocking core.
