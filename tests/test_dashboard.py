import logging

import pytest

from app.core import repo
from tests.conftest import OWNER, login

EXPIRED = "It has expired or was already used."
ASK = "Ask the bot anything in the chat to get a login link."


# --- login and session ---


def test_login_link_works_once(db, web):
    user = repo.get_or_create_user(OWNER)
    token = repo.create_login_token(user.id)
    r = web.get(f"/login?t={token}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie and "max-age=2592000" in cookie
    assert token not in r.headers["set-cookie"]
    page = web.get("/")
    assert page.status_code == 200 and 'aria-label="Main"' in page.text and ASK not in page.text
    assert "Log out" in web.get("/categories").text

    web.cookies.clear()
    again = web.get(f"/login?t={token}", follow_redirects=False)
    assert again.status_code == 400 and EXPIRED in again.text and "set-cookie" not in again.headers


@pytest.mark.parametrize("query", ["?t=made-up-token", "?t=", ""])
def test_login_bad_link(db, web, query):
    r = web.get(f"/login{query}", follow_redirects=False)
    assert r.status_code == 400 and EXPIRED in r.text


def test_login_expired_link(db, web):
    from app.core.db import transaction

    user = repo.get_or_create_user(OWNER)
    token = repo.create_login_token(user.id)
    with transaction() as cur:
        cur.execute("update login_tokens set expires_at = now() - interval '1 second'")
    assert EXPIRED in web.get(f"/login?t={token}").text


def test_login_old_link_opens_the_dashboard_only_when_logged_in(db, web):
    user = repo.get_or_create_user(OWNER)
    token = repo.create_login_token(user.id)
    web.get(f"/login?t={token}")
    again = web.get(f"/login?t={token}", follow_redirects=False)
    assert again.status_code == 303 and again.headers["location"] == "/" and "set-cookie" not in again.headers
    web.post("/logout")
    assert web.get(f"/login?t={token}", follow_redirects=False).status_code == 400


def test_login_pages_need_a_session(db, web):
    r = web.get("/", follow_redirects=False)
    assert r.status_code == 401 and ASK in r.text and 'aria-label="Main"' not in r.text


def test_login_forged_or_tampered_cookie_is_refused(db, web):
    login(web)
    value = web.cookies.get("session")
    web.cookies.clear()
    web.cookies.set("session", value[:-2] + ("AA" if value[-2:] != "AA" else "BB"), domain="testserver")
    assert web.get("/").status_code == 401
    from itsdangerous import URLSafeTimedSerializer

    web.cookies.clear()
    forged = URLSafeTimedSerializer("guessed-secret", salt="dashboard-session").dumps(1)
    web.cookies.set("session", forged, domain="testserver")
    assert web.get("/").status_code == 401


def test_login_session_expires_after_30_days(db, web, monkeypatch):
    login(web)
    import time as time_module

    real = time_module.time
    monkeypatch.setattr(time_module, "time", lambda: real() + 31 * 86400)
    assert web.get("/").status_code == 401


def test_logout(db, web):
    login(web)
    r = web.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert web.get("/").status_code == 401


def test_login_cookie_not_secure_on_plain_http(db, bot_env, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setenv("BASE_URL", "http://localhost:8000")
    with TestClient(app) as local:
        user = repo.get_or_create_user(OWNER)
        r = local.get(f"/login?t={repo.create_login_token(user.id)}", follow_redirects=False)
        assert "secure" not in r.headers["set-cookie"].lower()
        assert local.get("/").status_code == 200


def test_login_startup_fails_without_session_secret(bot_env, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.delenv("SESSION_SECRET")
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        with TestClient(app):
            pass


def test_login_pages_are_not_cached(db, web):
    login(web)
    r = web.get("/")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "same-origin"


def test_login_token_is_blanked_in_access_log():
    from app.main import HideLoginToken

    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("1.2.3.4:5", "GET", "/login?t=SECRET123", "1.1", 303), None)
    assert HideLoginToken().filter(record) is True
    assert "SECRET123" not in record.getMessage() and "/login?t=…" in record.getMessage()
    other = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                              ("1.2.3.4:5", "GET", "/?month=2026-11", "1.1", 200), None)
    HideLoginToken().filter(other)
    assert "/?month=2026-11" in other.getMessage()


# --- month view ---

import re  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from app.core import rules  # noqa: E402
from app.dashboard.routes import day_chart, huge_days  # noqa: E402


def months_back(n: int, today: date | None = None) -> tuple[date, date]:
    """First and last day of the month n months before today's month."""
    first = (today or rules.today_ist()).replace(day=1)
    for _ in range(n):
        first = (first - timedelta(days=1)).replace(day=1)
    return rules.month_range(f"{first:%Y-%m}")


def add(user, *rows):
    """rows: (category name, rupees, date, label)"""
    ids = {c.name: c.id for c in repo.list_categories(user.id)}
    repo.add_expenses(user.id, [repo.NewExpense(ids[c], r * 100, label, d, "dashboard") for c, r, d, label in rows])


def text(html: str) -> str:
    """Page text without tags, spaces squeezed, so tests read like what you see."""
    html = re.sub(r"<style>.*?</style>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_month_past_month_numbers(db, web):
    user = login(web)
    p_first, p_last = months_back(1)
    pp_first, _ = months_back(2)
    add(user, ("Food", 1000, pp_first, "Groceries"),
        ("Food", 600, p_first, "Groceries"), ("Rent", 500, p_last, "Room"))
    page = text(web.get(f"/?month={p_first:%Y-%m}").text)
    assert f"{p_first:%B %Y}" in page
    assert "Spent ₹1,100" in page
    assert f"₹100 10% more than {pp_first:%B}" in page
    average = (110000 + 50 * p_last.day) // (100 * p_last.day) * 100
    assert f"{rules.format_inr(average)} a day on average" in page
    assert "Food ₹600 55%" in page and "Rent ₹500 45%" in page
    assert f"{p_last:%-d %b} ₹500" in page  # by-day table lists days with spending
    assert "Room" not in page and "Recent" not in page  # single entries are on the Entries page only


def test_month_current_month_compares_same_days_of_last_month(db, web):
    user = login(web)
    today = rules.today_ist()
    p_first, p_last = months_back(1)
    add(user, ("Food", 600, p_first, "Early"), ("Rent", 500, p_last, "Late"), ("Food", 300, today, "Now"))
    page = text(web.get("/").text)
    assert "Spent so far ₹300" in page
    if today.day >= p_last.day:
        assert f"₹800 73% less than {p_first:%B}" in page
    else:
        assert f"₹300 50% less than 1–\u2060{today.day} {p_first:%B}" in page
    average = (30000 + 50 * today.day) // (100 * today.day) * 100
    assert f"Today ₹300 Average {rules.format_inr(average)}" in page and "a day on average" not in page


def test_month_today_box_shows_today_and_its_categories_biggest_first(db, web, monkeypatch):
    today = date(2026, 12, 24)
    monkeypatch.setattr(rules, "today_ist", lambda: today)
    user = login(web)

    def box():
        html = re.search(r'<a class="k-stat" href="#view" data-opens="by-day">.*?</a>', web.get("/").text, re.S)[0]
        names = re.search(r'role="img" aria-label="([^"]*)"', html)
        return text(html).strip(), names and names[1], html.count("<svg")

    add(user, ("Rent", 12000, today - timedelta(days=1), "Room"))
    assert box() == ("Today ₹0 Nothing yet Average ₹500", None, 0)
    add(user, ("Food", 60, today, "Lunch"), ("Transport", 100, today, "Auto"), ("Food", 60, today, "Dinner"))
    assert box() == ("Today ₹220 Average ₹509", "Food, Transport", 2)
    add(user, ("Bills", 20, today, "a"), ("Health", 10, today, "b"))
    assert box() == ("Today ₹250 Average ₹510", "Food, Transport, Bills, Health", 4)  # four still fit
    add(user, ("Shopping", 5, today, "c"))
    assert box() == ("Today ₹255 +2 Average ₹511", "Food, Transport, Bills, Health, Shopping", 3)


def test_month_lists_are_hidden_until_tapped(db, web):
    user = login(web)
    add(user, ("Food", 300, rules.today_ist(), "a"))
    html = web.get("/").text
    for key in ("by-category", "by-day"):
        assert f'<input type="checkbox" name="view" id="{key}" aria-label="{key.replace("-", " ").capitalize()}">' in html  # not checked
    assert '.k-tabs:not(:has(#by-category:checked)) [data-panel=cats]' in html and 'data-panel="cats"' in html
    assert '.k-tabs:not(:has(#by-day:checked)) [data-panel=days]{display:none}' in html and 'data-panel="days"' in html
    assert '<label class="k-ring" for="by-category" data-opens="by-category">' in html  # the ring opens it too


def test_month_page_needs_two_database_visits(db, web, monkeypatch):
    user = login(web)
    add(user, ("Food", 300, rules.today_ist(), "a"))
    visits, real = [], repo.transaction
    monkeypatch.setattr(repo, "transaction", lambda: visits.append(1) or real())
    assert web.get("/").status_code == 200 and len(visits) == 2


def test_month_boxes_open_by_day_and_the_month_before(db, web):
    user = login(web)
    p_first, _ = months_back(1)
    pp_first, _ = months_back(2)
    add(user, ("Food", 200, p_first, "a"), ("Food", 300, rules.today_ist(), "b"))
    now, past = web.get("/").text, web.get(f"/?month={p_first:%Y-%m}").text
    assert f'<a class="k-stat" href="/?month={p_first:%Y-%m}">' in now
    assert f'<a class="k-stat" href="/?month={pp_first:%Y-%m}">' in past
    for html in (now, past):
        assert 'href="#view" data-opens="by-day"' in html and 'id="view"' in html
    assert ">Today<" in now and ">Today<" not in past


def test_month_change_when_last_month_empty_or_same(db, web):
    user = login(web)
    p_first, _ = months_back(1)
    pp_first, _ = months_back(2)
    add(user, ("Food", 200, p_first, "Chai"))
    assert f"Nothing logged in {pp_first:%B} to compare" in text(web.get(f"/?month={p_first:%Y-%m}").text)
    add(user, ("Food", 200, pp_first, "Chai"))
    assert f"Same as {pp_first:%B}" in text(web.get(f"/?month={p_first:%Y-%m}").text)


def test_month_long_total_gets_smaller_text_so_it_fits_the_ring(db, web):
    user = login(web)
    today = rules.today_ist()
    add(user, ("Rent", 999999, today, "a"))
    assert '<span class="amount-hero">₹9,99,999</span>' in web.get("/").text
    repo.add_expenses(user.id, [repo.NewExpense(cat_id(user, "Food"), 50, "b", today, "text")])
    html = web.get("/").text
    assert '<span class="amount-large">₹9,99,999.50</span>' in html
    assert "Food ₹0.50 under 1%" in text(html)


def test_month_empty_month(db, web):
    login(web)
    today = rules.today_ist()
    page = text(web.get("/").text)
    assert f"Nothing logged in {today:%B} yet" in page and "chai 20" in page
    past = text(web.get(f"/?month={months_back(1)[0]:%Y-%m}").text)
    assert f"Nothing logged in {months_back(1)[0]:%B}" in past and "chai 20" not in past


def test_month_tiny_change_is_not_shown_as_zero_percent(db, web):
    user = login(web)
    p_first, _ = months_back(1)
    pp_first, _ = months_back(2)
    add(user, ("Rent", 30000, pp_first, "a"), ("Rent", 30010, p_first, "b"))
    assert "₹10 Under 1% more than" in text(web.get(f"/?month={p_first:%Y-%m}").text)


@pytest.mark.parametrize("bad", ["abc", "2026-13", "1999-12", "2026-1", "9999-12"])
def test_month_bad_or_future_month_shows_this_month(db, web, bad):
    login(web)
    r = web.get(f"/?month={bad}")
    assert r.status_code == 200 and f"{rules.today_ist():%B %Y}" in text(r.text)


def test_month_future_month_shows_this_month_and_no_next_link(db, web):
    login(web)
    today = rules.today_ist()
    nxt = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    r = web.get(f"/?month={nxt:%Y-%m}")
    assert f"{today:%B %Y}" in text(r.text)
    assert f"?month={nxt:%Y-%m}" not in r.text
    assert 'aria-disabled="true" aria-label="Next month"' in r.text  # greyed out, so the arrows read as a pair
    prev, _ = months_back(1)
    assert f'href="/?month={prev:%Y-%m}"' in r.text


def test_month_prev_and_next_links_for_past_month(db, web):
    login(web)
    p_first, _ = months_back(1)
    pp_first, _ = months_back(2)
    html = web.get(f"/?month={p_first:%Y-%m}").text
    assert f'href="/?month={pp_first:%Y-%m}"' in html
    assert f'href="/?month={rules.today_ist():%Y-%m}"' in html


def test_month_other_users_data_never_shown(db, web):
    me = login(web)
    other = repo.get_or_create_user("919800000000")
    today = rules.today_ist()
    add(other, ("Food", 999, today, "NotMine"))
    add(me, ("Food", 5, today, "Mine"))
    page = text(web.get("/").text)
    assert "Spent so far ₹5 Today ₹5" in page and "₹999" not in page and "₹1,004" not in page


# --- month view: charts (plain HTML/CSS) ---


def test_chart_category_bars_scaled_to_largest(db, web):
    user = login(web)
    first, last = months_back(1)
    add(user, ("Food", 600, first, "a"), ("Rent", 500, last, "b"), ("Bills", 150, last, "c"))
    html = web.get(f"/?month={first:%Y-%m}").text
    bars = re.findall(r'class="fill" style="width: ([\d.]+)%"', html)
    assert bars == ["100.0", "83.3", "25.0"]  # largest first, one per category


def test_chart_day_columns_one_per_day(db, web):
    user = login(web)
    first, last = months_back(1)
    add(user, ("Food", 400, first, "a"), ("Food", 100, last, "b"))
    html = web.get(f"/?month={first:%Y-%m}").text
    cols = re.findall(r'<li title="([^"]+)" style="height: ([\d.]+)%"', html)
    assert len(cols) == last.day
    assert cols[0] == (f"{first:%-d %b}: ₹400", "100.0")
    assert cols[-1] == (f"{last:%-d %b}: ₹100", "25.0")
    assert cols[1] == (f"{first + timedelta(days=1):%-d %b}: ₹0", "0.0")


def test_chart_tiny_day_still_visible(db, web):
    user = login(web)
    first, last = months_back(1)
    add(user, ("Rent", 50000, first, "a"), ("Food", 10, last, "b"))
    html = web.get(f"/?month={first:%Y-%m}").text
    assert f'<li title="{last:%-d %b}: ₹10" style="height: 2.0%"' in html


def test_chart_huge_day_is_cut_short_with_its_amount(db, web):
    user = login(web)
    first, last = months_back(1)
    add(user, ("Rent", 12000, first, "rent"),
        *[("Food", rupees, first + timedelta(days=n), "x") for n, rupees in enumerate((800, 400, 200), 3)])
    html = web.get(f"/?month={first:%Y-%m}").text
    heights = dict(re.findall(r'<li title="[^:]+: (₹[\d,]+)" style="height: ([\d.]+)%"', html))
    assert heights == {"₹12,000": "100.0", "₹800": "70.0", "₹400": "35.0", "₹200": "17.5", "₹0": "0.0"}
    assert html.count('class="top cut"') == 1 and '<span class="tiny">₹12,000</span></li>' in html
    assert "cut short" in html


@pytest.mark.parametrize("rupees, cut", [
    ([], []),
    ([12000], []),
    ([12000, 800, 400], []),  # too few normal days left to compare
    ([800, 12000, 400, 200], [12000]),
    ([2000, 800, 400, 200], [2000]),  # exactly 2.5 times
    ([1999, 800, 400, 200], []),
    ([12000, 9000, 800, 400, 200], [12000, 9000]),  # two alike, both far above the rest
    ([12000, 11000, 10000, 9000, 800, 400, 200], []),  # four: that is a normal day by now
])
def test_chart_which_days_are_cut(rupees, cut):
    days = [(date(2026, 11, n), r * 100) for n, r in enumerate(rupees, 1)] + [(date(2026, 11, 30), 0)]
    assert [paise // 100 for _, paise in huge_days(days)] == cut


def test_chart_amounts_of_close_cut_days_do_not_overlap():
    def amounts(second_day):
        days = [(date(2026, 11, 1), 12000), (date(2026, 11, second_day), 9000)]
        return day_chart(days + [(date(2026, 11, n), 100) for n in (20, 21, 22)])["cut_amounts"]

    assert amounts(12) == [date(2026, 11, 1)]
    assert amounts(13) == [date(2026, 11, 1), date(2026, 11, 13)]


def test_chart_page_has_only_the_tap_script_and_charts_are_labelled(db, web):
    user = login(web)
    add(user, ("Food", 20, rules.today_ist(), "chai"))
    html = web.get("/").text
    assert re.findall(r"<script[^>]*>", html) == ["<script>"] and "k-going" in html  # nothing loaded from elsewhere
    assert 'role="img" aria-label="Spending by day' in html


# --- ring and category colours ---


def ring_angles(slices) -> list[tuple[float, float]]:
    """Start and end angle of each slice's outer edge, clockwise from the top."""
    import math

    out = []
    for _, path, _ in slices:
        (x1, y1), (x2, y2) = [map(float, p) for p in re.findall(r"[M ]([\d.]+) ([\d.]+)(?=[AL])", path)[:2]]
        out.append(tuple(math.atan2(x - 150, 150 - y) % (2 * math.pi) for x, y in ((x1, y1), (x2, y2))))
    return out


def totals(*paise: int) -> list[repo.CategoryTotal]:
    return [repo.CategoryTotal(n, f"c{n}", p) for n, p in enumerate(paise, 1)]


@pytest.mark.parametrize("paise", [
    (60000, 40000), (2000, 858000, 1200000, 10000, 6000), (1, 1, 1, 99999999, 1, 1, 1, 1), (500,) * 20,
])
def test_ring_slices_are_visible_and_never_overlap(paise):
    from app.dashboard.routes import ring

    angles = ring_angles(ring(totals(*paise)))
    assert len(angles) == len(paise)
    end = 0.0
    for start, stop in angles:
        assert end < start < stop
        end = stop


def test_ring_one_category_goes_all_the_way_round():
    from app.dashboard.routes import ring

    [(start, stop)] = ring_angles(ring(totals(2000)))
    assert start < 0.1 and stop > 6.1


def test_ring_puts_an_icon_only_where_it_fits(db, web):
    from app.dashboard.routes import ring

    assert [spot is not None for _, _, spot in ring(totals(1200000, 858000, 2000))] == [True, True, False]
    assert ring(totals(2000))[0][2] == (50.0, 92.33)  # one category: its middle is at the bottom

    user = login(web)
    repo.add_category(user.id, "Zumba")
    add(user, ("Transport", 20, rules.today_ist(), "Bus"), ("Food", 5000, rules.today_ist(), "Party"),
        ("Zumba", 9000, rules.today_ist(), "Class"))
    html = web.get("/").text
    assert re.findall(r"<path [^>]*><title>(\w+)", html) == ["Zumba", "Food", "Transport"]  # biggest first
    on_ring = re.findall(r'<span class="on first".*?</span>', html)
    assert len(on_ring) == 2 and ">Z<" in on_ring[0] and "<svg" in on_ring[1]


def saved_icon(user, name: str) -> str | None:
    return next(c.icon for c in repo.list_categories(user.id) if c.name == name)


def test_category_keeps_its_icon_when_renamed(db, web):
    user = login(web)
    repo.rename_category(user.id, cat_id(user, "Transport"), "Office")
    assert saved_icon(user, "Office") == "transport"


@pytest.mark.parametrize("name, icon", [
    ("Gym", "gym"), ("Petrol & CNG", "petrol"), ("Movies", "entertainment"), ("Groceries", "groceries"),
    ("दूध", "milk"), ("सब्ज़ी", "groceries"), ("My dog's food", "food"), ("Zumba", None), ("🎁", None),
])
def test_icon_guess(name, icon):
    from app.dashboard import icons

    assert icons.guess(name) == icon


@pytest.mark.parametrize("name, letter", [("zumba", "Z"), ("ज़ुम्बा", "ज़ु"), ("🎉 zumba", "Z"), ("🎁", "🎁"), ("3D prints", "3")])
def test_first_letter(name, letter):
    from app.dashboard import icons

    assert icons.letter(name) == letter


def test_icon_words_belong_to_one_icon():
    from app.dashboard import icons

    words = [w for _, ws in icons.ICONS.values() for w in ws.split()]
    assert len(words) == len(set(words))
    assert {n.lower() for n in repo.DEFAULT_CATEGORIES} <= set(icons.ICONS)


def test_category_shows_guessed_icon_or_letter(db, web):
    from app.dashboard import icons

    user = login(web)
    repo.add_category(user.id, "Gym")
    repo.add_category(user.id, "Zumba")
    html = web.get("/categories").text
    assert icons.DRAWINGS["gym"] in html and '<span class="k-letter " aria-hidden="true">Z</span>' in html


def test_change_icon(db, web):
    from app.dashboard import icons

    user = login(web)
    zumba = repo.add_category(user.id, "Zumba").id
    assert f'href="/categories/{zumba}/icon"' in web.get("/categories").text
    html = web.get(f"/categories/{zumba}/icon").text
    assert html.count('name="icon"') == len(icons.ICONS) + 1
    assert re.findall(r'value="(\w*)" aria-pressed="true"', html) == [""]  # automatic
    r = web.post(f"/categories/{zumba}/icon", data={"icon": "music"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/categories"
    assert saved_icon(user, "Zumba") == "music"
    assert re.findall(r'value="(\w*)" aria-pressed="true"', web.get(f"/categories/{zumba}/icon").text) == ["music"]
    web.post(f"/categories/{zumba}/icon", data={"icon": ""})
    assert saved_icon(user, "Zumba") is None


def test_change_icon_refused(db, web):
    user = login(web)
    food, other = cat_id(user, "Food"), cat_id(user, "Other")
    theirs = cat_id(repo.get_or_create_user("919800000000"), "Food")
    for cid in (other, theirs, 999999):
        assert web.get(f"/categories/{cid}/icon").status_code == 404
        assert web.post(f"/categories/{cid}/icon", data={"icon": "gym"}).status_code == 404
    for bad in ("nope", "other", "<b>"):
        assert web.post(f"/categories/{food}/icon", data={"icon": bad}).status_code == 404
    assert saved_icon(user, "Food") == "food" and saved_icon(user, "Other") == "other"
    web.cookies.clear()
    assert web.get(f"/categories/{food}/icon").status_code == 401
    assert web.post(f"/categories/{food}/icon", data={"icon": "gym"}).status_code == 401
    assert saved_icon(user, "Food") == "food"


def test_schema_upgrade_keeps_the_icons_people_chose(db, web):
    from app.core.db import connect
    from app.dashboard import icons
    from tests.conftest import apply_schema

    user = login(web)
    with connect() as conn:
        conn.execute("alter table categories drop column icon")
    apply_schema()
    assert saved_icon(user, "Other") == "other" and saved_icon(user, "Food") is None
    assert all(icons.guess(n) == n.lower() for n in repo.DEFAULT_CATEGORIES)  # so they look the same without one
    web.post(f"/categories/{cat_id(user, 'Food')}/icon", data={"icon": "milk"})
    apply_schema()
    assert saved_icon(user, "Food") == "milk" and saved_icon(user, "Rent") is None


def test_fonts_are_served_without_a_login_and_nothing_comes_from_other_sites(db, web):
    html = web.get("/").text  # logged out
    fonts = re.findall(r"url\(([^)]+)\)", html)
    assert len(fonts) == 3
    for url in fonts:
        assert url.startswith("/static/") and web.get(url).status_code == 200
    assert "https://" not in html and "http://" not in html


# --- light and dark ---


DARK_PAGE = "--bg:#12140e"
FOLLOWS_PHONE = "@media (prefers-color-scheme:dark){"


def test_theme_follows_the_phone_until_the_button_is_used(db, web):
    user = login(web)
    add(user, ("Food", 20, rules.today_ist(), "Chai"))
    html = web.get("/").text
    assert FOLLOWS_PHONE in html and DARK_PAGE in html and "color-scheme:light dark" in html
    assert "/theme" not in html and 'aria-label="Switch to dark mode"' in web.get("/categories").text

    r = web.post("/theme", data={"theme": "dark"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/categories"
    for page in ("/", "/entries", "/entries/new", "/categories"):
        html = web.get(page).text
        assert FOLLOWS_PHONE not in html and DARK_PAGE in html and "color-scheme:dark" in html

    web.post("/theme", data={"theme": "light"})
    html = web.get("/").text
    assert FOLLOWS_PHONE not in html and DARK_PAGE not in html and "color-scheme:light;" in html


def test_theme_odd_values_are_ignored(db, web):
    login(web)
    r = web.post("/theme", data={"theme": "}</style>"}, follow_redirects=False)
    assert r.status_code == 303 and "set-cookie" not in r.headers
    web.cookies.set("theme", "}</style>", domain="testserver")
    html = web.get("/").text
    assert FOLLOWS_PHONE in html and html.count("</style>") == 1


# --- entries: list, add, edit, delete ---

from tests.test_core import count  # noqa: E402


def cat_id(user, name: str) -> int:
    return next(c.id for c in repo.list_categories(user.id) if c.name == name)


def form(user, **overrides) -> dict:
    today = rules.today_ist()
    data = {"spent_on": today.isoformat(), "label": "Lunch", "amount": "250", "category_id": str(cat_id(user, "Food"))}
    data.update(overrides)
    return data


def test_entries_list_month_newest_first_with_source(db, web):
    user = login(web)
    first, last = months_back(1)
    ids = {c.name: c.id for c in repo.list_categories(user.id)}
    repo.add_expenses(user.id, [
        repo.NewExpense(ids["Food"], 2000, "Chai", first, "text", wa_message_id="w1"),
        repo.NewExpense(ids["Transport"], 23000, "Uber", last, "voice", wa_message_id="w2"),
    ])
    page = text(web.get(f"/entries?month={first:%Y-%m}").text)
    assert page.index("Uber") < page.index("Chai")
    assert "Voice" in page and "Chat" in page
    assert "2 entries · ₹250" in page


def test_entries_category_filter(db, web):
    user = login(web)
    today = rules.today_ist()
    add(user, ("Food", 20, today, "Chai"), ("Transport", 230, today, "Uber"))
    page = text(web.get(f"/entries?category={cat_id(user, 'Food')}").text)
    assert "Chai" in page and "Uber" not in page and "Food · 1 entry · ₹20" in page
    page = text(web.get("/entries?category=abc").text)  # a bad filter shows everything
    assert "Chai" in page and "Uber" in page


def test_entries_other_users_never_listed(db, web):
    user = login(web)
    other = repo.get_or_create_user("919800000000")
    add(other, ("Food", 999, rules.today_ist(), "NotMine"))
    page = text(web.get(f"/entries?category={cat_id(other, 'Food')}").text)
    assert "NotMine" not in page


def test_entries_filter_links_keep_the_month(db, web):
    user = login(web)
    first, _ = months_back(1)
    food = cat_id(user, "Food")
    html = web.get(f"/entries?month={first:%Y-%m}&category={food}").text
    assert f'href="/entries?month={first:%Y-%m}&amp;category={food}" aria-current="true"' in html
    assert html.count('aria-current="true"') == 1


def test_entries_are_grouped_by_day_with_totals(db, web):
    user = login(web)
    first, last = months_back(1)
    add(user, ("Food", 20, last, "Chai"), ("Food", 100, last, "Lunch"), ("Rent", 500, first, "Room"))
    page = text(web.get(f"/entries?month={first:%Y-%m}").text)
    assert f"{last:%a %-d %b} ₹120" in page and f"{first:%a %-d %b} ₹500" in page
    assert page.index("Lunch") < page.index("Chai") < page.index("Room")


def test_entries_add_page(db, web):
    assert web.get("/entries/new").status_code == 401
    user = login(web)
    html = web.get("/entries/new").text
    assert f'value="{rules.today_ist().isoformat()}"' in html and 'action="/entries"' in html
    assert html.count('type="radio"') == len(repo.list_categories(user.id)) and " checked" not in html


def test_entries_error_sits_on_its_field_and_choices_stay(db, web):
    user = login(web)
    rent = cat_id(user, "Rent")
    html = web.post("/entries", data=form(user, amount="abc", category_id=str(rent))).text
    assert "Nothing was saved" in html and html.count('aria-invalid="true"') == 1
    assert re.search(r'id="amount"[^>]*aria-describedby="amount-error"', html) and 'id="amount-error"' in html
    assert re.search(rf'value="{rent}" required checked', html)


def test_entries_empty_month(db, web):
    login(web)
    assert "Nothing logged" in text(web.get("/entries").text)


def test_entries_add(db, web):
    user = login(web)
    p_first, _ = months_back(1)
    r = web.post("/entries", data=form(user, spent_on=p_first.isoformat(), label=" Groceries ", amount="₹1,250.50"),
                 follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/entries?month={p_first:%Y-%m}"
    [e] = repo.list_expenses(user.id, f"{p_first:%Y-%m}")
    assert (e.label, e.amount_paise, e.category, e.spent_on, e.source) == ("Groceries", 125050, "Food", p_first, "dashboard")
    assert "Spent ₹1,250.50" in text(web.get(f"/?month={p_first:%Y-%m}").text)


@pytest.mark.parametrize("field, value, error", [
    ("amount", "abc", "Amount"), ("amount", "0", "Amount"), ("amount", "", "Amount"),
    ("amount", "99999999", "Amount"), ("amount", "nan", "Amount"),
    ("label", "", "What"), ("label", "x" * 101, "What"),
    ("spent_on", "", "date"), ("spent_on", "18-12-2026", "date"), ("spent_on", "2999-01-01", "date"),
    ("spent_on", "1999-12-31", "date"),
    ("category_id", "", "category"), ("category_id", "abc", "category"), ("category_id", "999999", "category"),
])
def test_entries_add_invalid_saves_nothing(db, web, field, value, error):
    user = login(web)
    r = web.post("/entries", data=form(user, **{field: value}))
    assert r.status_code == 400 and error in r.text
    assert count("expenses") == 0
    assert 'value="Lunch"' in r.text or field == "label"  # what you typed stays in the form


def test_entries_add_into_another_users_category_refused(db, web):
    user = login(web)
    other = repo.get_or_create_user("919800000000")
    r = web.post("/entries", data=form(user, category_id=str(cat_id(other, "Food"))))
    assert r.status_code == 400 and count("expenses") == 0


def test_entries_labels_are_escaped(db, web):
    user = login(web)
    web.post("/entries", data=form(user, label="<b>bold</b>"))
    html = web.get("/entries").text
    assert "<b>bold</b>" not in html and "&lt;b&gt;bold&lt;/b&gt;" in html


def test_entries_edit(db, web):
    user = login(web)
    p_first, _ = months_back(1)
    [e] = repo.add_expenses(user.id, [repo.NewExpense(cat_id(user, "Food"), 2000, "Chai", rules.today_ist(), "text")])
    page = web.get(f"/entries/{e.id}")
    assert page.status_code == 200 and 'value="Chai"' in page.text and 'value="20"' in page.text
    r = web.post(f"/entries/{e.id}", data=form(user, label="Taxi", amount="340", spent_on=p_first.isoformat(),
                                                category_id=str(cat_id(user, "Transport"))), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/entries?month={p_first:%Y-%m}"
    e2 = repo.get_expense(user.id, e.id)
    assert (e2.label, e2.amount_paise, e2.category, e2.spent_on, e2.source) == ("Taxi", 34000, "Transport", p_first, "text")


def test_entries_edit_invalid_changes_nothing(db, web):
    user = login(web)
    [e] = repo.add_expenses(user.id, [repo.NewExpense(cat_id(user, "Food"), 2000, "Chai", rules.today_ist(), "text")])
    r = web.post(f"/entries/{e.id}", data=form(user, amount="abc", label="Changed"))
    assert r.status_code == 400 and "Amount" in r.text and 'value="Changed"' in r.text
    assert repo.get_expense(user.id, e.id).label == "Chai"


def test_entries_delete(db, web):
    user = login(web)
    today = rules.today_ist()
    [e] = repo.add_expenses(user.id, [repo.NewExpense(cat_id(user, "Food"), 2000, "Chai", today, "text")])
    assert "confirm(" in web.get(f"/entries/{e.id}").text
    r = web.post(f"/entries/{e.id}/delete", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/entries?month={today:%Y-%m}"
    assert "Chai" not in text(web.get("/entries").text)
    assert "Nothing logged" in text(web.get("/").text)
    assert web.post(f"/entries/{e.id}/delete").status_code == 404
    assert web.get(f"/entries/{e.id}").status_code == 404


def test_entries_another_users_entry_is_404(db, web):
    login(web)
    other = repo.get_or_create_user("919800000000")
    [e] = repo.add_expenses(other.id, [repo.NewExpense(cat_id(other, "Food"), 2000, "Theirs", rules.today_ist(), "text")])
    assert web.get(f"/entries/{e.id}").status_code == 404
    assert web.post(f"/entries/{e.id}", data=form(other, label="Hacked")).status_code == 404
    assert web.post(f"/entries/{e.id}/delete").status_code == 404
    assert repo.get_expense(other.id, e.id).label == "Theirs"
    assert web.get("/entries/999999").status_code == 404


def test_entries_need_a_session(db, web):
    user = repo.get_or_create_user(OWNER)
    [e] = repo.add_expenses(user.id, [repo.NewExpense(cat_id(user, "Food"), 2000, "Chai", rules.today_ist(), "text")])
    assert web.get("/entries").status_code == 401
    assert web.get(f"/entries/{e.id}").status_code == 401
    assert web.post("/entries", data=form(user)).status_code == 401
    assert web.post(f"/entries/{e.id}", data=form(user, label="X")).status_code == 401
    assert web.post(f"/entries/{e.id}/delete").status_code == 401
    assert count("expenses") == 1 and repo.get_expense(user.id, e.id).label == "Chai"


# --- categories: add, rename, delete ---


def names(user) -> list[str]:
    return [c.name for c in repo.list_categories(user.id)]


def test_categories_list_with_this_months_spend(db, web):
    user = login(web)
    p_first, _ = months_back(1)
    add(user, ("Food", 300, rules.today_ist(), "a"), ("Food", 999, p_first, "old"))
    page = text(web.get("/categories").text)
    for name in names(user):
        assert name in page
    assert "Food ₹300" in page and "₹999" not in page


def test_categories_add(db, web):
    user = login(web)
    r = web.post("/categories", data={"name": "  Gym  "}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/categories"
    assert "Gym" in names(user)
    assert names(user)[-1] == "Other"  # Other stays last


@pytest.mark.parametrize("name, error", [("", "empty"), ("   ", "empty"), ("x" * 41, "at most 40"),
                                         ("food", "already have"), ("OTHER", "already have")])
def test_categories_add_invalid(db, web, name, error):
    user = login(web)
    before = names(user)
    r = web.post("/categories", data={"name": name})
    assert r.status_code == 400 and error in r.text
    assert names(user) == before


def test_categories_rename(db, web):
    user = login(web)
    food = cat_id(user, "Food")
    add(user, ("Food", 20, rules.today_ist(), "Chai"))
    r = web.post(f"/categories/{food}/rename", data={"name": "Khana"}, follow_redirects=False)
    assert r.status_code == 303
    assert "Khana" in names(user) and "Food" not in names(user)
    assert repo.list_expenses(user.id, f"{rules.today_ist():%Y-%m}")[0].category == "Khana"
    r = web.post(f"/categories/{food}/rename", data={"name": "transport"})
    assert r.status_code == 400 and "already have" in r.text and "Khana" in names(user)


def test_categories_rename_other_allowed(db, web):
    user = login(web)
    web.post(f"/categories/{cat_id(user, 'Other')}/rename", data={"name": "Misc"})
    assert names(user)[-1] == "Misc"


def test_categories_delete_moves_entries_to_other(db, web):
    user = login(web)
    food = cat_id(user, "Food")
    add(user, ("Food", 20, rules.today_ist(), "Chai"))
    assert "confirm(" in web.get("/categories").text
    r = web.post(f"/categories/{food}/delete", follow_redirects=False)
    assert r.status_code == 303
    assert "Food" not in names(user)
    assert repo.list_expenses(user.id, f"{rules.today_ist():%Y-%m}")[0].category == "Other"
    assert web.post(f"/categories/{food}/delete").status_code == 404


def test_categories_other_cannot_be_deleted(db, web):
    user = login(web)
    other = cat_id(user, "Other")
    html = web.get("/categories").text
    assert f'action="/categories/{other}/delete"' not in html
    r = web.post(f"/categories/{other}/delete")
    assert r.status_code == 400 and "Other" in names(user)


def test_categories_another_users_category_is_404(db, web):
    login(web)
    other_user = repo.get_or_create_user("919800000000")
    theirs = cat_id(other_user, "Food")
    assert web.post(f"/categories/{theirs}/rename", data={"name": "Hacked"}).status_code == 404
    assert web.post(f"/categories/{theirs}/delete").status_code == 404
    assert "Food" in names(other_user) and "Hacked" not in names(other_user)
    assert web.post("/categories/999999/rename", data={"name": "X"}).status_code == 404


def test_categories_need_a_session(db, web):
    user = repo.get_or_create_user(OWNER)
    food = cat_id(user, "Food")
    before = names(user)
    assert web.get("/categories").status_code == 401
    assert web.post("/categories", data={"name": "Gym"}).status_code == 401
    assert web.post(f"/categories/{food}/rename", data={"name": "X"}).status_code == 401
    assert web.post(f"/categories/{food}/delete").status_code == 401
    assert names(user) == before


def test_categories_tricky_names_are_escaped(db, web):
    user = login(web)
    nasty = """Bob's "x" </script><b>"""
    repo.add_category(user.id, nasty)
    html = web.get("/categories").text
    assert "<b>" not in html and html.count("</script>") == 1  # the page's own
    cid = cat_id(user, nasty)
    start = html.index(f'action="/categories/{cid}/delete"')
    attr = html[start:html.index(">", start)]
    assert "onsubmit='return confirm(\"Delete Bob\\u0027s \\\"x\\\" \\u003c/script\\u003e\\u003cb\\u003e? Its expenses move to Other.\")'" in attr


@pytest.mark.parametrize("odd", ["²", "١٢", "-1", "1.5", "99999999999999999999"])
def test_entries_odd_category_filter_shows_everything(db, web, odd):
    user = login(web)
    add(user, ("Food", 20, rules.today_ist(), "Chai"))
    r = web.get(f"/entries?category={odd}")
    assert r.status_code == 200 and "Chai" in text(r.text)


def test_fonts_are_kept_by_the_browser(web):
    r = web.get("/static/google-sans-flex-latin.woff2")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=31536000, immutable"
