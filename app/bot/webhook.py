"""Where messages arrive, from WhatsApp (/webhook) and Telegram (/telegram): check the sender, hand off to handle.py."""
import hashlib
import hmac
import json
import os

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.bot import handle, telegram
from app.config import env
from app.core import repo

router = APIRouter()

CHANNELS = {
    "whatsapp": ["WHATSAPP_TOKEN", "WHATSAPP_PHONE_ID", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN"],
    "telegram": ["TELEGRAM_TOKEN", "TELEGRAM_ID"],
}


def check_config() -> None:
    """Each chat app needs all of its keys or none, and at least one app must be set up."""
    used = [names for names in CHANNELS.values() if any(os.environ.get(n) for n in names)]
    if not used:
        raise RuntimeError("Set up WhatsApp or Telegram (see .env.example)")
    for names in used:
        for name in names:
            env(name)


def _only_if_set_up(channel: str):
    def check() -> None:
        if not all(os.environ.get(n) for n in CHANNELS[channel]):
            raise HTTPException(404)

    return Depends(check)


@router.get("/webhook", dependencies=[_only_if_set_up("whatsapp")])
def verify(request: Request) -> PlainTextResponse:
    q = request.query_params
    token = q.get("hub.verify_token", "")
    if q.get("hub.mode") == "subscribe" and hmac.compare_digest(token, env("WHATSAPP_VERIFY_TOKEN")):
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403)


def _signed(body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(env("WHATSAPP_APP_SECRET").encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header, expected)


def _messages(payload: dict) -> list[dict]:
    """Incoming messages in a webhook payload; status updates and unknown shapes are skipped."""
    found = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") == "messages":
                found += [m for m in (change.get("value") or {}).get("messages") or [] if m.get("id") and m.get("from")]
    return found


@router.post("/webhook", dependencies=[_only_if_set_up("whatsapp")])
async def receive(request: Request, background: BackgroundTasks) -> dict:
    body = await request.body()
    if not _signed(body, request.headers.get("x-hub-signature-256", "")):
        raise HTTPException(403)
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400) from None
    # Answer Meta at once (it retries slow or failed calls); the work runs after the response.
    for message in _messages(payload):
        background.add_task(process, message)
    return {"ok": True}


def _from_telegram(update: dict) -> dict | None:
    """A Telegram update as the WhatsApp-shaped message handle.py reads; None if the owner didn't send it privately."""
    m = update.get("message") or {}
    chat = m.get("chat") or {}
    if chat.get("type") != "private" or str((m.get("from") or {}).get("id")) != env("TELEGRAM_ID").strip():
        return None
    # shortcut: one Telegram user, who is the first allowed number, so both apps share one account;
    # map ids to numbers when a second person joins.
    message = {
        "via": "telegram",
        "chat": chat["id"],
        "id": telegram.message_id(chat["id"], m["message_id"]),
        "from": repo.owner_phone(),
        "type": "other",
    }
    if "text" in m:
        message |= {"type": "text", "text": {"body": m["text"]}}
    elif "voice" in m:
        message |= {"type": "audio", "audio": {"id": m["voice"]["file_id"]}}
    if replied_to := m.get("reply_to_message"):
        message["context"] = {"id": telegram.message_id(chat["id"], replied_to["message_id"])}
    return message


@router.post("/telegram", dependencies=[_only_if_set_up("telegram")])
async def receive_telegram(request: Request, background: BackgroundTasks) -> dict:
    secret = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not hmac.compare_digest(secret.encode(), telegram.webhook_secret().encode()):
        raise HTTPException(403)
    try:
        update = json.loads(await request.body())
    except ValueError:
        raise HTTPException(400) from None
    if message := _from_telegram(update):
        background.add_task(process, message)  # answered first, like Meta: Telegram also retries slow calls
    return {"ok": True}


def process(message: dict) -> None:
    phone = message["from"]
    if not repo.is_allowed(phone):
        return
    try:  # WhatsApp or Telegram already has its 200, so any failure from here on must reach the user as a reply
        user = repo.get_or_create_user(phone)
        # shortcut: marked before handling, so a process killed mid-handling means no reply; move to a job table if it bites.
        if not repo.mark_processed(message["id"], user.id):
            return
        if message.get("via") == "telegram":
            message[handle.TYPING] = telegram.show_typing(message["chat"])
        handle.handle_message(user, message)
    except Exception as e:
        handle.report_failure(message, e)
