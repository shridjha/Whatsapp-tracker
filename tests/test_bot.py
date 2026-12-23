import json

import pytest

from app.core import repo
from tests.conftest import BOT_ENV, OWNER, post_webhook, text_msg, wa_payload


def users() -> int:
    from tests.test_core import count

    return count("users")


# --- webhook ---


def test_webhook_health(client):
    assert client.get("/health").status_code == 200


def test_webhook_startup_fails_without_config(bot_env, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.delenv("WHATSAPP_APP_SECRET")
    with pytest.raises(RuntimeError, match="WHATSAPP_APP_SECRET"):
        with TestClient(app):
            pass


def test_base_url_defaults_to_renders_own_address(monkeypatch):
    from app.config import env

    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://x.onrender.com")
    monkeypatch.delenv("BASE_URL", raising=False)
    assert env("BASE_URL") == "https://x.onrender.com"
    monkeypatch.setenv("BASE_URL", "https://mine.example")
    assert env("BASE_URL") == "https://mine.example"


def test_webhook_verify_handshake(client):
    good = {"hub.mode": "subscribe", "hub.verify_token": BOT_ENV["WHATSAPP_VERIFY_TOKEN"], "hub.challenge": "1158201444"}
    r = client.get("/webhook", params=good)
    assert (r.status_code, r.text) == (200, "1158201444")
    assert client.get("/webhook", params={**good, "hub.verify_token": "wrong"}).status_code == 403
    assert client.get("/webhook", params={**good, "hub.mode": "unsubscribe"}).status_code == 403
    assert client.get("/webhook").status_code == 403


@pytest.mark.parametrize("signature", [None, "sha256=deadbeef", "deadbeef", ""])
def test_webhook_rejects_bad_signature(client, handled, signature):
    assert post_webhook(client, wa_payload(text_msg("chai 20")), signature=signature).status_code == 403
    assert handled == []


def test_webhook_rejects_body_signed_with_other_secret(client, handled):
    from tests.conftest import sign

    body = json.dumps(wa_payload(text_msg("chai 20"))).encode()
    r = client.post("/webhook", content=body, headers={"X-Hub-Signature-256": sign(body, "other-secret")})
    assert r.status_code == 403 and handled == []


def test_webhook_bad_json_is_400(client, handled):
    from tests.conftest import sign

    body = b"{not json"
    assert client.post("/webhook", content=body, headers={"X-Hub-Signature-256": sign(body)}).status_code == 400


def test_webhook_ignores_status_updates(client, handled):
    statuses = [{"id": "wamid.out.1", "status": "delivered", "timestamp": "1750263773", "recipient_id": OWNER}]
    assert post_webhook(client, wa_payload(statuses=statuses)).status_code == 200
    assert handled == []


def test_webhook_handles_allowed_sender_once(db, client, handled):
    msg = text_msg("chai 20", msg_id="wamid.in.1")
    assert post_webhook(client, wa_payload(msg)).status_code == 200
    assert post_webhook(client, wa_payload(msg)).status_code == 200  # Meta redelivers
    assert len(handled) == 1
    user, message = handled[0]
    assert user.phone == OWNER and message["text"]["body"] == "chai 20"


def test_webhook_handles_each_message_in_a_payload(db, client, handled):
    post_webhook(client, wa_payload(text_msg("chai 20", "wamid.a"), text_msg("uber 230", "wamid.b")))
    assert [m["id"] for _, m in handled] == ["wamid.a", "wamid.b"]


def test_webhook_ignores_unknown_sender(db, client, handled):
    post_webhook(client, wa_payload(text_msg("chai 20", sender="919800000000")))
    assert handled == []
    assert users() == 0


# --- logging by text ---

from datetime import date, timedelta  # noqa: E402

import httpx  # noqa: E402

from app.bot import gemini as gemini_module  # noqa: E402
from app.bot import whatsapp  # noqa: E402
from app.core import rules  # noqa: E402


def understood(*expenses: tuple, intent: str = "log", transcript: str | None = None):
    """expenses: (amount, label, category, date-or-None)"""
    return gemini_module.Understanding(
        intent=intent,
        transcript=transcript,
        expenses=[gemini_module.ExpenseItem(amount=a, label=l, category=c, date=d) for a, l, c, d in expenses],
        correction=None,
        query=None,
    )


def owner_id() -> int:
    return repo.get_or_create_user(OWNER).id


def send(client, body: str, msg_id: str = "wamid.in.1", reply_to: str | None = None):
    assert post_webhook(client, wa_payload(text_msg(body, msg_id, reply_to=reply_to))).status_code == 200


def test_log_two_items_one_reply(db, client, gemini, sent):
    gemini.answer = understood(("230", "Uber", "Transport", None), ("20", "Chai", "food", None))
    send(client, "uber 230, chai 20")
    uid = owner_id()
    rows = repo.latest_batch(uid)
    assert [(e.label, e.amount_paise, e.category, e.source, e.raw_message) for e in rows] == [
        ("Uber", 23000, "Transport", "text", "uber 230, chai 20"),
        ("Chai", 2000, "Food", "text", "uber 230, chai 20"),
    ]
    assert len(sent) == 1
    assert sent[0]["to"] == OWNER and sent[0]["reply_to"] == "wamid.in.1"
    body = sent[0]["body"]
    assert "✅ ₹230 Uber → Transport" in body and "✅ ₹20 Chai → Food" in body
    assert "This month: ₹250" in body
    assert [e.label for e in repo.batch_by_reply(uid, sent[0]["id"])] == ["Uber", "Chai"]


def test_log_gemini_gets_categories_and_ist_today(db, client, gemini, sent):
    gemini.answer = understood(("20", "Chai", "Food", None))
    send(client, "chai 20")
    call = gemini.calls[0]
    assert call["text"] == "chai 20"
    assert call["categories"] == ["Food", "Groceries", "Transport", "Rent", "Shopping", "Bills", "Entertainment", "Health", "Other"]
    assert call["today"] == rules.today_ist()


def test_log_unknown_category_goes_to_other(db, client, gemini, sent):
    gemini.answer = understood(("40", "Samosa", "Snacks", None))
    send(client, "samosa 40")
    assert repo.latest_batch(owner_id())[0].category == "Other"
    assert "→ Other" in sent[0]["body"]


def test_log_empty_label_uses_category_name(db, client, gemini, sent):
    gemini.answer = understood(("500", "  ", "Bills", None))
    send(client, "bill 500")
    assert repo.latest_batch(owner_id())[0].label == "Bills"


def test_log_drops_bad_amount_and_says_so(db, client, gemini, sent):
    gemini.answer = understood(("0", "Pen", "Shopping", None), ("20", "Chai", "Food", None))
    send(client, "pen 0, chai 20")
    assert [e.label for e in repo.latest_batch(owner_id())] == ["Chai"]
    assert "Pen" in sent[0]["body"] and "✅ ₹20 Chai → Food" in sent[0]["body"]


def test_log_no_valid_amount(db, client, gemini, sent):
    gemini.answer = understood(("abc", "Something", "Food", None))
    send(client, "kuch liya")
    assert repo.latest_batch(owner_id()) == []
    assert "I couldn't find an amount" in sent[0]["body"]


def test_log_dates(db, client, gemini, sent):
    today = rules.today_ist()
    yesterday = today - timedelta(days=1)
    gemini.answer = understood(
        ("10", "Kal", "Food", yesterday.isoformat()),
        ("20", "Future", "Food", (today + timedelta(days=3)).isoformat()),
        ("30", "Ancient", "Food", (today - timedelta(days=400)).isoformat()),
        ("40", "Garbage", "Food", "kal"),
    )
    send(client, "four things")
    days = {e.label: e.spent_on for e in repo.latest_batch(owner_id())}
    assert days == {"Kal": yesterday, "Future": today, "Ancient": today, "Garbage": today}
    assert f"✅ ₹10 Kal → Food ({yesterday.day} {yesterday:%b})" in sent[0]["body"]
    assert "✅ ₹20 Future → Food\n" in sent[0]["body"]


def test_log_parse_rejects_broken_json():
    with pytest.raises(ValueError):
        gemini_module.parse("{not json")
    with pytest.raises(ValueError):
        gemini_module.parse('{"intent": "dance", "transcript": null, "expenses": [], "correction": null, "query": null}')
    ok = gemini_module.parse(
        '{"intent": "log", "transcript": null, "correction": null, "query": null,'
        ' "expenses": [{"amount": "450", "label": "Grocery", "category": "Groceries", "date": "2026-12-17"}]}'
    )
    assert ok.expenses[0].amount == "450"


def test_log_send_text_calls_graph_api(bot_env, monkeypatch):
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"messaging_product": "whatsapp", "messages": [{"id": "wamid.sent.9"}]})

    monkeypatch.setattr(whatsapp, "_http", lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    assert whatsapp.send_text(OWNER, "hello", reply_to="wamid.in.1") == "wamid.sent.9"
    req = seen[0]
    assert str(req.url) == f"https://graph.facebook.com/v24.0/{BOT_ENV['WHATSAPP_PHONE_ID']}/messages"
    assert req.headers["authorization"] == "Bearer test-token"
    assert json.loads(req.content) == {
        "messaging_product": "whatsapp", "to": OWNER, "type": "text",
        "text": {"body": "hello"}, "context": {"message_id": "wamid.in.1"},
    }


def test_log_send_text_raises_on_api_error(bot_env, monkeypatch):
    monkeypatch.setattr(
        whatsapp, "_http", lambda: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})))
    )
    with pytest.raises(httpx.HTTPStatusError):
        whatsapp.send_text(OWNER, "hello")


