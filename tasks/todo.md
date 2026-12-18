# Tasks: bot — V1

Plan: [tasks/plan.md](plan.md) · Spec: [spec/SPEC-bot.md](../spec/SPEC-bot.md)
Test command: `set -a && . ./.env && set +a && .venv/bin/pytest -q`

## T1: App, webhook and routing

**Description:** The FastAPI app with `/health`, the Meta handshake, signature check, and the path from a webhook POST to `handle.handle_message`, guarded by the allow-list and dedupe. Fakes for Gemini and WhatsApp go into `conftest.py` here.

**Acceptance criteria:**
- [x] `GET /webhook` returns `hub.challenge` only with the right verify token (else 403); `GET /health` returns 200.
- [x] `POST /webhook` with a bad or missing `X-Hub-Signature-256` returns 403 and handles nothing; a good one returns 200 and handles each message in a background task. Status updates are ignored.
- [x] A sender not in `ALLOWED_NUMBERS` gets no reply and creates no user; the same message id delivered twice reaches the handler once.

**Verification:**
- [x] Tests pass: `tests/test_bot.py -k webhook`, with payloads copied from Meta's current webhook docs
- [x] Manual: `uvicorn app.main:app` starts and `/health` answers

**Dependencies:** core

**Files:** `app/main.py`, `app/bot/webhook.py`, `app/bot/handle.py` (routing only), `tests/conftest.py`, `tests/test_bot.py`

**Scope:** M

## T2: Text logging with Gemini and the confirmation reply

