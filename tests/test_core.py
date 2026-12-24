import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation

from app.core import repo, rules
from app.core.db import transaction
from tests.conftest import apply_schema


def count(table: str) -> int:
    with transaction() as cur:
        return cur.execute(f"select count(*) from {table}").fetchone()[0]


def new_user(cur, phone: str) -> int:
    return cur.execute("insert into users (phone) values (%s) returning id", (phone,)).fetchone()[0]


def new_category(cur, user_id: int, name: str, is_other: bool = False) -> int:
    return cur.execute(
        "insert into categories (user_id, name, is_other) values (%s, %s, %s) returning id",
        (user_id, name, is_other),
    ).fetchone()[0]


def new_expense(cur, user_id: int, category_id: int, paise: int = 100) -> None:
    cur.execute(
        "insert into expenses (user_id, category_id, amount_paise, label, spent_on, source)"
        " values (%s, %s, %s, 'x', current_date, 'text')",
        (user_id, category_id, paise),
    )


def test_schema_applies_twice(db):
    apply_schema()
    apply_schema()


def test_transaction_rolls_back_on_error(db):
    with pytest.raises(RuntimeError):
        with transaction() as cur:
            new_user(cur, "911111111111")
            raise RuntimeError("boom")
    assert count("users") == 0


def test_transaction_commits(db):
    with transaction() as cur:
        new_user(cur, "911111111111")
    assert count("users") == 1


def test_category_name_unique_per_user_case_insensitive(db):
    with transaction() as cur:
        a, b = new_user(cur, "91a"), new_user(cur, "91b")
        new_category(cur, a, "Food")
        new_category(cur, b, "Food")  # other user may reuse the name
    with pytest.raises(UniqueViolation), transaction() as cur:
        new_category(cur, a, "food")


def test_deleted_category_name_can_be_reused(db):
    with transaction() as cur:
        a = new_user(cur, "91a")
        cid = new_category(cur, a, "Food")
        cur.execute("update categories set deleted_at = now() where id = %s", (cid,))
        new_category(cur, a, "Food")


def test_one_other_per_user(db):
    with transaction() as cur:
        a = new_user(cur, "91a")
        new_category(cur, a, "Other", is_other=True)
    with pytest.raises(UniqueViolation), transaction() as cur:
        new_category(cur, a, "Misc", is_other=True)


def test_amount_must_be_positive(db):
    with transaction() as cur:
        a = new_user(cur, "91a")
        cid = new_category(cur, a, "Food")
    with pytest.raises(CheckViolation), transaction() as cur:
        new_expense(cur, a, cid, paise=0)


def test_expense_cannot_use_another_users_category(db):
    with transaction() as cur:
        a, b = new_user(cur, "91a"), new_user(cur, "91b")
        b_cat = new_category(cur, b, "Food")
    with pytest.raises(ForeignKeyViolation), transaction() as cur:
        new_expense(cur, a, b_cat)


def test_tables_hidden_from_supabase_api(db):
    with transaction() as cur:
        rows = cur.execute(
            "select relname from pg_class where relnamespace = 'public'::regnamespace"
            " and relkind = 'r' and not relrowsecurity"
        ).fetchall()
    assert rows == []


# --- rules: money and dates (no database) ---


@pytest.mark.parametrize(
    "rupees, paise",
    [
        ("230", 23000),
        ("1.5", 150),
        ("0.005", 1),  # rounds half up to the nearest paisa
        (Decimal("99.99"), 9999),
        (450, 45000),
        (" ₹1,23,456 ", 12345600),  # Indian grouping and the rupee sign are allowed
        ("1000000", 100000000),  # the cap itself is allowed
    ],
)
def test_rules_to_paise(rupees, paise):
    assert rules.to_paise(rupees) == paise


# "0.004" rounds to 0 paise, so it is rejected like "0"
@pytest.mark.parametrize("bad", ["0", "-5", "0.004", "1000001", "abc", "", "NaN", "Infinity", True])
def test_rules_to_paise_rejects(bad):
    with pytest.raises(ValueError):
        rules.to_paise(bad)