# --- voice notes and other message types ---

from tests.conftest import audio_msg  # noqa: E402


def test_voice_note_logged_with_transcript(db, client, gemini, sent, media):
    yesterday = rules.today_ist() - timedelta(days=1)
    gemini.answer = understood(("450", "Grocery", "Groceries", yesterday.isoformat()), transcript="kal 450 ka grocery liya")
    assert post_webhook(client, wa_payload(audio_msg())).status_code == 200
    assert media == ["1908647269898587"]
    call = gemini.calls[0]
    assert call["text"] is None and call["audio"] == (b"OggS-fake-voice", "audio/ogg")
    row = repo.latest_batch(owner_id())[0]
    assert (row.source, row.transcript, row.spent_on, row.amount_paise) == ("voice", "kal 450 ka grocery liya", yesterday, 45000)
    lines = sent[0]["body"].split("\n")
    assert lines[0] == '🎙️ Heard: "kal 450 ka grocery liya"'
    assert lines[1] == f"✅ ₹450 Grocery → Groceries ({yesterday.day} {yesterday:%b})"


@pytest.mark.parametrize(
    "kind, content",
    [
        ("image", {"image": {"id": "1", "mime_type": "image/jpeg"}}),
        ("sticker", {"sticker": {"id": "2", "mime_type": "image/webp"}}),
        ("location", {"location": {"latitude": 12.9, "longitude": 77.6}}),
        ("document", {"document": {"id": "3", "mime_type": "application/pdf"}}),
        ("video", {"video": {"id": "4", "mime_type": "video/mp4"}}),
    ],
)
def test_other_type_gets_text_or_voice_reply(db, client, gemini, sent, media, kind, content):
    msg = {"from": OWNER, "id": f"wamid.in.{kind}", "timestamp": "1", "type": kind, **content}
    post_webhook(client, wa_payload(msg))
    assert gemini.calls == [] and media == []
    assert sent[0]["body"] == "I understand text and voice notes only. Try: chai 20"
    assert repo.latest_batch(owner_id()) == []


