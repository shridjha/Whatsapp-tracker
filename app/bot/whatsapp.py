"""WhatsApp Cloud API calls (Graph API). Tests replace these functions with fakes."""
import httpx

from app.config import env

GRAPH = "https://graph.facebook.com/v24.0"  # checked against Meta's docs 18 Dec 2026


def _http() -> httpx.Client:
    return httpx.Client(timeout=15)


def send_text(to: str, body: str, reply_to: str | None = None) -> str:
    """Send a text message; returns its WhatsApp message id. reply_to quotes the user's message."""
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body}}
    if reply_to:
        payload["context"] = {"message_id": reply_to}
    with _http() as http:
        r = http.post(
            f"{GRAPH}/{env('WHATSAPP_PHONE_ID')}/messages",
            json=payload,
            headers={"Authorization": f"Bearer {env('WHATSAPP_TOKEN')}"},
        )
        r.raise_for_status()
        return r.json()["messages"][0]["id"]


def download_media(media_id: str) -> tuple[bytes, str]:
    """A voice note's bytes and base MIME type ('audio/ogg'): first ask for its URL, then fetch it."""
    auth = {"Authorization": f"Bearer {env('WHATSAPP_TOKEN')}"}
    with _http() as http:
        info = http.get(f"{GRAPH}/{media_id}", headers=auth)
        info.raise_for_status()
        data = http.get(info.json()["url"], headers=auth)
        data.raise_for_status()
        return data.content, info.json()["mime_type"].split(";")[0].strip()