def test_rules_to_paise_refuses_float():
    with pytest.raises(TypeError):
        rules.to_paise(1.5)


def test_rules_today_ist_crosses_midnight_before_utc():
    assert rules.today_ist(datetime(2026, 12, 31, 23, 30, tzinfo=UTC)) == date(2027, 1, 1)
    assert rules.today_ist(datetime(2026, 12, 31, 18, 29, tzinfo=UTC)) == date(2026, 12, 31)


def test_rules_month_start():
    assert rules.month_start(date(2026, 2, 17)) == date(2026, 2, 1)


@pytest.mark.parametrize(
    "month, first, last",
    [
        ("2026-02", date(2026, 2, 1), date(2026, 2, 28)),
        ("2028-02", date(2028, 2, 1), date(2028, 2, 29)),
        ("2026-12", date(2026, 12, 1), date(2026, 12, 31)),
    ],
)
def test_rules_month_range(month, first, last):
    assert rules.month_range(month) == (first, last)


@pytest.mark.parametrize("bad", ["2026-13", "2026-2", "26-02", "abc"])
def test_rules_month_range_rejects(bad):
    with pytest.raises(ValueError):
        rules.month_range(bad)


# --- users, allow-list, categories ---

DEFAULTS = ["Food", "Groceries", "Transport", "Rent", "Shopping", "Bills", "Entertainment", "Health", "Other"]


def names(user_id: int) -> list[str]:
    return [c.name for c in repo.list_categories(user_id)]


def test_user_created_with_default_categories(db):
    user = repo.get_or_create_user("919812345678")
    cats = repo.list_categories(user.id)
    assert [c.name for c in cats] == DEFAULTS
    assert [c.name for c in cats if c.is_other] == ["Other"]


def test_user_get_twice_returns_same_user_without_duplicates(db):
    first = repo.get_or_create_user("919812345678")
    again = repo.get_or_create_user("919812345678")
    assert again.id == first.id
    assert names(first.id) == DEFAULTS


def test_user_is_allowed_ignores_formatting(monkeypatch):
    monkeypatch.setenv("ALLOWED_NUMBERS", "+91 98123-45678, 15550001111")
    assert repo.is_allowed("919812345678")
    assert repo.is_allowed("15550001111")
    assert not repo.is_allowed("919800000000")
    assert not repo.is_allowed("")


def test_user_nobody_allowed_when_list_empty(monkeypatch):
    monkeypatch.setenv("ALLOWED_NUMBERS", "")
    assert not repo.is_allowed("919812345678")


def test_categories_add_and_rename_trim_names(db):
    uid = repo.get_or_create_user("91a").id
    cat = repo.add_category(uid, "  Chai Sutta ")
    assert cat.name == "Chai Sutta"
    assert repo.rename_category(uid, cat.id, " Tea ").name == "Tea"
    assert "Tea" in names(uid)


@pytest.mark.parametrize("bad", ["", "   ", "food", " FOOD "])
def test_categories_add_refuses_empty_or_duplicate(db, bad):
    uid = repo.get_or_create_user("91a").id
    with pytest.raises(ValueError):
        repo.add_category(uid, bad)


def test_categories_rename_refuses_duplicate(db):
    uid = repo.get_or_create_user("91a").id
    rent = next(c for c in repo.list_categories(uid) if c.name == "Rent")
    with pytest.raises(ValueError):
        repo.rename_category(uid, rent.id, "food")
    repo.rename_category(uid, rent.id, "rent")  # changing only the case is fine


def test_categories_delete_moves_expenses_to_other(db):
    uid = repo.get_or_create_user("91a").id
    cats = {c.name: c.id for c in repo.list_categories(uid)}
    with transaction() as cur:
        new_expense(cur, uid, cats["Food"])
        new_expense(cur, uid, cats["Food"])
    repo.delete_category(uid, cats["Food"])
    assert "Food" not in names(uid)
    with transaction() as cur:
        moved = cur.execute(
            "select count(*) from expenses where user_id = %s and category_id = %s", (uid, cats["Other"])
        ).fetchone()[0]
    assert moved == 2
    repo.add_category(uid, "Food")  # the name is free again


