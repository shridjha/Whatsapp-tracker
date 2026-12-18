from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation

from app.core import rules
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
