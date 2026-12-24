"""Telegram Bot API calls: the same two functions as whatsapp.py, plus "typing…" and buttons. Tests replace them with fakes.

`python -m app.bot.telegram` tells Telegram where to deliver messages; run it once per BASE_URL or token change.
"""
import hashlib
import logging
import threading

import httpx

from app.config import env

API = "https://api.telegram.org"
TYPING_EVERY = 4  # seconds; Telegram clears "typing…" after about 5, or when our message arrives

# Telegram puts the bot token in every URL, and httpx logs URLs at INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)


def _http() -> httpx.Client:
    return httpx.Client(timeout=15)


def _call(method: str, payload: dict):
    with _http() as http:
        r = http.post(f"{API}/bot{env('TELEGRAM_TOKEN')}/{method}", json=payload)
        r.raise_for_status()
        return r.json()["result"]


def webhook_secret() -> str:
    """Telegram sends this back with every message. Derived from the token, so there is no extra key to keep."""
    return hashlib.sha256(b"webhook:" + env("TELEGRAM_TOKEN").encode()).hexdigest()


def message_id(chat: int, number: int) -> str:
    """Telegram numbers messages per bot and chat; ours must be unique across bots, chats and WhatsApp."""
    return f"tg.{env('TELEGRAM_TOKEN').split(':')[0]}.{chat}.{number}"


def send_text(to: int, body: str, reply_to: str | None = None, dashboard: str | None = None, keyboard: str | None = None) -> str:
    """Send a text message; returns its id. reply_to quotes the user's message.

    dashboard is a link for a button under this message. keyboard is a button that stays below the message box
    from now on, and sends its own text when tapped. Telegram allows one of the two per message.
    """
    # No preview: Telegram would open the one-time login link to draw it, and use the link up.
    payload = {"chat_id": to, "text": body, "link_preview_options": {"is_disabled": True}}
    if reply_to:
        payload["reply_parameters"] = {"message_id": int(reply_to.split(".")[-1]), "allow_sending_without_reply": True}
    if dashboard:
        payload["reply_markup"] = {"inline_keyboard": [[{"text": "📊 Open dashboard", "url": dashboard}]]}
    elif keyboard:
        payload["reply_markup"] = {"keyboard": [[{"text": keyboard}]], "resize_keyboard": True, "is_persistent": True}
    return message_id(to, _call("sendMessage", payload)["message_id"])


def show_typing(chat: int) -> threading.Event:
    """Show "typing…" in the chat until the returned event is set, or for a minute at most."""
    done = threading.Event()

    def keep_showing() -> None:
        for _ in range(int(60 / TYPING_EVERY)):
            try:
                _call("sendChatAction", {"chat_id": chat, "action": "typing"})
            except Exception:
                pass  # only decoration: the answer goes out either way
            if done.wait(TYPING_EVERY):
                return

    threading.Thread(target=keep_showing, daemon=True).start()
    return done


def download_media(file_id: str) -> tuple[bytes, str]:
    """A voice note's bytes and MIME type. Telegram voice notes are OGG/Opus, like WhatsApp's."""
    path = _call("getFile", {"file_id": file_id})["file_path"]
    with _http() as http:
        data = http.get(f"{API}/file/bot{env('TELEGRAM_TOKEN')}/{path}")
        data.raise_for_status()
        return data.content, "audio/ogg"


def register() -> None:
    url = f"{env('BASE_URL').rstrip('/')}/telegram"
    _call("setWebhook", {"url": url, "secret_token": webhook_secret(), "allowed_updates": ["message"]})
    print(f"Telegram now delivers messages to {url}")


if __name__ == "__main__":
    register()
