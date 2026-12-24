# Spec: bot — V1

Status: proposed (revised 23 Dec: Telegram added next to WhatsApp, because Meta asks for business verification; revised 18 Dec: chat corrections, one reply per question, no budget alerts; chart image moved to after V1)
Module of [capability-map.md](capability-map.md). Depends on [core](SPEC-core.md).

## Objective

Make logging an expense in a chat app take a few seconds: Telegram first, WhatsApp when Meta allows it. You send text or a voice note in English, Hindi or Hinglish. The bot logs every expense in it to one of your own categories and replies with exactly what it logged. You fix mistakes by replying in the chat. Any question gets one text reply with a short answer, the month's top categories and the dashboard link.

Covers PRD: user stories 1, 2, 3, 5, 6 (5 and 6 merged into one reply); F1–F4, F6, F7, F11, F12; Speed, Reliability and Privacy requirements. Adds chat corrections (owner decision, 18 Dec). Drops F5 budgets for V1.

## Webhook (`app/bot/webhook.py`)

- `GET /webhook`: Meta setup handshake. Returns `hub.challenge` when `hub.verify_token` equals `WHATSAPP_VERIFY_TOKEN`, else 403.
- `POST /webhook`:
  1. Check `X-Hub-Signature-256` (HMAC-SHA256 of the raw body with `WHATSAPP_APP_SECRET`, compared with `hmac.compare_digest`). Bad or missing → 403, nothing processed.
  2. Return 200 at once and handle messages in a FastAPI background task, so Meta does not retry because of a slow Gemini call.
  3. Ignore status updates (sent/delivered/read).
  4. Sender not in `ALLOWED_NUMBERS` → ignore, no reply.
  5. `mark_processed(message.id)` false → already handled, stop.

### Telegram (`POST /telegram`, owner decision 23 Dec)

WhatsApp stays the goal; Telegram is a second way in, not a replacement. Either or both can be on: an app with no keys answers 404, half-filled keys stop the app at startup.

1. `X-Telegram-Bot-Api-Secret-Token` must equal `telegram.webhook_secret()` (derived from the bot token), else 403.
2. Only private messages from `TELEGRAM_ID` are handled. Everything else is ignored, no reply.
3. The update is turned into the WhatsApp message shape, so `handle.py` treats both the same; replies go back through the app the message came from. `/start` gets the help reply.
4. Message ids are stored as `tg.<bot>.<chat>.<number>` in the `wa_*` columns, because Telegram's numbers are only unique inside a chat.
5. The account is the first number in `ALLOWED_NUMBERS`, so expenses carry over when WhatsApp is switched on. Nothing to migrate.
6. Link previews are off: a preview would open the one-time dashboard link and use it up.
7. "typing…" shows from the moment a message is accepted until just before the reply is sent (`sendChatAction`, repeated every 4 s, a minute at most). If it fails, the reply still goes out.
8. Replies that save, fix or remove an expense, and answers to questions, carry an "📊 Open dashboard" button with a fresh login link. It replaces the "Dashboard (works once…)" line, which only WhatsApp gets.
9. The help reply also puts a "📊 Ab tak ka kharcha" button below the message box, where it stays. Tapping it sends its text, which gets the status reply. Telegram allows one kind of button per message, so the other replies don't carry it.

Setup: `python -m app.bot.telegram` once the app is online, and again if `BASE_URL` or the token changes.

## Handling a Message (`app/bot/handle.py`)

| Input | Action |
|---|---|
| Text that is exactly `status` or `ab tak ka kharcha`, or a tap on the "📊 Ab tak ka kharcha" button | Status reply, no Gemini call: today's entries (newest first, at most 15), today's total, this month's total |
| Text that is exactly a keyword (case-insensitive, trimmed): `spending`, `kharcha`, `total`, `dashboard` | Overview question, no Gemini call |
| Text that is exactly `help`, `hi` or `hello` | Help reply, no Gemini call |
| Any other text | Gemini, text mode |
| Voice note (`audio`) | Download media, Gemini, audio mode |
| Anything else (image, sticker, location…) | Reply: "I understand text and voice notes only. Try: chai 20" |

### Gemini call (`app/bot/gemini.py`)

One call per message. The prompt includes: today's IST date and weekday, your category names, the **correction candidates** (the batch you replied to, from the message's `context.id` via `batch_by_reply`; if you did not reply to anything, `latest_batch`), and the rules below. Response is JSON (Gemini structured output):

```json
{
  "intent": "log | correct | query | help | unknown",
  "transcript": "kal 450 ka grocery liya",
  "expenses": [{"amount": "450", "label": "Grocery", "category": "Groceries", "date": "2026-12-17"}],
  "correction": {"index": 0, "amount": "340", "label": null, "category": "Transport", "date": null, "delete": false},
  "query": {"category": "Food", "period": "this_month"}
}
```

Prompt rules: amounts in rupees, understand "1.5k", "dedh sau", "dhai hazaar"; "aaj"/"kal"/weekday names → a past date; one message can hold several expenses; `category` must be one of the given names or "Other", never a new one. `correct` only changes the candidates; `index` picks one of them, `null` if it is not clear which. Fields left `null` stay as they are. `period` is one of `today`, `yesterday`, `this_week`, `this_month`, `last_month`. `transcript` only for voice.

Validation of the response (it is untrusted input):
- Invalid JSON or wrong shape → treated as an error (see Failures).
- `amount` through `rules.to_paise`; a rejected amount drops that item (or that correction) and the reply says so.
- `category` not exactly one of your live categories (case-insensitive) → "Other" when logging; when correcting, the reply says the category does not exist and nothing changes.
- `date` missing, unparseable, in the future or older than 365 days → today (IST) when logging; unchanged when correcting.
- Unknown `period` → `this_month`. Unknown query category → no category filter.

