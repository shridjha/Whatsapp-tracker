# Implementation Plan: bot — V1

Source spec: [spec/SPEC-bot.md](../spec/SPEC-bot.md) (shared rules in [spec/capability-map.md](../spec/capability-map.md))
Tasks: [tasks/todo.md](todo.md) · Previous: [core plan](core-plan.md) (done)

## Overview

Build the WhatsApp side on top of `core`: the webhook, Gemini understanding of text and voice, logging with a confirmation reply, corrections by reply, answers to questions (short answer + top categories + dashboard link), help and failure replies. Everything is tested with fakes for Gemini and WhatsApp. Going live on a real number (Meta, Gemini key, Render) is not in this plan; it comes after the dashboard, see Open Questions.

## Dependency Graph

```
T1 app + webhook (signature, allow-list, dedupe, routing)
 └── T2 text logging (gemini.py, reply format)
      ├── T3 voice notes (media download, transcript)
      ├── T4 corrections by reply
      └── T5 questions (spend_total, top categories, login link)
           └── T6 help, hint, failures
                └── T7 accuracy script (real Gemini, owner's messages)
```

T3, T4 and T5 each need T2's Gemini call and reply format, but not each other.

## Architecture Decisions

- **Sync code, background task.** Handlers are plain functions; FastAPI runs the background task in a thread. `httpx`, `psycopg` and `google-genai` are all used synchronously. No asyncio to reason about.
- **Seams for fakes.** `handle.py` only talks to the outside through `whatsapp.send_text`, `whatsapp.download_media` and `gemini.understand`. Tests replace those three functions with fakes in `conftest.py`; everything else (DB included) is real.
- **Gemini response as a pydantic model.** `pydantic` is already installed with FastAPI and `google-genai`, so it adds no dependency. The same model is the `response_schema` sent to Gemini and the validator for what comes back.
- **Audio inline.** Voice notes (OGG/Opus, well under Gemini's 20 MB inline limit) go to Gemini as bytes in the same call as the prompt; no file upload step.
- **`rules.format_inr(paise)`** (Indian grouping, `₹1,23,456`, paise only when non-zero) goes in `core/rules.py`, because the dashboard needs the same format. A small addition to core, with its own test.
- **`repo.whatsapp_batch_count(user_id)`** added to core for the "first 5 logs" hint. One `count(distinct wa_message_id)` query.
- **Versions pinned in one place.** The Graph API version (`whatsapp.py`) and the Gemini model (`GEMINI_MODEL` env) are each set once; checked against Meta's and Google's docs when T1 and T2 are built, not guessed now.
- **Logging.** Standard `logging`, message ids and error types only; never message text, transcripts, tokens or URLs with tokens.

## Task List

### Phase 1: Log by text
- [x] T1: App, webhook and routing
- [x] T2: Text logging with Gemini and the confirmation reply

### Checkpoint A
- [x] Full suite green; stories 1 and 3 pass with fakes

### Phase 2: Voice, corrections, questions
- [x] T3: Voice notes
- [x] T4: Corrections by reply
- [x] T5: Questions: answer, top categories, dashboard link (text only; chart image deferred 18 Dec)

### Checkpoint B
- [x] Full suite green; stories 2, 5, 6 and all correction tests pass

### Phase 3: Finish
- [x] T6: Help, first-logs hint and failure replies
- [ ] T7: Accuracy script on the owner's real messages

### Checkpoint C (bot done)
- [ ] Every test listed in SPEC-bot passes
- [ ] Accuracy script: ≥ 95% amounts, ≥ 85% categories, corrections hit the right entry
- [ ] Human review before planning `dashboard`

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Gemini misreads Hinglish amounts or picks wrong categories | High: wrong data, owner stops trusting it | T7 measures it on real messages before launch; the prompt is tuned there; the reply always shows what was logged and fixes are one reply away |
| Gemini structured output rejects or reshapes the schema | Med: T2 stalls | Build T2 against the real API once with the owner's key before writing more prompt logic; fall back to JSON mode + pydantic validation |
| Gemini free tier overloaded (503 "high demand" seen 18 Dec on 3.5 and 3.8 Flash); gemini-2.5-flash closed to new users | Med: a message gets no answer | T6: on 503, retry once on a fallback model (`GEMINI_FALLBACK_MODEL`, e.g. gemini-3.5-flash-lite), then "please try again" |
| Meta API version or payload shape differs from memory | Med | **Checked 18 Dec:** handshake, signature and payload shapes match Meta's docs; Graph API v24.0. Meta's docs show no plain reply example, so `context.id` on replies is confirmed on a real message at go-live |
| Meta is rolling out usernames (`from_user_id`); `from` (phone) may later be missing for some users | Low for phase 1 | V1 keys users by phone; revisit before phase 2 |
| Message marked processed, then the server restarts before replying | Low: one message gets no reply | Owner resends. `# shortcut:` in code; move to a job table if it happens in the trial |
| Free Render server asleep: first message takes ~1 min; Meta may retry | Low: slow first reply | Dedupe already stops double logging; pinger at deploy time |
| Test suite slow on the Ireland test project (5½ min at T4) | — | **Done 18 Dec:** tests use local Postgres 16, full suite ~1 s. Run once against Supabase before go-live |

## Open Questions

1. **Go live before or after the dashboard?** Before means you can start logging sooner, but the link in every answer would lead nowhere until the dashboard exists. Recommendation: build the dashboard next, then deploy both together.
2. **Accuracy set (T7).** Please start a plain text file of 30+ real expense messages you would send (English, Hindi, Hinglish; a few with two items, dates like "kal") and 10 corrections. Voice notes: 5–10 short recordings. Not needed until T7.