**Description:** `gemini.understand` (prompt with today's IST date, your categories and the rules; pydantic schema; validation), the log flow in `handle.py`, `whatsapp.send_text`, and the reply format. Covers stories 1 and 3.

**Acceptance criteria:**
- [x] "uber 230, chai 20" (fake Gemini returns two items) saves two rows in one batch and sends one reply listing both with this month's total; the reply's id is stored with `set_reply_id`.
- [x] Validation: unknown category → Other; amount `"0"` dropped and mentioned; future or >365-day-old date → today; no valid amounts → "I couldn't find an amount…"; broken JSON → treated as an error.
- [x] `rules.format_inr`: 12345600 → `₹1,23,456`; 15050 → `₹150.50`; 2000 → `₹20`. One manual call to the real Gemini API with the owner's key returns a schema-valid answer for "uber 230, chai 20".

**Verification:**
- [x] Tests pass: `tests/test_bot.py -k log`, `tests/test_core.py -k inr`
- [x] Manual: the one real Gemini call above (18 Dec, gemini-3.5-flash: two items, right categories, today's date; the next call got 503 "high demand")

**Dependencies:** T1

**Files:** `app/bot/gemini.py`, `app/bot/handle.py`, `app/bot/whatsapp.py`, `app/core/rules.py`, `tests/test_bot.py`

**Scope:** M

## Checkpoint A
- [ ] Full suite green
- [ ] Stories 1 and 3 pass with fakes

## T3: Voice notes

**Description:** Download the voice note from WhatsApp, send it to Gemini in audio mode, and start the reply with what was heard. Anything that is not text or voice gets the polite "text and voice only" reply. Covers story 2.

**Acceptance criteria:**
- [x] A voice note saves rows with `source = voice` and the transcript; the reply starts with `🎙️ Heard: "…"` and shows the date when it is not today.
- [x] Image, sticker, location and other types get "I understand text and voice notes only. Try: chai 20" and save nothing.
- [x] `whatsapp.download_media` fetches the media URL and then the bytes with the bearer token (checked with `httpx.MockTransport`, no network).

**Verification:**
- [x] Tests pass: `tests/test_bot.py -k "voice or other_type"`

**Dependencies:** T2

**Files:** `app/bot/whatsapp.py`, `app/bot/gemini.py`, `app/bot/handle.py`, `tests/test_bot.py`

**Scope:** S

## T4: Corrections by reply

**Description:** Give Gemini the correction candidates (the batch you replied to, else your latest batch) and apply `intent = correct` to exactly one of them.

**Acceptance criteria:**
- [x] Replying to an older confirmation changes that batch, not the latest; not replying changes the latest batch; the reply says `✏️ Fixed: …` or `🗑️ Removed: …` with this month's total.
- [x] Two candidates and no clear index → "Which one: Uber or Chai?" and nothing changes; a category that does not exist → nothing changes and the reply says so.
- [x] Another user's confirmation id in `context.id` cannot reach their expense.

**Verification:**
- [x] Tests pass: `tests/test_bot.py -k correct`

**Dependencies:** T2

**Files:** `app/bot/gemini.py`, `app/bot/handle.py`, `tests/test_bot.py`

**Scope:** S

## T5: Questions: answer, top categories, dashboard link

**Description:** Any question, or the keywords `spending`, `kharcha`, `total`, `dashboard`, gets one text reply: the answer, the month total, the top 3 categories and a fresh login link. No chart image in V1 (owner decision 18 Dec). Covers stories 5 and 6.

**Acceptance criteria:**
- [x] "food pe kitna gaya" (fake returns query Food, this_month) sends one text with the Food total, the month total, the Top line and a link whose token redeems once.
- [x] Keywords skip Gemini and send the overview without an answer line; `today`, `yesterday`, `this_week` (from Monday) and `last_month` give the right totals; a month with no expenses says "Nothing logged…" and still has the link.
- [x] The answer line is left out when it would repeat the month line; an unknown category in the query means all categories.

**Verification:**
- [x] Tests pass: `tests/test_bot.py -k question`

**Dependencies:** T2

**Files:** `app/bot/handle.py`, `tests/test_bot.py`

**Scope:** S

## Checkpoint B
- [x] Full suite green
- [x] Stories 2, 5, 6 and every correction test pass

## T6: Help, first-logs hint and failure replies

**Description:** The help text, the "Wrong? Reply to this message…" hint on a user's first 5 logs, and the "Something went wrong, please try again" reply for any exception.

**Acceptance criteria:**
- [x] `help`, `hi`, `hello` and Gemini `unknown` send the help text without saving anything.
- [x] The hint line appears on the first 5 WhatsApp batches of a user and not on the 6th (`repo.whatsapp_batch_count`).
- [x] Gemini raising, the DB raising, or a send failing → error logged without message text, "try again" sent if possible, and a redelivery of that message is still ignored.

**Verification:**
- [x] Tests pass: `tests/test_bot.py -k "help or hint or failure"`

**Dependencies:** T3, T4, T5

**Files:** `app/bot/handle.py`, `app/core/repo.py`, `tests/test_bot.py`, `tests/test_core.py`

**Scope:** S

## T7: Accuracy script on the owner's real messages

**Description:** A script that runs the owner's real messages and voice notes through the real Gemini call (no WhatsApp, no DB writes) and reports how many amounts, categories, dates and corrections came out right. The set itself stays out of git.

**Acceptance criteria:**
- [ ] `scripts/accuracy.py accuracy/` reads `accuracy/messages.csv` (message or audio file, expected amount, category, days ago) and prints per-row mismatches and the percentages.
- [ ] `accuracy/` is git-ignored; `accuracy.example.csv` in git shows the format.
- [ ] On the owner's 30+ messages: ≥ 95% amounts, ≥ 85% categories; on 10+ corrections, the right entry is changed every time. If not, tune the prompt and re-run.

**Verification:**
- [ ] Manual: run the script with the owner's key and set; record the numbers in this file

**Dependencies:** T6

**Files:** `scripts/accuracy.py`, `accuracy.example.csv`, `.gitignore`, `app/bot/gemini.py` (prompt tuning only)

**Scope:** S

## Checkpoint C (bot done)
- [ ] Every test listed in SPEC-bot passes
- [ ] Accuracy targets met and recorded
- [ ] Human review before planning `dashboard`