def test_categories_cannot_delete_other(db):
    uid = repo.get_or_create_user("91a").id
    other = next(c for c in repo.list_categories(uid) if c.is_other)
    with pytest.raises(ValueError):
        repo.delete_category(uid, other.id)
    assert "Other" in names(uid)


def test_categories_of_another_user_are_not_found(db):
    a = repo.get_or_create_user("91a").id
    b = repo.get_or_create_user("91b").id
    b_food = next(c for c in repo.list_categories(b) if c.name == "Food")
    with pytest.raises(repo.NotFound):
        repo.rename_category(a, b_food.id, "Mine")
    with pytest.raises(repo.NotFound):
        repo.delete_category(a, b_food.id)
    assert "Food" in names(b)


def test_categories_deleted_one_is_not_found(db):
    uid = repo.get_or_create_user("91a").id
    food = next(c for c in repo.list_categories(uid) if c.name == "Food")
    repo.delete_category(uid, food.id)
    with pytest.raises(repo.NotFound):
        repo.rename_category(uid, food.id, "Food 2")
    with pytest.raises(repo.NotFound):
        repo.delete_category(uid, food.id)


# --- expenses and correction batches ---


def cat_ids(user_id: int) -> dict[str, int]:
    return {c.name: c.id for c in repo.list_categories(user_id)}


def item(category_id: int, paise: int = 23000, label: str = "Uber", day: date = date(2026, 12, 17), **kw):
    return repo.NewExpense(category_id, paise, label, day, kw.pop("source", "text"), **kw)


def test_expense_add_saves_all_fields(db):
    uid = repo.get_or_create_user("91a").id
    c = cat_ids(uid)
    saved = repo.add_expenses(
        uid,
        [
            item(c["Transport"], 23000, "Uber", raw_message="uber 230, chai 20", wa_message_id="wamid.1"),
            item(c["Food"], 2000, " Chai ", raw_message="uber 230, chai 20", wa_message_id="wamid.1"),
        ],
    )
    assert [(e.label, e.amount_paise, e.category) for e in saved] == [("Uber", 23000, "Transport"), ("Chai", 2000, "Food")]
    voice = repo.add_expenses(uid, [item(c["Groceries"], source="voice", transcript="kal 450 ka grocery")])[0]
    assert (voice.source, voice.transcript, voice.spent_on) == ("voice", "kal 450 ka grocery", date(2026, 12, 17))


def test_expense_add_with_one_bad_item_saves_none(db):
    a = repo.get_or_create_user("91a").id
    b = repo.get_or_create_user("91b").id
    with pytest.raises(repo.NotFound):
        repo.add_expenses(a, [item(cat_ids(a)["Food"]), item(cat_ids(b)["Food"])])
    assert count("expenses") == 0


def test_expense_add_into_deleted_category_refused(db):
    uid = repo.get_or_create_user("91a").id
    food = cat_ids(uid)["Food"]
    repo.delete_category(uid, food)
    with pytest.raises(repo.NotFound):
        repo.add_expenses(uid, [item(food)])


@pytest.mark.parametrize("label", ["", "   ", "x" * 101])
def test_expense_label_must_be_sensible(db, label):
    uid = repo.get_or_create_user("91a").id
    with pytest.raises(ValueError):
        repo.add_expenses(uid, [item(cat_ids(uid)["Food"], label=label)])


def test_expense_update_changes_only_given_fields(db):
    uid = repo.get_or_create_user("91a").id
    c = cat_ids(uid)
    e = repo.add_expenses(uid, [item(c["Food"], 23000, "Uber")])[0]
    fixed = repo.update_expense(uid, e.id, amount_paise=34000, category_id=c["Transport"])
    assert (fixed.amount_paise, fixed.category, fixed.label, fixed.spent_on) == (34000, "Transport", "Uber", e.spent_on)
    assert repo.update_expense(uid, e.id, label="Ola", spent_on=date(2026, 12, 1)).label == "Ola"