def test_other_type_reaction_is_ignored(db, client, gemini, sent):
    msg = {"from": OWNER, "id": "wamid.in.r", "timestamp": "1", "type": "reaction", "reaction": {"message_id": "wamid.out.1", "emoji": "👍"}}
    post_webhook(client, wa_payload(msg))
    assert sent == [] and gemini.calls == []


def test_voice_download_media_fetches_url_then_bytes(bot_env, monkeypatch):
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "graph.facebook.com":
            return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=1", "mime_type": "audio/ogg; codecs=opus", "id": "1908647269898587"})
        return httpx.Response(200, content=b"OggS-bytes")

    monkeypatch.setattr(whatsapp, "_http", lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    assert whatsapp.download_media("1908647269898587") == (b"OggS-bytes", "audio/ogg")
    assert str(seen[0].url) == "https://graph.facebook.com/v24.0/1908647269898587"
    assert seen[1].url.host == "lookaside.fbsbx.com"
    assert all(r.headers["authorization"] == "Bearer test-token" for r in seen)


# --- corrections by reply ---


def correction(index=None, amount=None, label=None, category=None, day=None, delete=False):
    return gemini_module.Understanding(
        intent="correct", transcript=None, expenses=[], query=None,
        correction=gemini_module.Correction(index=index, amount=amount, label=label, category=category, date=day, delete=delete),
    )


def log_batches(client, gemini, sent):
    """Batch 1 'uber 230' (confirmed as wamid.out.1), batch 2 'chai 20, samosa 30' (wamid.out.2)."""
    gemini.answer = understood(("230", "Uber", "Transport", None))
    send(client, "uber 230", "wamid.in.1")
    gemini.answer = understood(("20", "Chai", "Food", None), ("30", "Samosa", "Food", None))
    send(client, "chai 20, samosa 30", "wamid.in.2")
    assert [m["id"] for m in sent] == ["wamid.out.1", "wamid.out.2"]


def amounts() -> dict[str, int]:
    return {e.label: e.amount_paise for e in repo.list_expenses(owner_id(), f"{rules.today_ist():%Y-%m}")}


def test_correct_reply_to_older_confirmation_fixes_that_batch(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(amount="340")
    send(client, "340 tha", "wamid.in.3", reply_to="wamid.out.1")
    assert [e.label for e in gemini.calls[-1]["candidates"]] == ["Uber"]
    assert amounts() == {"Uber": 34000, "Chai": 2000, "Samosa": 3000}
    assert sent[-1]["body"].startswith("✏️ Fixed: ₹340 Uber → Transport")
    assert "This month: ₹390" in sent[-1]["body"]


def test_correct_without_reply_uses_latest_batch(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(index=1, amount="35")
    send(client, "samosa 35 tha", "wamid.in.3")
    assert [e.label for e in gemini.calls[-1]["candidates"]] == ["Chai", "Samosa"]
    assert amounts() == {"Uber": 23000, "Chai": 2000, "Samosa": 3500}


def test_correct_reply_to_unknown_message_falls_back_to_latest(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(index=0, label="Masala chai")
    send(client, "masala chai tha", "wamid.in.3", reply_to="wamid.something.else")
    assert [e.label for e in gemini.calls[-1]["candidates"]] == ["Chai", "Samosa"]
    assert "Masala chai" in amounts()


def test_correct_asks_which_one_when_unclear(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(amount="50")
    send(client, "50 tha", "wamid.in.3")
    assert sent[-1]["body"].startswith("Which one: Chai or Samosa?")
    gemini.answer = correction(index=7, amount="50")
    send(client, "50 tha", "wamid.in.4")
    assert sent[-1]["body"].startswith("Which one: Chai or Samosa?")
    assert amounts() == {"Uber": 23000, "Chai": 2000, "Samosa": 3000}


def test_correct_single_candidate_needs_no_index(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(category="food")
    send(client, "food mein daalo", "wamid.in.3", reply_to="wamid.out.1")
    uber = next(e for e in repo.list_expenses(owner_id(), f"{rules.today_ist():%Y-%m}") if e.label == "Uber")
    assert uber.category == "Food"
    assert sent[-1]["body"].startswith("✏️ Fixed: ₹230 Uber → Food")


def test_correct_delete_removes_entry(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(delete=True)
    send(client, "galat hai, hata do", "wamid.in.3", reply_to="wamid.out.1")
    assert "Uber" not in amounts()
    assert sent[-1]["body"].startswith("🗑️ Removed: ₹230 Uber")
    assert "This month: ₹50" in sent[-1]["body"]


def test_correct_unknown_category_changes_nothing(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(category="Snacks")
    send(client, "snacks mein daalo", "wamid.in.3", reply_to="wamid.out.1")
    assert "Snacks" in sent[-1]["body"] and "Nothing changed" in sent[-1]["body"]
    assert repo.batch_by_reply(owner_id(), "wamid.out.1")[0].category == "Transport"


def test_correct_bad_amount_or_nothing_to_change(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    gemini.answer = correction(amount="lots")
    send(client, "bahut tha", "wamid.in.3", reply_to="wamid.out.1")
    assert "Nothing changed" in sent[-1]["body"]
    gemini.answer = correction(day="2999-01-01")
    send(client, "kal tha", "wamid.in.4", reply_to="wamid.out.1")
    assert "Nothing changed" in sent[-1]["body"]
    assert amounts()["Uber"] == 23000


def test_correct_date_change_shows_in_reply(db, client, gemini, sent):
    log_batches(client, gemini, sent)
    yesterday = rules.today_ist() - timedelta(days=1)
    gemini.answer = correction(day=yesterday.isoformat())
    send(client, "kal tha", "wamid.in.3", reply_to="wamid.out.1")
    assert sent[-1]["body"].startswith(f"✏️ Fixed: ₹230 Uber → Transport ({yesterday.day} {yesterday:%b})")


def test_correct_cannot_reach_another_users_expense(db, client, gemini, sent, monkeypatch):
    monkeypatch.setenv("ALLOWED_NUMBERS", f"{OWNER},919800000000")
    gemini.answer = understood(("230", "Uber", "Transport", None))
    post_webhook(client, wa_payload(text_msg("uber 230", "wamid.b.1", sender="919800000000")))
    other_reply = sent[-1]["id"]
    gemini.answer = correction(index=0, amount="1")
    send(client, "1 tha", "wamid.in.9", reply_to=other_reply)
    assert gemini.calls[-1]["candidates"] == []
    other = repo.get_or_create_user("919800000000").id
    assert repo.latest_batch(other)[0].amount_paise == 23000
    assert "Nothing changed" in sent[-1]["body"]


# --- questions: answer, top categories, dashboard link ---

import re  # noqa: E402


def ask(period="this_month", category=None):
    return gemini_module.Understanding(
        intent="query", transcript=None, expenses=[], correction=None,
        query=gemini_module.Query(category=category, period=period),
    )


def seed(*rows: tuple) -> None:
    """rows: (category name, rupees, date)"""
    uid = owner_id()
    c = {x.name: x.id for x in repo.list_categories(uid)}
    repo.add_expenses(uid, [repo.NewExpense(c[name], rupees * 100, name, day, "dashboard") for name, rupees, day in rows])


def link_token(body: str) -> str:
    m = re.search(r"Dashboard \(works once, 15 min\): https://bot\.example\.test/login\?t=(\S+)$", body)
    assert m, body
    return m.group(1)


def test_question_food_this_month(db, client, gemini, sent):
    today = rules.today_ist()
    seed(("Rent", 5000, today), ("Food", 3000, today), ("Food", 240, today), ("Transport", 2100, today))
    gemini.answer = ask(category="Food")
    send(client, "food pe kitna gaya?")
    lines = sent[0]["body"].split("\n")
    assert lines[:3] == [
        "Food this month: ₹3,240",
        f"{today:%B} so far: ₹10,340",
        "Top: Rent ₹5,000 · Food ₹3,240 · Transport ₹2,100",
    ]
    token = link_token(sent[0]["body"])
    assert repo.redeem_login_token(token) == owner_id()
    assert repo.redeem_login_token(token) is None
    assert sent[0]["reply_to"] == "wamid.in.1"


@pytest.mark.parametrize("word", ["spending", "Kharcha", " TOTAL ", "dashboard"])
def test_question_keyword_overview_skips_gemini(db, client, gemini, sent, word):
    today = rules.today_ist()
    seed(("Food", 20, today))
    send(client, word)
    assert gemini.calls == []
    lines = sent[0]["body"].split("\n")
    assert lines[0] == f"{today:%B} so far: ₹20"
    assert lines[1] == "Top: Food ₹20"
    link_token(sent[0]["body"])


def test_question_periods(db, client, gemini, sent):
    today = rules.today_ist()
    this_first = today.replace(day=1)
    last_first = (this_first - timedelta(days=1)).replace(day=1)
    days = [today, today - timedelta(days=1), today - timedelta(days=6), last_first + timedelta(days=14)]
    seed(*[("Food", 100 * (i + 1), d) for i, d in enumerate(days)])

    def expected(start, end):
        return rules.format_inr(sum(100 * (i + 1) * 100 for i, d in enumerate(days) if start <= d <= end))

    cases = {
        "today": f"Today: {expected(today, today)}",
        "yesterday": f"Yesterday: {expected(today - timedelta(days=1), today - timedelta(days=1))}",
        "this_week": f"This week: {expected(rules.week_start(today), today)}",
        "last_month": f"Last month: {expected(last_first, this_first - timedelta(days=1))}",
    }
    for n, (period, answer) in enumerate(cases.items()):
        gemini.answer = ask(period=period)
        send(client, f"question {period}", f"wamid.in.q{n}")
        assert sent[-1]["body"].split("\n")[0] == answer, period
    lines = sent[-1]["body"].split("\n")
    assert lines[1].startswith(f"{last_first:%B} total: ") or lines[1] == f"Nothing logged in {last_first:%B}."


def test_question_answer_not_repeated_for_this_month(db, client, gemini, sent):
    today = rules.today_ist()
    seed(("Food", 50, today))
    gemini.answer = ask(period="this_month")
    send(client, "is mahine kitna?")
    assert sent[0]["body"].split("\n")[0] == f"{today:%B} so far: ₹50"


def test_question_unknown_category_and_period_mean_all_this_month(db, client, gemini, sent):
    today = rules.today_ist()
    seed(("Food", 50, today), ("Bills", 70, today))
    gemini.answer = ask(period="this_week", category="Snacks")
    send(client, "snacks this week?")
    assert sent[0]["body"].split("\n")[0].startswith("This week: ")
    gemini.answer = ask(period="fortnight", category=None)
    send(client, "pichle do hafte?", "wamid.in.2")
    assert sent[1]["body"].split("\n")[0] == f"{today:%B} so far: ₹120"


def test_question_empty_month_still_has_link(db, client, gemini, sent):
    today = rules.today_ist()
    gemini.answer = ask(category="Food")
    send(client, "food kitna?")
    lines = sent[0]["body"].split("\n")
    assert lines[:2] == ["Food this month: ₹0", f"Nothing logged in {today:%B} yet."]
    link_token(sent[0]["body"])


# --- help, first-logs hint, failures ---

import logging  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from google.genai import errors as genai_errors  # noqa: E402

HINT = 'Wrong? Reply to this message, like "340 tha" or "Transport mein daalo"'


@pytest.mark.parametrize("word", ["help", "Hi", " hello "])
def test_help_keywords_skip_gemini(db, client, gemini, sent, word):
    send(client, word)
    assert gemini.calls == []
    assert sent[0]["body"].startswith("Hi! I keep track of what you spend.")
    assert repo.latest_batch(owner_id()) == []


@pytest.mark.parametrize("intent", ["help", "unknown"])
def test_help_for_gemini_help_or_unknown(db, client, gemini, sent, intent):
    gemini.answer = understood(intent=intent)
    send(client, "kya kar sakte ho?")
    assert sent[0]["body"].startswith("Hi! I keep track of what you spend.")


def test_hint_on_first_five_logs_only(db, client, gemini, sent):
    gemini.answer = understood(("20", "Chai", "Food", None))
    for n in range(6):
        send(client, "chai 20", f"wamid.in.h{n}")
    assert [HINT in m["body"] for m in sent] == [True] * 5 + [False]
    assert sent[0]["body"].split("\n")[-1] == HINT


def test_hint_count_ignores_dashboard_entries_and_counts_deleted(db, client, gemini, sent):
    uid = owner_id()
    seed(("Food", 10, rules.today_ist()))  # dashboard entry
    assert repo.whatsapp_batch_count(uid) == 0
    gemini.answer = understood(("20", "Chai", "Food", None))
    send(client, "chai 20")
    repo.delete_expense(uid, repo.latest_batch(uid)[0].id)
    assert repo.whatsapp_batch_count(uid) == 1


TRY_AGAIN = "Something went wrong, please try again."


def test_failure_gemini_error_replies_try_again_and_logs_no_text(db, client, gemini, sent, caplog):
    gemini.answer = ValueError("secret groceries 450")
    with caplog.at_level(logging.INFO):
        send(client, "secret groceries 450")
    assert sent[-1]["body"] == TRY_AGAIN
    assert "secret groceries" not in caplog.text
    assert "ValueError" in caplog.text and "wamid.in.1" in caplog.text
    send(client, "secret groceries 450")  # Meta redelivers the same message
    assert len(sent) == 1


def test_failure_db_error_replies_try_again(db, client, gemini, sent, monkeypatch):
    monkeypatch.setattr(repo, "list_categories", lambda user_id: (_ for _ in ()).throw(RuntimeError("db down")))
    send(client, "chai 20")
    assert sent[-1]["body"] == TRY_AGAIN


def test_failure_when_sending_also_fails_still_answers_meta(db, client, gemini, monkeypatch):
    from app.bot import whatsapp as wa

    def broken(*a, **k):
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(wa, "send_text", broken)
    gemini.answer = understood(("20", "Chai", "Food", None))
    assert post_webhook(client, wa_payload(text_msg("chai 20"))).status_code == 200


# --- Gemini: short wait, one backup model ---


class FakeModels:
    def __init__(self, outcomes):
        self.outcomes, self.models, self.waits = list(outcomes), [], []

    def generate_content(self, model, contents, config):
        self.models.append(model)
        self.waits.append(config.http_options and config.http_options.timeout)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)


GOOD = '{"intent": "help", "transcript": null, "expenses": [], "correction": null, "query": null}'


def busy():
    return genai_errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})


def use_fake_models(monkeypatch, outcomes):
    fake = FakeModels(outcomes)
    monkeypatch.setattr(gemini_module, "_client", lambda: SimpleNamespace(models=fake))
    return fake


def test_fallback_model_used_when_gemini_busy(bot_env, monkeypatch):
    fake = use_fake_models(monkeypatch, [busy(), GOOD])
    assert gemini_module.understand("hi", ["Other"], date(2026, 12, 18)).intent == "help"
    assert fake.models == ["test-model", "gemini-3.5-flash-lite"]
    assert fake.waits == [10_000, None]  # the backup gets the client's full 20 s


def test_fallback_model_can_be_set(bot_env, monkeypatch):
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "other-lite")
    fake = use_fake_models(monkeypatch, [httpx.ReadTimeout("slow"), GOOD])
    gemini_module.understand("hi", ["Other"], date(2026, 12, 18))
    assert fake.models == ["test-model", "other-lite"]


def test_fallback_on_rate_limit_but_not_on_bad_request(bot_env, monkeypatch):
    limited = genai_errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}})
    fake = use_fake_models(monkeypatch, [limited, GOOD])
    gemini_module.understand("hi", ["Other"], date(2026, 12, 18))
    assert len(fake.models) == 2
    bad = genai_errors.ClientError(400, {"error": {"code": 400, "message": "bad", "status": "INVALID_ARGUMENT"}})
    fake = use_fake_models(monkeypatch, [bad, GOOD])
    with pytest.raises(genai_errors.ClientError):
        gemini_module.understand("hi", ["Other"], date(2026, 12, 18))
    assert len(fake.models) == 1


def test_fallback_both_busy_raises(bot_env, monkeypatch):
    use_fake_models(monkeypatch, [busy(), busy()])
    with pytest.raises(genai_errors.ServerError):
        gemini_module.understand("hi", ["Other"], date(2026, 12, 18))


def test_fallback_on_a_real_library_timeout():
    """A server that accepts and never answers, so the library raises its own timeout, whatever class that is."""
    import socket

    from google import genai
    from google.genai import types

    with socket.create_server(("127.0.0.1", 0)) as silent:
        client = genai.Client(api_key="x", http_options=types.HttpOptions(
            base_url=f"http://127.0.0.1:{silent.getsockname()[1]}", timeout=200, retry_options=types.HttpRetryOptions(attempts=1)))
        with pytest.raises(Exception) as caught:
            client.models.generate_content(model="m", contents="x")
    assert gemini_module._worth_retrying(caught.value), type(caught.value)


def test_gemini_client_waits_at_most_20s_without_own_retries(bot_env):
    gemini_module._client.cache_clear()
    opts = gemini_module.HTTP_OPTIONS
    assert opts.timeout == 20_000 and opts.retry_options.attempts == 1


# --- failures after saving, and before handling (audit 21 Dec) ---

SAVED_UNCONFIRMED = "That was saved, but I couldn't confirm it. Type spending to check before sending it again."


def flaky_send(monkeypatch, fail_times: int = 1) -> list:
    """send_text that fails the first `fail_times` calls (like a timeout), then records replies."""
    from app.bot import whatsapp

    replies, calls = [], {"n": 0}

    def send(to, body, reply_to=None):
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise httpx.ReadTimeout("slow")
        replies.append({"to": to, "body": body, "reply_to": reply_to})
        return f"wamid.out.{calls['n']}"

    monkeypatch.setattr(whatsapp, "send_text", send)
    return replies


def test_failure_after_saving_does_not_ask_to_send_again(db, client, gemini, monkeypatch):
    replies = flaky_send(monkeypatch)
    gemini.answer = understood(("20", "Chai", "Food", None))
    send(client, "chai 20")
    assert [e.label for e in repo.latest_batch(owner_id())] == ["Chai"]
    assert replies == [{"to": OWNER, "body": SAVED_UNCONFIRMED, "reply_to": "wamid.in.1"}]


def test_failure_after_delete_does_not_ask_to_send_again(db, client, gemini, sent, monkeypatch):
    gemini.answer = understood(("230", "Uber", "Transport", None), ("20", "Chai", "Food", None))
    send(client, "uber 230, chai 20")
    replies = flaky_send(monkeypatch)
    gemini.answer = gemini_module.Understanding(
        intent="correct", transcript=None, expenses=[], query=None,
        correction=gemini_module.Correction(index=1, amount=None, label=None, category=None, date=None, delete=True),
    )
    send(client, "chai delete", "wamid.in.2", reply_to=sent[0]["id"])
    assert [e.label for e in repo.latest_batch(owner_id())] == ["Uber"]
    assert replies[0]["body"] == SAVED_UNCONFIRMED


def test_failure_before_saving_still_says_try_again(db, client, gemini, monkeypatch):
    replies = flaky_send(monkeypatch)
    send(client, "spending")  # a question: nothing is saved before the reply fails
    assert replies[0]["body"] == TRY_AGAIN


def test_failure_database_down_before_handling_replies(db, client, gemini, sent, monkeypatch, caplog):
    import psycopg

    def down(phone):
        raise psycopg.OperationalError("connection to server failed")

    monkeypatch.setattr(repo, "get_or_create_user", down)
    with caplog.at_level(logging.ERROR):
        send(client, "secret chai 20")
    assert sent == [{"to": OWNER, "body": TRY_AGAIN, "reply_to": "wamid.in.1", "id": "wamid.out.1"}]
    assert "OperationalError" in caplog.text and "secret" not in caplog.text
    assert gemini.calls == []
