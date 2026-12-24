"""One incoming message, from WhatsApp or Telegram → what to do and what to reply."""
import logging
import traceback
from datetime import date, timedelta

from app.bot import gemini, telegram, whatsapp
from app.config import env
from app.core import repo, rules
from app.core.repo import Category, Expense, User

log = logging.getLogger(__name__)

HELP = """Hi! I keep track of what you spend.
• Type it: uber 230, chai 20
• Hinglish works: kal 450 ka grocery liya
• Or send a voice note 🎙️
Today and this month so far: type status
Wrong? Reply to my message, like: 340 tha
Ask anything: food pe kitna gaya? (or type: spending)"""
STATUS_BUTTON = "📊 Ab tak ka kharcha"  # "spending up to now"; tapping it sends this text
STATUS_WORDS = {"status", "ab tak ka kharcha", STATUS_BUTTON.lower()}
STATUS_ENTRIES = 15  # today's entries shown, so a busy day stays readable
HELP_WORDS = {"help", "hi", "hello", "/start"}  # Telegram sends /start when a chat is opened
TRY_AGAIN = "Something went wrong, please try again."
SAVED_UNCONFIRMED = "That was saved, but I couldn't confirm it. Type spending to check before sending it again."
SAVED = "_saved"  # set on the message once it changed data, so a later failure doesn't invite a resend
TYPING = "_typing"  # on a Telegram message: the event that ends "typing…"
HINT = 'Wrong? Reply to this message, like "340 tha" or "Transport mein daalo"'
HINT_FOR_FIRST = 5  # logged messages
TEXT_OR_VOICE = "I understand text and voice notes only. Try: chai 20"
KEYWORDS = {"spending", "kharcha", "total", "dashboard"}  # overview without asking Gemini
PERIODS = {"today": "today", "yesterday": "yesterday", "this_week": "this week", "this_month": "this month", "last_month": "last month"}
NOTHING_CHANGED = "Nothing changed. Reply to the confirmation, like: \"340 tha\" or \"Transport mein daalo\"."


def _channel(message: dict):
    return telegram if message.get("via") == "telegram" else whatsapp


def _reply(message: dict, body: str, dashboard_for: User | None = None) -> str:
    """Reply in the app and chat the message came from. On Telegram, dashboard_for adds a button that logs them in."""
    button = {}
    if _channel(message) is telegram:
        if dashboard_for:
            button = {"dashboard": _login_link(dashboard_for)}
        elif body == HELP:  # the first thing a new chat gets, so the status button is there from the start
            button = {"keyboard": STATUS_BUTTON}
    if TYPING in message:
        message[TYPING].set()  # before sending, so "typing…" can't come back after the answer
    return _channel(message).send_text(message.get("chat", message["from"]), body, reply_to=message["id"], **button)


def _login_link(user: User) -> str:
    return f"{env('BASE_URL').rstrip('/')}/login?t={repo.create_login_token(user.id)}"


def report_failure(message: dict, e: Exception) -> None:
    """Log a failed message without its text, and tell the sender what to do."""
    # Type and code location only: exception messages can contain what the user wrote.
    where = "".join(traceback.format_tb(e.__traceback__)[-3:])
    log.error("message %s failed with %s\n%s", message.get("id"), type(e).__name__, where)
    try:
        _reply(message, SAVED_UNCONFIRMED if message.get(SAVED) else TRY_AGAIN)
    except Exception as send_error:
        log.error("message %s: could not send the failure reply (%s)", message.get("id"), type(send_error).__name__)


