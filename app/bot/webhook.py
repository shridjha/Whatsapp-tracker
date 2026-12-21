"""Meta WhatsApp Cloud API webhook: handshake, signature check, hand-off to handle.py."""
import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.bot import handle
from app.config import env
from app.core import repo

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/webhook")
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


@router.post("/webhook")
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


def process(message: dict) -> None:
    phone = message["from"]
    if not repo.is_allowed(phone):
        return
    try:  # Meta already has its 200, so any failure from here on must reach the user as a reply
        user = repo.get_or_create_user(phone)
        # shortcut: marked before handling, so a process killed mid-handling means no reply; move to a job table if it bites.
        if not repo.mark_processed(message["id"], user.id):
            return
        handle.handle_message(user, message)
    except Exception as e:
        handle.report_failure(message, e)
