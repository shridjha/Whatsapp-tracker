# Daily Kharcha: an expense tracker you talk to

*Kharcha* is Hindi for "spending". Send this bot a text or a voice note in English, Hindi or Hinglish. It works out what you spent, sorts it into your categories, saves it and tells you exactly what it logged. A private dashboard shows where the month went.

It runs on Telegram today, on free hosting. WhatsApp support is built in too, and switches on by adding its keys.

<img src="docs/dashboard.png" alt="Dashboard for one month: a ring with the total spent, what was spent today, the change from last month, and spending by category" width="360">

*The expenses in this picture are made up.*

## What it does

| You send | The bot answers |
|---|---|
| `uber 230, chai 20` | ✅ ₹230 Uber → Transport<br>✅ ₹20 Chai → Food<br>This month: ₹250 |
| 🎙️ "kal auto mein dedh sau lage" | 🎙️ Heard: "kal auto mein dedh sau lage"<br>✅ ₹150 Auto → Transport (22 Dec)<br>This month: ₹400 |
| `180 tha`, as a reply to that message | ✏️ Fixed: ₹180 Auto → Transport (22 Dec)<br>This month: ₹430 |
| `food pe kitna gaya?` | Food this month: ₹20, the month's top categories, and a button that opens the dashboard |
| a tap on `📊 Ab tak ka kharcha` ("spending so far") | Everything logged today, today's total and the month's total |

**In Telegram:** voice notes in Hindi and Hinglish, three expenses from one voice note, and a date spoken as "22 tarikh".

<p>
  <img src="docs/chat-voice.jpg" alt="Telegram chat: a Hindi voice note logged as ₹150 Rapido under Transport, then a Hinglish voice note logged as three expenses: Rapido, lunch and a Coke" width="340" align="top">
  <img src="docs/chat-dates.jpg" alt="Telegram chat: a lunch logged by voice, the bot's help message, and a ₹1,000 SIP logged for 22 December" width="340" align="top">
</p>

- Several expenses in one message, and dates like "kal" (yesterday).
- Mistakes are fixed by replying in the chat, or on the dashboard.
- The dashboard opens with a one-time link from the bot, so there is no password.

## The dashboard

| Spending by day | Every entry | Fix a mistake |
|---|---|---|
| <img src="docs/screen-by-day.jpg" alt="By day: a bar chart of December with the highest day marked, and each day's total below" width="240"> | <img src="docs/screen-entries.jpg" alt="Entries: a list grouped by day, each with its category, amount and whether it came from chat or voice" width="240"> | <img src="docs/screen-edit.jpg" alt="Edit entry: the amount, category, name and date of one expense, with Save and Delete" width="240"> |

| Your own categories | An icon for each | Dark mode |
|---|---|---|
| <img src="docs/screen-categories.jpg" alt="Categories: each category with this month's total, and a box to add a new one" width="240"> | <img src="docs/screen-icons.jpg" alt="Icon for Food: a grid of icons to choose from" width="240"> | <img src="docs/screen-dark.jpg" alt="The month page in dark mode" width="240"> |

*Real screens of the app, filled with made-up expenses.*

## How it works

```mermaid
flowchart LR
    You([You]) -- text or voice --> Chat[Telegram or WhatsApp]
    Chat -- webhook --> App[FastAPI app]
    App -- message or audio --> Gemini
    Gemini -- structured JSON --> App
    App -- checked, then saved --> DB[(Postgres)]
    App -- reply --> Chat
    DB --> Dash[Dashboard]
    Dash --> You
```

One Gemini call per message does both jobs: it understands the audio and returns the expenses as JSON. That JSON is treated as untrusted. Amounts, dates and categories are checked in code before anything is saved.

**Built with** Python 3.12, FastAPI, Postgres (plain SQL through psycopg), Google Gemini, and Jinja2 pages with no JavaScript framework.

## Choices worth a look

- **Money is stored as whole paise**, never as decimals that can drift. Dates follow India time.
- **Repeats are safe.** Chat apps can deliver a message twice; each one is handled once.
- **Honest failures.** If something breaks after an expense was saved, the bot says so instead of asking you to send it again, which would log it twice.
- **A backup model.** If the main Gemini model is busy or slow, a second one is tried once.
- **Private by default.** Webhooks are verified, only the owner gets answers, login links work once and expire in 15 minutes, and logs never contain messages, keys or links.
- **Two chat apps, one account.** The same code handles both, so expenses carry over from one to the other.

More detail is in [`spec/`](spec/capability-map.md).

## Run the tests

You need Python 3.12 and Postgres. Every run **empties** the test database, so use one made only for this.

```bash
createdb expense_test
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
TEST_DATABASE_URL=postgresql://localhost/expense_test .venv/bin/pytest -q
```

There are 250+ tests. They use a real Postgres and stand-ins for Gemini, Telegram and WhatsApp, so they need no keys.

## Run your own

1. **Telegram:** create a bot with [@BotFather](https://t.me/BotFather) and keep its token. Send your bot a message, then open `https://api.telegram.org/bot<token>/getUpdates` and note the number at `message.from.id`. That is your Telegram ID.
2. **Database:** create a Postgres database (Supabase's free plan works) and run [`app/core/schema.sql`](app/core/schema.sql) in it.
3. **Gemini:** get a key from [Google AI Studio](https://aistudio.google.com).
4. **Hosting:** on [Render](https://render.com), choose **New → Blueprint** and pick your copy of this repository. [`render.yaml`](render.yaml) sets up a free service and asks for your keys.
5. **Connect them:** copy `.env.example` to `.env`, fill in `TELEGRAM_TOKEN`, and set `BASE_URL` to your Render address. Then run this once:

   ```bash
   set -a && . ./.env && set +a && .venv/bin/python -m app.bot.telegram
   ```

Every setting is explained in [`.env.example`](.env.example) and the [configuration table](spec/capability-map.md#configuration-environment-variables). Never commit `.env`.

## Limits

- Made for one person. The database is ready for more users, but there is no sign-up.
- Indian rupees only.
- Free hosting sleeps when idle, so the first message after a quiet spell can take about a minute.
- On Gemini's free plan, Google may use what you send to improve its products.