def handle_message(user: User, message: dict) -> None:
    """Raises on failure; the webhook catches it and calls report_failure."""
    kind = message.get("type")
    if kind == "text":
        text, audio = message["text"]["body"], None
    elif kind == "audio":
        text, audio = None, _channel(message).download_media(message["audio"]["id"])
    elif kind == "reaction":
        return  # an emoji on one of our messages needs no answer
    else:
        _reply(message, TEXT_OR_VOICE)
        return
    categories = repo.list_categories(user.id)
    today = rules.today_ist()
    word = (text or "").strip().lower()
    if word in HELP_WORDS:
        _reply(message, HELP)
        return
    if word in STATUS_WORDS:
        _status(user, message, today)
        return
    if word in KEYWORDS:
        _answer(user, message, None, categories, today)
        return
    candidates = _candidates(user, message)
    understood = gemini.understand(text, [c.name for c in categories], today, audio=audio, candidates=candidates)
    if understood.intent == "log":
        transcript = None
        if audio:
            transcript = (understood.transcript or "").strip() or None
        _log(user, message, understood, categories, today, source="voice" if audio else "text", raw=text, transcript=transcript)
    elif understood.intent == "correct":
        _correct(user, message, understood.correction, candidates, categories, today)
    elif understood.intent == "query":
        _answer(user, message, understood.query, categories, today)
    else:
        _reply(message, HELP)


def _candidates(user: User, message: dict) -> list[Expense]:
    """What a correction may change: the batch the user replied to, else their latest batch."""
    replied_to = (message.get("context") or {}).get("id")
    if replied_to:
        batch = repo.batch_by_reply(user.id, replied_to)
        if batch:
            return batch
        # shortcut: a reply to a "Fixed" message (or any non-confirmation) falls back to the latest batch;
        # give fix replies their own id if this confuses in the trial.
    return repo.latest_batch(user.id)


def _past_date(value: str | None, today: date) -> date | None:
    """Gemini's date if it is a real date within the last 365 days, else None."""
    try:
        day = date.fromisoformat(value or "")
    except ValueError:
        return None
    return day if 0 <= (today - day).days <= 365 else None


def _line(e: Expense, today: date) -> str:
    when = "" if e.spent_on == today else f" ({e.spent_on.day} {e.spent_on:%b})"
    return f"{rules.format_inr(e.amount_paise)} {e.label} → {e.category}{when}"


def _month_total(user: User, today: date) -> str:
    first, last = rules.month_range(f"{today:%Y-%m}")
    return f"This month: {rules.format_inr(repo.spend_total(user.id, first, last))}"


def _find_category(categories: list[Category], name: str | None) -> Category | None:
    wanted = (name or "").strip().lower()
    return next((c for c in categories if c.name.lower() == wanted), None)


def _log(user, message, understood, categories, today, *, source: str, raw: str | None, transcript: str | None = None):
    other = next(c for c in categories if c.is_other)
    items, skipped = [], []
    for e in understood.expenses:
        try:
            paise = rules.to_paise(e.amount)
        except ValueError:
            skipped.append(e.label.strip() or e.amount)
            continue
        category = _find_category(categories, e.category) or other
        items.append(
            repo.NewExpense(
                category.id, paise, e.label.strip()[: repo.MAX_LABEL] or category.name,
                _past_date(e.date, today) or today, source, raw_message=raw, transcript=transcript,
                wa_message_id=message["id"],
            )
        )
    if not items:
        _reply(message, "I couldn't find an amount. Try: uber 230, chai 20")
        return
    saved = repo.add_expenses(user.id, items)
    message[SAVED] = True
    lines = [f'🎙️ Heard: "{transcript}"'] if transcript else []
    lines += [f"✅ {_line(e, today)}" for e in saved]
    lines += [f"⚠️ Skipped {name}: amount not clear" for name in skipped]
    lines.append(_month_total(user, today))
    if repo.whatsapp_batch_count(user.id) <= HINT_FOR_FIRST:
        lines.append(HINT)
    reply_id = _reply(message, "\n".join(lines), dashboard_for=user)
    repo.set_reply_id(user.id, message["id"], reply_id)