def test_expense_update_refuses_other_users_rows(db):
    a = repo.get_or_create_user("91a").id
    b = repo.get_or_create_user("91b").id
    mine = repo.add_expenses(a, [item(cat_ids(a)["Food"])])[0]
    theirs = repo.add_expenses(b, [item(cat_ids(b)["Food"])])[0]
    with pytest.raises(repo.NotFound):
        repo.update_expense(a, theirs.id, amount_paise=1)
    with pytest.raises(repo.NotFound):
        repo.update_expense(a, mine.id, category_id=cat_ids(b)["Transport"])
    deleted = cat_ids(a)["Rent"]
    repo.delete_category(a, deleted)
    with pytest.raises(repo.NotFound):
        repo.update_expense(a, mine.id, category_id=deleted)
    assert repo.list_expenses(b, "2026-12")[0].amount_paise == theirs.amount_paise
    assert repo.list_expenses(a, "2026-12")[0].category == "Food"


def test_expense_delete_is_soft_and_once(db):
    a = repo.get_or_create_user("91a").id
    b = repo.get_or_create_user("91b").id
    e = repo.add_expenses(a, [item(cat_ids(a)["Food"])])[0]
    with pytest.raises(repo.NotFound):
        repo.delete_expense(b, e.id)
    repo.delete_expense(a, e.id)
    assert repo.list_expenses(a, "2026-12") == []
    assert count("expenses") == 1  # still stored
    with pytest.raises(repo.NotFound):
        repo.delete_expense(a, e.id)
    with pytest.raises(repo.NotFound):
        repo.update_expense(a, e.id, label="back")


def test_expense_list_filters_month_and_category_newest_first(db):
    uid = repo.get_or_create_user("91a").id
    c = cat_ids(uid)
    repo.add_expenses(
        uid,
        [
            item(c["Food"], label="Dec 1", day=date(2026, 12, 1)),
            item(c["Food"], label="Dec 31", day=date(2026, 12, 31)),
            item(c["Transport"], label="Dec 15", day=date(2026, 12, 15)),
            item(c["Food"], label="Nov 30", day=date(2026, 11, 30)),
            item(c["Food"], label="Jan 1", day=date(2027, 1, 1)),
        ],
    )
    assert [e.label for e in repo.list_expenses(uid, "2026-12")] == ["Dec 31", "Dec 15", "Dec 1"]
    assert [e.label for e in repo.list_expenses(uid, "2026-12", c["Food"])] == ["Dec 31", "Dec 1"]


def test_batch_found_by_reply_id(db):
    a = repo.get_or_create_user("91a").id
    b = repo.get_or_create_user("91b").id
    c = cat_ids(a)
    repo.add_expenses(a, [item(c["Food"], label="Chai", wa_message_id="in.1"), item(c["Transport"], wa_message_id="in.1")])
    repo.add_expenses(a, [item(c["Food"], label="Later", wa_message_id="in.2")])
    repo.set_reply_id(a, "in.1", "out.1")
    assert [e.label for e in repo.batch_by_reply(a, "out.1")] == ["Chai", "Uber"]
    assert repo.batch_by_reply(b, "out.1") == []  # another user's reply id finds nothing
    assert repo.batch_by_reply(a, "out.unknown") == []


def test_batch_latest_is_newest_live_whatsapp_batch(db):
    uid = repo.get_or_create_user("91a").id
    c = cat_ids(uid)
    assert repo.latest_batch(uid) == []
    repo.add_expenses(uid, [item(c["Food"], label="Old", wa_message_id="in.1")])
    newest = repo.add_expenses(
        uid, [item(c["Food"], label="Chai", wa_message_id="in.2"), item(c["Food"], label="Samosa", wa_message_id="in.2")]
    )
    repo.add_expenses(uid, [item(c["Food"], label="Typed on dashboard", source="dashboard")])
    assert [e.label for e in repo.latest_batch(uid)] == ["Chai", "Samosa"]
    repo.delete_expense(uid, newest[0].id)
    assert [e.label for e in repo.latest_batch(uid)] == ["Samosa"]
    repo.delete_expense(uid, newest[1].id)
    assert [e.label for e in repo.latest_batch(uid)] == ["Old"]


