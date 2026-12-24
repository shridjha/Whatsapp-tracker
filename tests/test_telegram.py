"""Telegram as the second way in: same handling and same account as WhatsApp. No network."""
import json
import threading
import time
from datetime import date

import httpx
import pytest

from app.bot import gemini as gemini_module
from app.bot import handle, telegram, whatsapp
from app.core import repo, rules
from tests.conftest import BOT_ENV, OWNER, post_webhook, text_msg, wa_payload
from tests.test_bot import understood

ME = 555000111
TOKEN = "777:test-telegram-token"


@pytest.fixture
def tg(bot_env, monkeypatch):
    """The app with only Telegram set up, as at first go-live."""
    from fastapi.testclient import TestClient

    from app.main import app

    for name in BOT_ENV:
        if name.startswith("WHATSAPP_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("TELEGRAM_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_ID", str(ME))
    monkeypatch.setattr(telegram, "show_typing", lambda chat: threading.Event())  # no network
    with TestClient(app) as c:
        yield c


@pytest.fixture
def tg_sent(monkeypatch):
    messages = []

    def fake_send_text(to, body, reply_to=None, dashboard=None, keyboard=None):
        messages.append({"to": to, "body": body, "reply_to": reply_to, "dashboard": dashboard, "keyboard": keyboard, "id": telegram.message_id(to, 900 + len(messages))})
        return messages[-1]["id"]

    monkeypatch.setattr(telegram, "send_text", fake_send_text)
    monkeypatch.setattr(whatsapp, "send_text", lambda *a, **k: pytest.fail("replied on WhatsApp"))
    return messages


def update(number: int = 1, sender: int = ME, chat_type: str = "private", reply_to: int | None = None, **content) -> dict:
    """Update shaped like the Bot API's: update_id, message {message_id, from, chat, date, ...}."""
    message = {
        "message_id": number, "from": {"id": sender, "is_bot": False, "first_name": "Owner"},
        "chat": {"id": sender if chat_type == "private" else -100, "type": chat_type}, "date": 1766480000, **content,
    }
    if reply_to:
        message["reply_to_message"] = {"message_id": reply_to, "chat": message["chat"], "date": 1766480000, "text": "…"}
    return {"update_id": 10000 + number, "message": message}


def deliver(tg, payload: dict, secret: str | None = "right"):
    headers = {} if secret is None else {"X-Telegram-Bot-Api-Secret-Token": telegram.webhook_secret() if secret == "right" else secret}
    return tg.post("/telegram", json=payload, headers=headers)


def fake_api(monkeypatch, respond):
    monkeypatch.setattr(telegram, "_http", lambda: httpx.Client(transport=httpx.MockTransport(respond)))


# --- who gets in ---


@pytest.mark.parametrize("secret", [None, "", "wrong", TOKEN, "é"])
def test_telegram_rejects_wrong_secret(tg, handled, secret):
    headers = {} if secret is None else {"X-Telegram-Bot-Api-Secret-Token": secret.encode()}
    assert tg.post("/telegram", json=update(text="chai 20"), headers=headers).status_code == 403
    assert handled == []


@pytest.mark.parametrize("payload", [
    update(sender=999, text="chai 20"),
    update(chat_type="group", text="chai 20"),
    {"update_id": 1, "my_chat_member": {}},
])
def test_telegram_ignores_strangers_groups_and_other_updates(db, tg, handled, tg_sent, payload):
    assert deliver(tg, payload).status_code == 200
    assert handled == [] and tg_sent == []


def test_telegram_bad_json_is_400(tg, handled):
    r = tg.post("/telegram", content=b"{no", headers={"X-Telegram-Bot-Api-Secret-Token": telegram.webhook_secret()})
    assert r.status_code == 400


def test_telegram_same_message_twice_is_handled_once(db, tg, handled):
    for _ in range(2):
        assert deliver(tg, update(text="chai 20")).status_code == 200
    assert len(handled) == 1


# --- setup ---


def test_whatsapp_not_set_up_answers_404(tg):
    assert post_webhook(tg, wa_payload(text_msg("chai 20"))).status_code == 404
    assert tg.get("/webhook").status_code == 404


def test_telegram_not_set_up_answers_404(client):
    assert client.post("/telegram", json=update(text="chai 20")).status_code == 404


@pytest.mark.parametrize("missing", ["TELEGRAM_TOKEN", "TELEGRAM_ID"])
def test_startup_fails_on_half_set_up_telegram(tg, monkeypatch, missing):
    from app.bot.webhook import check_config

    monkeypatch.delenv(missing)
    with pytest.raises(RuntimeError, match=missing):
        check_config()


def test_startup_fails_without_any_chat_app(tg, monkeypatch):
    from app.bot.webhook import check_config

    monkeypatch.delenv("TELEGRAM_TOKEN")
    monkeypatch.delenv("TELEGRAM_ID")
    with pytest.raises(RuntimeError, match="WhatsApp or Telegram"):
        check_config()


# --- the whole flow ---


def test_telegram_log_then_fix_by_reply(db, tg, gemini, tg_sent):
    gemini.answer = understood(("230", "Uber", "Transport", None))
    deliver(tg, update(1, text="uber 230"))
    gemini.answer = understood(("20", "Chai", "Food", None))
    deliver(tg, update(2, text="chai 20"))
    assert tg_sent[0]["to"] == ME and tg_sent[0]["reply_to"] == telegram.message_id(ME, 1)
    assert "✅ ₹230 Uber → Transport" in tg_sent[0]["body"]

    gemini.answer = gemini_module.Understanding(
        intent="correct", transcript=None, expenses=[], query=None,
        correction=gemini_module.Correction(index=0, amount="340", label=None, category=None, date=None, delete=False),
    )
    deliver(tg, update(3, text="340 tha", reply_to=900))  # replies to the first confirmation, not the latest
    assert "✏️ Fixed: ₹340 Uber" in tg_sent[2]["body"]


def test_telegram_voice_note(db, tg, gemini, tg_sent, monkeypatch):
    asked = []
    monkeypatch.setattr(telegram, "download_media", lambda i: asked.append(i) or (b"OggS", "audio/ogg"))
    gemini.answer = understood(("20", "Chai", "Food", None), transcript="chai bees rupaye")
    deliver(tg, update(voice={"file_id": "voice-1", "duration": 2, "mime_type": "audio/ogg"}))
    assert asked == ["voice-1"] and gemini.calls[0]["audio"] == (b"OggS", "audio/ogg")
    assert tg_sent[0]["body"].startswith('🎙️ Heard: "chai bees rupaye"')


def test_telegram_start_gets_help_and_photo_gets_hint(db, tg, gemini, tg_sent):
    deliver(tg, update(1, text="/start"))
    deliver(tg, update(2, photo=[{"file_id": "p"}]))
    assert tg_sent[0]["body"].startswith("Hi! I keep track") and "text and voice notes only" in tg_sent[1]["body"]
    assert gemini.calls == []


def test_telegram_failure_is_answered_on_telegram(db, tg, gemini, tg_sent):
    gemini.answer = RuntimeError("boom")
    deliver(tg, update(text="chai 20"))
    assert "please try again" in tg_sent[0]["body"]


def test_moving_to_whatsapp_keeps_the_same_account(db, tg, gemini, tg_sent, sent, monkeypatch):
    monkeypatch.setenv("ALLOWED_NUMBERS", f"+{OWNER[0]} {OWNER[1:]}")  # typed with + and a space
    gemini.answer = understood(("20", "Chai", "Food", None))
    deliver(tg, update(text="chai 20"))
    for name in BOT_ENV:  # later: the Meta keys are added, Telegram stays on
        if name.startswith("WHATSAPP_"):
            monkeypatch.setenv(name, BOT_ENV[name])
    gemini.answer = understood(("230", "Uber", "Transport", None))
    post_webhook(tg, wa_payload(text_msg("uber 230")))
    assert sent[0]["to"] == OWNER and "This month: ₹250" in sent[0]["body"]
    assert len(tg_sent) == 1


# --- the dashboard button ---


def test_button_logs_in_from_every_reply_about_expenses(db, tg, gemini, tg_sent):
    def correct(**changes):
        fix = dict(index=0, amount=None, label=None, category=None, date=None, delete=False) | changes
        return gemini_module.Understanding(intent="correct", transcript=None, expenses=[], query=None, correction=gemini_module.Correction(**fix))

    gemini.answer = understood(("230", "Uber", "Transport", None))
    deliver(tg, update(1, text="uber 230"))
    gemini.answer = correct(amount="340")
    deliver(tg, update(2, text="340 tha"))
    deliver(tg, update(3, text="spending"))
    gemini.answer = correct(delete=True)
    deliver(tg, update(4, text="delete this"))
    assert [m["body"][0] for m in tg_sent] == ["✅", "✏", "D", "🗑"]
    links = [m["dashboard"] for m in tg_sent]
    assert len(set(links)) == 4
    for link in links:
        assert link.startswith("https://bot.example.test/login?t=")
        assert repo.redeem_login_token(link.split("t=")[1]) is not None
    assert not any("login" in m["body"] for m in tg_sent)


def test_button_not_on_help_or_failures(db, tg, gemini, tg_sent):
    deliver(tg, update(1, text="hi"))
    gemini.answer = RuntimeError("boom")
    deliver(tg, update(2, text="chai 20"))
    assert [m["dashboard"] for m in tg_sent] == [None, None]


def test_button_is_sent_as_an_inline_keyboard(tg, monkeypatch):
    seen = []
    fake_api(monkeypatch, lambda r: seen.append(json.loads(r.content)) or httpx.Response(200, json={"ok": True, "result": {"message_id": 1}}))
    telegram.send_text(ME, "saved", dashboard="https://x.test/login?t=1")
    telegram.send_text(ME, "help")
    assert seen[0]["reply_markup"] == {"inline_keyboard": [[{"text": "📊 Open dashboard", "url": "https://x.test/login?t=1"}]]}
    assert "reply_markup" not in seen[1]


# --- the status button ---


def spend(user, *items):
    """(rupees, label, category, day) in the order they were logged."""
    ids = {c.name: c.id for c in repo.list_categories(user.id)}
    repo.add_expenses(user.id, [repo.NewExpense(ids[c], r * 100, label, day, "text") for r, label, c, day in items])


@pytest.fixture
def on_24_dec(monkeypatch):
    today = date(2026, 12, 24)
    monkeypatch.setattr(rules, "today_ist", lambda now=None: today)
    return today


@pytest.mark.parametrize("words", [handle.STATUS_BUTTON, "status", " Status ", "ab tak ka kharcha"])
def test_status_shows_today_and_the_month(db, tg, gemini, tg_sent, on_24_dec, words):
    user = repo.get_or_create_user(repo.owner_phone())
    spend(user, (1000, "SIP", "Other", date(2026, 12, 22)), (500, "Shoes", "Shopping", date(2026, 11, 24)),
          (30, "Rapido", "Transport", on_24_dec), (65, "Lunch", "Food", on_24_dec))
    deliver(tg, update(text=words))
    assert tg_sent[0]["body"] == (
        "📊 Today, 24 Dec\n• ₹65 Lunch → Food\n• ₹30 Rapido → Transport\nToday: ₹95\nDecember so far: ₹1,095")
    assert "/login?t=" in tg_sent[0]["dashboard"] and gemini.calls == []


def test_status_with_nothing_today(db, tg, gemini, tg_sent, on_24_dec):
    user = repo.get_or_create_user(repo.owner_phone())
    spend(user, (1000, "SIP", "Other", date(2026, 12, 22)))
    deliver(tg, update(text="status"))
    assert tg_sent[0]["body"] == "📊 Today, 24 Dec\nNothing logged today yet.\nDecember so far: ₹1,000"


@pytest.mark.parametrize("count, more", [(15, None), (19, "…and 4 more")])
def test_status_on_a_busy_day_is_short_but_counts_everything(db, tg, gemini, tg_sent, on_24_dec, count, more):
    user = repo.get_or_create_user(repo.owner_phone())
    spend(user, *[(10, f"Chai {n}", "Food", on_24_dec) for n in range(1, count + 1)])
    deliver(tg, update(text="status"))
    lines = tg_sent[0]["body"].split("\n")
    assert sum(line.startswith("•") for line in lines) == 15 and f"Chai {count} " in lines[1]
    assert [line for line in lines if line.startswith("…")] == ([more] if more else [])
    assert f"Today: ₹{count * 10}" in lines


def test_status_button_comes_with_the_help_message_only(db, tg, gemini, tg_sent):
    deliver(tg, update(1, text="hi"))
    deliver(tg, update(2, text="status"))
    gemini.answer = understood(("20", "Chai", "Food", None))
    deliver(tg, update(3, text="chai 20"))
    assert [m["keyboard"] for m in tg_sent] == [handle.STATUS_BUTTON, None, None]


def test_status_button_is_sent_as_a_lasting_keyboard(tg, monkeypatch):
    seen = []
    fake_api(monkeypatch, lambda r: seen.append(json.loads(r.content)) or httpx.Response(200, json={"ok": True, "result": {"message_id": 1}}))
    telegram.send_text(ME, "help", keyboard="Tap me")
    assert seen[0]["reply_markup"] == {"keyboard": [[{"text": "Tap me"}]], "resize_keyboard": True, "is_persistent": True}


# --- "typing…" ---

real_show_typing = telegram.show_typing


@pytest.fixture
def typing(tg, monkeypatch):
    """Every "typing…" started: (chat, event that ends it)."""
    started = []

    def fake(chat):
        started.append((chat, threading.Event()))
        return started[-1][1]

    monkeypatch.setattr(telegram, "show_typing", fake)
    return started


@pytest.mark.parametrize("fails", [False, True])
def test_typing_shows_while_thinking_and_ends_before_the_answer(db, tg, typing, gemini, monkeypatch, fails):
    seen = []

    def understand(*a, **k):
        seen.append(("thinking", typing[0][1].is_set()))
        if fails:
            raise RuntimeError("boom")
        return understood(("20", "Chai", "Food", None))

    monkeypatch.setattr(gemini_module, "understand", understand)
    monkeypatch.setattr(telegram, "send_text", lambda to, *a, **k: seen.append(("answer", typing[0][1].is_set())) or telegram.message_id(to, 9))
    deliver(tg, update(text="chai 20"))
    assert [chat for chat, _ in typing] == [ME]
    assert seen == [("thinking", False), ("answer", True)]


def test_typing_not_shown_for_a_repeat_or_a_stranger(db, tg, typing, handled):
    deliver(tg, update(1, text="chai 20"))
    deliver(tg, update(1, text="chai 20"))
    deliver(tg, update(2, sender=999, text="chai 20"))
    assert len(typing) == 1


@pytest.mark.parametrize("status", [200, 500])
def test_typing_repeats_until_ended_even_if_telegram_fails(tg, monkeypatch, status):
    calls = []
    fake_api(monkeypatch, lambda r: calls.append(json.loads(r.content)) or httpx.Response(status, json={"ok": True, "result": True}))
    monkeypatch.setattr(telegram, "TYPING_EVERY", 0.01)
    done = real_show_typing(ME)
    deadline = time.time() + 5
    while len(calls) < 3 and time.time() < deadline:
        time.sleep(0.01)
    done.set()
    time.sleep(0.1)
    ended_at = len(calls)
    time.sleep(0.1)
    assert ended_at >= 3 and len(calls) == ended_at
    assert calls[0] == {"chat_id": ME, "action": "typing"}


# --- calls to Telegram ---


def test_telegram_send_text_quotes_and_turns_previews_off(tg, monkeypatch):
    seen = []

    def respond(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    fake_api(monkeypatch, respond)
    assert telegram.send_text(ME, "hello", reply_to=telegram.message_id(ME, 7)) == f"tg.777.{ME}.42"
    path, body = seen[0]
    assert path == f"/bot{TOKEN}/sendMessage"
    assert body["chat_id"] == ME and body["text"] == "hello" and body["reply_parameters"]["message_id"] == 7
    assert body["link_preview_options"] == {"is_disabled": True}  # a preview would use up the login link


def test_telegram_download_media(tg, monkeypatch):
    def respond(request):
        if request.url.path == f"/bot{TOKEN}/getFile":
            assert json.loads(request.content) == {"file_id": "voice-1"}
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/file_0.oga"}})
        assert request.url.path == f"/file/bot{TOKEN}/voice/file_0.oga"
        return httpx.Response(200, content=b"OggS")

    fake_api(monkeypatch, respond)
    assert telegram.download_media("voice-1") == (b"OggS", "audio/ogg")


def test_telegram_token_never_logged(db, tg, gemini, monkeypatch, caplog):
    fake_api(monkeypatch, lambda r: httpx.Response(401, json={"ok": False}))
    gemini.answer = understood(("20", "Chai", "Food", None))
    with caplog.at_level("INFO"):
        deliver(tg, update(text="chai 20"))
    assert "could not send the failure reply" in caplog.text
    assert TOKEN not in caplog.text and "test-telegram-token" not in caplog.text


def test_telegram_register(tg, monkeypatch, capsys):
    seen = []
    fake_api(monkeypatch, lambda r: seen.append(json.loads(r.content)) or httpx.Response(200, json={"ok": True, "result": True}))
    telegram.register()
    assert seen == [{"url": "https://bot.example.test/telegram", "secret_token": telegram.webhook_secret(), "allowed_updates": ["message"]}]
    assert TOKEN not in capsys.readouterr().out