### Logging (F2–F4, stories 1–3)

- All expenses of one message are saved in one `add_expenses` call with `source`, `raw_message`, `transcript` and `wa_message_id`. After the reply is sent, `set_reply_id` stores its WhatsApp id on the batch.
- `intent = log` with no valid expenses → reply: "I couldn't find an amount. Try: uber 230, chai 20".
- Reply, one message:

  ```
  🎙️ Heard: "kal 450 ka grocery liya"        ← voice only
  ✅ ₹450 Grocery → Groceries (17 Dec)        ← date only if not today
  ✅ ₹20 Chai → Food
  This month: ₹12,340
  Wrong? Reply to this message, e.g. "340 tha" or "Transport mein daalo"
  ```
  Amounts in Indian grouping (`₹1,23,456`), whole rupees unless paise are non-zero. The last line is shown only for the first 5 logs of each user, as a hint.

### Corrections (owner decision, 18 Dec)

- Target: one expense among the candidates (the replied-to batch, else your latest batch). Nothing outside the candidates can change.
- One candidate → it is the target even if `index` is null. Several candidates and `index` null or out of range → reply "Which one: Uber or Chai?" and change nothing.
- Change: any of amount, label, category, date, or `delete: true` (soft delete). Saved through `update_expense` / `delete_expense`.
- Reply: `✏️ Fixed: ₹340 Uber → Transport` (date if not today) and this month's total; for a delete `🗑️ Removed: ₹230 Uber` and the total.
- `# shortcut:` replying to a "Fixed" message targets your latest batch, not the one that was fixed; give fix replies their own id if this confuses in the trial.

### Questions (F6, F7, stories 5–6)

Any question (`intent = query`, or an overview keyword) gets **one** WhatsApp text reply (owner decision 18 Dec: no chart image in V1, see the capability map's Deferred list):

```
Food this week: ₹1,240                                    ← the answer, from spend_total
December so far: ₹12,340                                  ← the month the question is about
Top: Rent ₹5,000 · Food ₹3,240 · Transport ₹2,100         ← up to 3 categories, biggest first
Dashboard (works once, 15 min): {BASE_URL}/login?t=…
```

- The month is last month for `last_month`, otherwise this month. A past month says "November total:" instead of "so far".
- The answer line is left out for an overview keyword, and when it would only repeat the month line (all categories, `this_month`).
- Answer wording: "Today: ₹320", "Yesterday: …", "This week: …", "Last month: …"; with a category: "Food today: …", "Transport this week: …". `this_week` starts on Monday.
- A month with no expenses: "Nothing logged in December yet." instead of the month and Top lines.
- Every question creates a new login token with `create_login_token`.

### Help

`help` / `hi` / `hello` / Gemini `unknown`: short text with 3 examples (English text, Hinglish, voice note), how to fix a mistake by replying, and "ask anything, like: food pe kitna gaya?".

### Failures (Reliability)

The main model gets 10 s and the backup 20 s, with no library retries. If the main model is busy (5xx), rate-limited (429), gone (404) or too slow, one try on `GEMINI_FALLBACK_MODEL` (default `gemini-3.5-flash-lite`); then the failure below.


Any exception after the webhook has answered WhatsApp or Telegram (DB lookups included, so a database that is down still gets a reply) → log its type and code location, never message text or tokens, and try to reply:
- nothing was saved or changed yet → "Something went wrong, please try again."
- expenses were already saved, changed or deleted → "That was saved, but I couldn't confirm it. Type spending to check before sending it again." (so a resend doesn't duplicate, or delete the wrong entry; audit 21 Dec)

The dedupe row stays, so a redelivery of the same message is not processed twice.

## Testing (`tests/test_bot.py`)

Fake Gemini and fake WhatsApp from `conftest.py`. Telegram has its own file, `tests/test_telegram.py`: who gets in, setup, the whole flow, same account on both apps, token never logged.
- Bad signature → 403, nothing saved. Good signature → 200.
- Sender not allowed → nothing saved, nothing sent.
- Same `message.id` delivered twice → one set of expenses, one reply.
- "uber 230, chai 20" (fake returns two items) → two rows, one reply listing both with this month's total; the reply id is stored on both rows. (Story 1)
- Voice note → row has `transcript` and `source = voice`; reply starts with the transcript; date yesterday shown. (Story 2)
- Gemini returns category "Snacks" (not one of yours) → saved to Other. (Story 3)
- Correction by reply to an older confirmation changes that batch's expense, not the latest one.
- Correction without reply changes the latest batch; with two candidates and no index → "Which one" and nothing changes.
- Correction with `delete: true` soft-deletes; correction to a category that does not exist changes nothing.
- Correction cannot reach another user's expense, even with that user's reply id in `context.id`.
- Question "food pe kitna gaya" (fake returns query Food, this_month) → one text reply with the Food total, the month total, the Top line and a link whose token redeems once. (Stories 5, 6)
- `spending` keyword → no Gemini call, no answer line; `last_month` → last month's total and Top; empty month → "Nothing logged…" and the link.
- Image message → "text and voice only" reply. Gemini raising → "try again" reply.
- Gemini returns amount "0", future date, broken JSON → handled as specified above.

## Success Criteria

- All tests above pass.
- Manual check on the real number before the trial: text reply within 5 s and voice within 10 s while the server is awake; a correction by reply works on a voice-logged expense.
- Accuracy script on 30+ real messages (owner-collected): ≥ 95% amounts and ≥ 85% categories correct, plus 10+ real correction messages applied to the right expense.

## Open Questions

- None blocking. The prompt wording will be tuned against the accuracy set; that is tuning, not a spec change.