# --- totals ---


@pytest.mark.parametrize(
    "day, monday",
    [(date(2026, 12, 17), date(2026, 12, 14)), (date(2026, 12, 20), date(2026, 12, 14)), (date(2026, 12, 14), date(2026, 12, 14)), (date(2027, 1, 2), date(2026, 12, 28))],
)
def test_rules_week_start_is_monday(day, monday):
    assert rules.week_start(day) == monday


def seed_month(user_id: int, other_user_id: int) -> dict[str, int]:
    c = cat_ids(user_id)
    repo.add_expenses(
        user_id,
        [
            item(c["Food"], 10000, day=date(2026, 12, 1)),
            item(c["Food"], 5050, day=date(2026, 12, 31)),
            item(c["Transport"], 23000, day=date(2026, 12, 1)),
            item(c["Food"], 99900, day=date(2026, 11, 30)),  # other month
            item(c["Food"], 88800, day=date(2027, 1, 1)),  # other month
        ],
    )
    gone = repo.add_expenses(user_id, [item(c["Rent"], 1500000, day=date(2026, 12, 5))])[0]
    repo.delete_expense(user_id, gone.id)
    repo.add_expenses(other_user_id, [item(cat_ids(other_user_id)["Food"], 77700, day=date(2026, 12, 2))])
    return c


def test_total_spend_over_inclusive_range(db):
    a = repo.get_or_create_user("91a").id
    b = repo.get_or_create_user("91b").id
    c = seed_month(a, b)
    assert repo.spend_total(a, date(2026, 12, 1), date(2026, 12, 31)) == 38050
    assert repo.spend_total(a, date(2026, 12, 1), date(2026, 12, 31), c["Food"]) == 15050
    assert repo.spend_total(a, date(2026, 12, 1), date(2026, 12, 1)) == 33000
    assert repo.spend_total(a, date(2026, 12, 2), date(2026, 12, 30)) == 0  # deleted Rent excluded


def test_month_summary_totals_categories_and_days(db):
    a = repo.get_or_create_user("91a").id
    b = repo.get_or_create_user("91b").id
    seed_month(a, b)
    s = repo.month_summary(a, "2026-12")
    assert s.total == 38050
    assert [(t.name, t.paise) for t in s.categories] == [("Transport", 23000), ("Food", 15050)]
    assert len(s.days) == 31
    assert s.days[0] == (date(2026, 12, 1), 33000)
    assert s.days[4] == (date(2026, 12, 5), 0)
    assert s.days[30] == (date(2026, 12, 31), 5050)


def test_month_summary_splits_each_day_by_category_biggest_first(db):
    a = repo.get_or_create_user("911111111111").id
    ids = {c.name: c.id for c in repo.list_categories(a)}
    day = date(2026, 12, 5)
    repo.add_expenses(a, [repo.NewExpense(ids[c], paise, "x", d, "text") for c, paise, d in
                          [("Food", 600, day), ("Rent", 1000, day), ("Food", 600, day), ("Food", 50, date(2026, 12, 6))]])
    s = repo.month_summary(a, "2026-12")
    assert s.day_categories == {day: [(ids["Food"], 1200), (ids["Rent"], 1000)], date(2026, 12, 6): [(ids["Food"], 50)]}
    assert dict(s.days)[day] == 2200 and len(s.days) == 31


def test_month_summary_empty_month(db):
    a = repo.get_or_create_user("91a").id
    s = repo.month_summary(a, "2028-02")
    assert (s.total, s.categories, len(s.days)) == (0, [], 29)


# --- dedupe and login tokens ---