def _correct(user, message, fix: gemini.Correction | None, candidates: list[Expense], categories, today) -> None:
    if fix is None or not candidates:
        _reply(message, NOTHING_CHANGED)
        return
    if len(candidates) == 1:
        target = candidates[0]
    elif fix.index is not None and 0 <= fix.index < len(candidates):
        target = candidates[fix.index]
    else:
        labels = [e.label for e in candidates]
        _reply(message, f"Which one: {', '.join(labels[:-1])} or {labels[-1]}? Reply to the confirmation, like: \"{labels[0]} 30\".")
        return

    if fix.delete:
        repo.delete_expense(user.id, target.id)
        message[SAVED] = True
        _reply(message, f"🗑️ Removed: {rules.format_inr(target.amount_paise)} {target.label}\n{_month_total(user, today)}", dashboard_for=user)
        return

    changes = {}
    if fix.amount:
        try:
            changes["amount_paise"] = rules.to_paise(fix.amount)
        except ValueError:
            _reply(message, f"I couldn't read the amount \"{fix.amount}\". {NOTHING_CHANGED}")
            return
    if fix.category:
        category = _find_category(categories, fix.category)
        if category is None:
            _reply(message, f"You don't have a category called {fix.category}. {NOTHING_CHANGED}")
            return
        changes["category_id"] = category.id
    if fix.label and fix.label.strip():
        changes["label"] = fix.label.strip()[: repo.MAX_LABEL]
    if day := _past_date(fix.date, today):
        changes["spent_on"] = day
    if not changes:
        _reply(message, NOTHING_CHANGED)
        return
    fixed = repo.update_expense(user.id, target.id, **changes)
    message[SAVED] = True
    _reply(message, f"✏️ Fixed: {_line(fixed, today)}\n{_month_total(user, today)}", dashboard_for=user)


def _period(name: str, today: date) -> tuple[date, date]:
    if name == "today":
        return today, today
    if name == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if name == "this_week":
        return rules.week_start(today), today
    if name == "last_month":
        return rules.month_range(f"{today.replace(day=1) - timedelta(days=1):%Y-%m}")
    return rules.month_range(f"{today:%Y-%m}")


def _status(user, message, today) -> None:
    """Today's entries, newest first, with today's and this month's totals. No Gemini call."""
    month = repo.list_expenses(user.id, f"{today:%Y-%m}")
    entries = [e for e in month if e.spent_on == today]
    lines = [f"📊 Today, {today.day} {today:%b}"]
    if entries:
        lines += [f"• {_line(e, today)}" for e in entries[:STATUS_ENTRIES]]
        if len(entries) > STATUS_ENTRIES:
            lines.append(f"…and {len(entries) - STATUS_ENTRIES} more")
        lines.append(f"Today: {rules.format_inr(sum(e.amount_paise for e in entries))}")
    else:
        lines.append("Nothing logged today yet.")
    lines.append(f"{today:%B} so far: {rules.format_inr(sum(e.amount_paise for e in month))}")
    _reply(message, "\n".join(lines), dashboard_for=user)


def _answer(user, message, query: gemini.Query | None, categories, today) -> None:
    """One text reply: the answer, the month total, top 3 categories, a fresh dashboard link."""
    period = query.period if query and query.period in PERIODS else "this_month"
    category = _find_category(categories, query.category) if query else None
    start, end = _period(period, today)
    month_first = start.replace(day=1) if period == "last_month" else today.replace(day=1)
    lines = []
    if query and (category or period != "this_month"):  # else it would only repeat the month line
        total = rules.format_inr(repo.spend_total(user.id, start, end, category.id if category else None))
        words = PERIODS[period]
        lines.append(f"{category.name} {words}: {total}" if category else f"{words.capitalize()}: {total}")
    summary = repo.month_summary(user.id, f"{month_first:%Y-%m}")
    current = month_first == today.replace(day=1)
    if summary.total:
        lines.append(f"{month_first:%B} {'so far' if current else 'total'}: {rules.format_inr(summary.total)}")
        lines.append("Top: " + " · ".join(f"{t.name} {rules.format_inr(t.paise)}" for t in summary.categories[:3]))
    else:
        lines.append(f"Nothing logged in {month_first:%B}" + (" yet." if current else "."))
    if _channel(message) is whatsapp:  # Telegram gets a button instead
        lines.append(f"Dashboard (works once, 15 min): {_login_link(user)}")
    _reply(message, "\n".join(lines), dashboard_for=user)
