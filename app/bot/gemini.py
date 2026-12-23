"""One Gemini call per message: text or voice in, structured Understanding out."""
import logging
import os
from datetime import date
from functools import cache
from typing import Literal

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from app.config import env
from app.core.repo import Expense

log = logging.getLogger(__name__)

# Someone is waiting in the chat: give up after 20 s and let us decide about retrying, not the library
# (its default retries took minutes when the free tier was busy, 18 Dec). The main model gets only 10 s, since
# the backup is next; normal answers take 1-5 s, and 10 s is the shortest wait Gemini accepts.
HTTP_OPTIONS = types.HttpOptions(timeout=20_000, retry_options=types.HttpRetryOptions(attempts=1))
MAIN_MODEL_WAIT = types.HttpOptions(timeout=10_000)
DEFAULT_FALLBACK_MODEL = "gemini-3.5-flash-lite"

# No default values below: every field is required (nullable where it may be empty), so Gemini fills all of them.


class ExpenseItem(BaseModel):
    amount: str  # rupees as written or understood, e.g. "450", "1500" for "1.5k"
    label: str
    category: str
    date: str | None  # YYYY-MM-DD


class Correction(BaseModel):
    index: int | None
    amount: str | None
    label: str | None
    category: str | None
    date: str | None
    delete: bool


class Query(BaseModel):
    category: str | None
    period: str  # today, yesterday, this_week, this_month, last_month


class Understanding(BaseModel):
    intent: Literal["log", "correct", "query", "help", "unknown"]
    transcript: str | None
    expenses: list[ExpenseItem]
    correction: Correction | None
    query: Query | None


INSTRUCTIONS = """You read chat messages and voice notes from an Indian user who tracks spending.
They write and speak English, Hindi or Hinglish. Reply only with JSON in the given schema.

intent:
- "log": the message records one or more expenses.
- "correct": the message fixes one of the CORRECTION CANDIDATES (e.g. "340 tha", "Transport mein daalo", "delete it").
- "query": the user asks about their spending (e.g. "food pe kitna gaya?", "how much this week").
- "help": greetings or asking what the bot can do.
- "unknown": anything else.

expenses (only for "log", else []):
- One item per expense; one message can hold several ("uber 230, chai 20").
- amount: rupees as a plain number string. Understand "1.5k" = "1500", "dedh sau" = "150", "dhai hazaar" = "2500", "sava sau" = "125".
- label: a short name for what was bought, in the user's words, e.g. "Uber", "Chai", "Grocery".
- category: exactly one of the user's CATEGORIES. If none fits clearly, use "Other". Never invent a category.
- date: YYYY-MM-DD. Use TODAY unless the user says otherwise; "kal" in a past expense means yesterday,
  "parso" the day before; a weekday name means its most recent past date. Never a future date.

correction (only for "correct", else null):
- index: the position (0-based) of the candidate being fixed, or null if it is not clear which one.
- amount, label, category, date: the new value, or null to keep it. category must be one of CATEGORIES.
- delete: true only if the user wants the entry removed.

query (only for "query", else null):
- category: one of CATEGORIES if the question is about one, else null.
- period: one of today, yesterday, this_week, this_month, last_month. Default this_month.

transcript: for a voice note, what was said, word for word in the language spoken. For text, null."""


@cache
def _client() -> genai.Client:
    return genai.Client(api_key=env("GEMINI_API_KEY"), http_options=HTTP_OPTIONS)


def _worth_retrying(e: Exception) -> bool:
    """Busy, rate-limited, model gone, or too slow: another model may answer. Bad requests won't improve."""
    # By name: google-genai raises httpx or httpx2 timeouts, two libraries with the same class names.
    if isinstance(e, errors.ServerError) or any(c.__name__ == "TimeoutException" for c in type(e).__mro__):
        return True
    return isinstance(e, errors.ClientError) and e.code in (404, 429)


def parse(raw: str) -> Understanding:
    """Gemini's JSON → Understanding. Raises ValueError for anything malformed."""
    try:
        return Understanding.model_validate_json(raw)
    except ValidationError as e:
        raise ValueError(f"Gemini returned an unusable answer ({e.error_count()} problems)") from None


def _context(text: str | None, categories: list[str], today: date, candidates) -> str:
    lines = [f"TODAY: {today.isoformat()} ({today:%A})", f"CATEGORIES: {', '.join(categories)}"]
    if candidates:
        lines.append("CORRECTION CANDIDATES:")
        lines += [
            f"{i}: ₹{e.amount_paise / 100:g} {e.label} ({e.category}, {e.spent_on.isoformat()})"
            for i, e in enumerate(candidates)
        ]
    else:
        lines.append("CORRECTION CANDIDATES: none")
    lines.append("MESSAGE: (voice note attached)" if text is None else f"MESSAGE: {text}")
    return "\n".join(lines)


def understand(
    text: str | None,
    categories: list[str],
    today: date,
    audio: tuple[bytes, str] | None = None,
    candidates: list[Expense] | tuple = (),
) -> Understanding:
    """text for a text message; audio=(bytes, mime_type) for a voice note."""
    contents: list = [_context(text, categories, today, candidates)]
    if audio:
        contents.append(types.Part.from_bytes(data=audio[0], mime_type=audio[1]))
    config = types.GenerateContentConfig(
        system_instruction=INSTRUCTIONS,
        response_mime_type="application/json",
        response_schema=Understanding,
        temperature=0,
    )
    try:
        quick = config.model_copy(update={"http_options": MAIN_MODEL_WAIT})
        response = _client().models.generate_content(model=env("GEMINI_MODEL"), contents=contents, config=quick)
    except Exception as e:
        if not _worth_retrying(e):
            raise
        fallback = os.environ.get("GEMINI_FALLBACK_MODEL") or DEFAULT_FALLBACK_MODEL
        log.warning("Gemini %s failed (%s); trying %s", env("GEMINI_MODEL"), type(e).__name__, fallback)
        response = _client().models.generate_content(model=fallback, contents=contents, config=config)
    return parse(response.text or "")