def test_processed_message_only_once(db):
    uid = repo.get_or_create_user("91a").id
    assert repo.mark_processed("wamid.1", uid) is True
    assert repo.mark_processed("wamid.1", uid) is False
    assert repo.mark_processed("wamid.2", uid) is True


def test_token_stores_only_its_hash(db):
    uid = repo.get_or_create_user("91a").id
    raw = repo.create_login_token(uid)
    assert len(raw) >= 43  # 32 random bytes, base64url
    with transaction() as cur:
        stored = cur.execute("select token_hash from login_tokens").fetchall()
    assert stored == [(hashlib.sha256(raw.encode()).hexdigest(),)]
    assert repo.create_login_token(uid) != raw


def test_token_redeems_once(db):
    uid = repo.get_or_create_user("91a").id
    raw = repo.create_login_token(uid)
    assert repo.redeem_login_token(raw) == uid
    assert repo.redeem_login_token(raw) is None
    assert repo.redeem_login_token("made-up") is None
    assert repo.redeem_login_token("") is None


def test_token_expires_after_15_minutes(db):
    uid = repo.get_or_create_user("91a").id
    raw = repo.create_login_token(uid)
    with transaction() as cur:
        minutes = cur.execute("select extract(epoch from expires_at - now()) / 60 from login_tokens").fetchone()[0]
        assert 14 < minutes <= 15
        cur.execute("update login_tokens set expires_at = now() - interval '1 second'")
    assert repo.redeem_login_token(raw) is None


@pytest.mark.parametrize(
    "paise, text",
    [(2000, "₹20"), (15050, "₹150.50"), (5, "₹0.05"), (100000, "₹1,000"), (12345600, "₹1,23,456"), (100000000, "₹10,00,000"), (0, "₹0")],
)
def test_rules_format_inr(paise, text):
    assert rules.format_inr(paise) == text


def test_get_expense_own_live_only(db):
    from datetime import date

    me, other = repo.get_or_create_user("911111111111"), repo.get_or_create_user("922222222222")
    food = next(c for c in repo.list_categories(me.id) if c.name == "Food")
    [e] = repo.add_expenses(me.id, [repo.NewExpense(food.id, 2000, "Chai", date(2026, 12, 1), "dashboard")])
    assert repo.get_expense(me.id, e.id) == e
    with pytest.raises(repo.NotFound):
        repo.get_expense(other.id, e.id)
    repo.delete_expense(me.id, e.id)
    with pytest.raises(repo.NotFound):
        repo.get_expense(me.id, e.id)
    with pytest.raises(repo.NotFound):
        repo.get_expense(me.id, 999999)


def test_totals_are_ints_and_format_with_paise(db):
    # Postgres sums bigint as numeric; totals must come back as int so format_inr can show paise.
    from datetime import date

    me = repo.get_or_create_user("911111111111")
    food = next(c for c in repo.list_categories(me.id) if c.name == "Food")
    repo.add_expenses(me.id, [repo.NewExpense(food.id, 15050, "Chai", date(2026, 12, 1), "text")])
    total = repo.spend_total(me.id, date(2026, 12, 1), date(2026, 12, 31))
    summary = repo.month_summary(me.id, "2026-12")
    assert type(total) is int and type(summary.total) is int and type(summary.categories[0].paise) is int
    assert type(summary.days[0][1]) is int
    assert rules.format_inr(total) == rules.format_inr(summary.total) == "₹150.50"


# --- connection pool ---


def test_pool_reuses_a_connection_and_replaces_a_dropped_one(db):
    from app.core.db import pool, transaction

    pool.open(wait=True)  # else the first request may open a second connection while the first is on its way

    def server_side_id():
        with pool.connection() as conn:
            return conn.info.backend_pid

    first = server_side_id()
    assert server_side_id() == first
    with transaction() as cur:  # the tests' own connection: Supabase or the network drops the pool's one
        cur.execute("select pg_terminate_backend(%s)", (first,))
    assert server_side_id() != first
