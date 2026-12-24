"""Every database query. Each function that touches a user's rows takes user_id first."""
import hashlib
import os
import secrets
import re
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import class_row

from app.core import rules
from app.core.db import transaction

DEFAULT_CATEGORIES = ["Food", "Groceries", "Transport", "Rent", "Shopping", "Bills", "Entertainment", "Health"]
OTHER = "Other"
MAX_NAME = 40
MAX_LABEL = 100


class NotFound(LookupError):
    """The row does not exist, is deleted, or belongs to another user."""


@dataclass
class User:
    id: int
    phone: str


@dataclass
class Category:
    id: int
    name: str
    is_other: bool
    icon: str | None = None  # None: the dashboard picks one from the name


@dataclass
class NewExpense:
    category_id: int
    amount_paise: int
    label: str
    spent_on: date
    source: str  # text, voice or dashboard
    raw_message: str | None = None
    transcript: str | None = None
    wa_message_id: str | None = None  # the user's WhatsApp message; same id = same batch


@dataclass
class Expense:
    id: int
    category_id: int
    category: str
    amount_paise: int
    label: str
    spent_on: date
    source: str
    raw_message: str | None
    transcript: str | None
    wa_message_id: str | None
    reply_wa_id: str | None


@dataclass
class CategoryTotal:
    category_id: int
    name: str
    paise: int
    icon: str | None = None


@dataclass
class MonthSummary:
    month: str
    total: int
    categories: list[CategoryTotal]  # only categories with spend, biggest first
    days: list[tuple[date, int]]  # every day of the month, 0 when nothing was spent
    day_categories: dict[date, list[tuple[int, int]]]  # (category id, paise), biggest first; only days with spend


# --- users ---


def _digits(phone: str) -> str:
    return re.sub(r"\D", "", phone)


def is_allowed(phone: str) -> bool:
    allowed = {_digits(p) for p in os.environ.get("ALLOWED_NUMBERS", "").split(",")} - {""}
    return _digits(phone) in allowed


def owner_phone() -> str:
    """The first allowed number, written as WhatsApp sends it."""
    return _digits(os.environ.get("ALLOWED_NUMBERS", "").split(",")[0])


def get_or_create_user(phone: str) -> User:
    with transaction() as cur:
        row = cur.execute(
            "insert into users (phone) values (%s) on conflict (phone) do nothing returning id", (phone,)
        ).fetchone()
        if row:
            cur.executemany(
                "insert into categories (user_id, name, is_other, icon) values (%s, %s, %s, %s)",
                [(row[0], name, False, name.lower()) for name in DEFAULT_CATEGORIES]
                + [(row[0], OTHER, True, OTHER.lower())],
            )
            return User(row[0], phone)
        cur.row_factory = class_row(User)
        return cur.execute("select id, phone from users where phone = %s", (phone,)).fetchone()


# --- categories ---

_CATEGORY = "id, name, is_other, icon"


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("Category name can't be empty")
    if len(name) > MAX_NAME:
        raise ValueError(f"Category name can be at most {MAX_NAME} characters")
    return name


def list_categories(user_id: int) -> list[Category]:
    with transaction() as cur:
        cur.row_factory = class_row(Category)
        return cur.execute(
            f"select {_CATEGORY} from categories where user_id = %s and deleted_at is null order by is_other, id",
            (user_id,),
        ).fetchall()


def add_category(user_id: int, name: str) -> Category:
    name = _clean_name(name)
    try:
        with transaction() as cur:
            cur.row_factory = class_row(Category)
            return cur.execute(
                f"insert into categories (user_id, name) values (%s, %s) returning {_CATEGORY}",
                (user_id, name),
            ).fetchone()
    except UniqueViolation:
        raise ValueError(f"You already have a category called {name}") from None


def rename_category(user_id: int, category_id: int, name: str) -> Category:
    name = _clean_name(name)
    try:
        with transaction() as cur:
            cur.row_factory = class_row(Category)
            cat = cur.execute(
                "update categories set name = %s"
                f" where id = %s and user_id = %s and deleted_at is null returning {_CATEGORY}",
                (name, category_id, user_id),
            ).fetchone()
    except UniqueViolation:
        raise ValueError(f"You already have a category called {name}") from None
    if cat is None:
        raise NotFound(category_id)
    return cat


def set_category_icon(user_id: int, category_id: int, icon: str | None) -> None:
    """None goes back to picking from the name."""
    with transaction() as cur:
        cur.execute(
            "update categories set icon = %s"
            " where id = %s and user_id = %s and deleted_at is null and not is_other",
            (icon, category_id, user_id),
        )
        if cur.rowcount == 0:
            raise NotFound(category_id)


def delete_category(user_id: int, category_id: int) -> None:
    """Soft-delete a category and move its expenses to the user's Other."""
    with transaction() as cur:
        row = cur.execute(
            "select is_other from categories where id = %s and user_id = %s and deleted_at is null",
            (category_id, user_id),
        ).fetchone()
        if row is None:
            raise NotFound(category_id)
        if row[0]:
            raise ValueError("Other can't be deleted")
        cur.execute(
            "update expenses set category_id = (select id from categories where user_id = %s and is_other),"
            " updated_at = now() where user_id = %s and category_id = %s",
            (user_id, user_id, category_id),
        )
        cur.execute(
            "update categories set deleted_at = now() where id = %s and user_id = %s", (category_id, user_id)
        )


# --- expenses ---

_SELECT_EXPENSES = """
    select e.id, e.category_id, c.name as category, e.amount_paise, e.label, e.spent_on, e.source,
           e.raw_message, e.transcript, e.wa_message_id, e.reply_wa_id
    from expenses e join categories c on c.id = e.category_id
    where e.user_id = %s and e.deleted_at is null
"""


def _expenses(cur, user_id: int, where: str, params: tuple = (), order: str = "e.id") -> list[Expense]:
    # `where` and `order` are always constants from this file, never user input.
    cur.row_factory = class_row(Expense)
    return cur.execute(f"{_SELECT_EXPENSES} and {where} order by {order}", (user_id, *params)).fetchall()


def _clean_label(label: str) -> str:
    label = label.strip()
    if not label or len(label) > MAX_LABEL:
        raise ValueError(f"Label must be 1 to {MAX_LABEL} characters")
    return label


def _check_category(cur, user_id: int, category_id: int) -> None:
    if not cur.execute(
        "select 1 from categories where id = %s and user_id = %s and deleted_at is null", (category_id, user_id)
    ).fetchone():
        raise NotFound(category_id)


def add_expenses(user_id: int, items: list[NewExpense]) -> list[Expense]:
    """Save all items or none."""
    labels = [_clean_label(i.label) for i in items]
    with transaction() as cur:
        ids = []
        for i, label in zip(items, labels):
            _check_category(cur, user_id, i.category_id)
            ids.append(
                cur.execute(
                    "insert into expenses (user_id, category_id, amount_paise, label, spent_on, source,"
                    " raw_message, transcript, wa_message_id) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    " returning id",
                    (user_id, i.category_id, i.amount_paise, label, i.spent_on, i.source,
                     i.raw_message, i.transcript, i.wa_message_id),
                ).fetchone()[0]
            )
        return _expenses(cur, user_id, "e.id = any(%s)", (ids,))


def get_expense(user_id: int, expense_id: int) -> Expense:
    """One live expense of this user; NotFound otherwise."""
    with transaction() as cur:
        rows = _expenses(cur, user_id, "e.id = %s", (expense_id,))
    if not rows:
        raise NotFound(expense_id)
    return rows[0]


def update_expense(
    user_id: int,
    expense_id: int,
    *,
    amount_paise: int | None = None,
    label: str | None = None,
    category_id: int | None = None,
    spent_on: date | None = None,
) -> Expense:
    """Change only the fields given."""
    label = None if label is None else _clean_label(label)
    with transaction() as cur:
        if category_id is not None:
            _check_category(cur, user_id, category_id)
        row = cur.execute(
            "update expenses set amount_paise = coalesce(%s, amount_paise), label = coalesce(%s, label),"
            " category_id = coalesce(%s, category_id), spent_on = coalesce(%s, spent_on), updated_at = now()"
            " where id = %s and user_id = %s and deleted_at is null returning id",
            (amount_paise, label, category_id, spent_on, expense_id, user_id),
        ).fetchone()
        if row is None:
            raise NotFound(expense_id)
        return _expenses(cur, user_id, "e.id = %s", (expense_id,))[0]


def delete_expense(user_id: int, expense_id: int) -> None:
    with transaction() as cur:
        cur.execute(
            "update expenses set deleted_at = now() where id = %s and user_id = %s and deleted_at is null",
            (expense_id, user_id),
        )
        if cur.rowcount == 0:
            raise NotFound(expense_id)


def list_expenses(user_id: int, month: str, category_id: int | None = None) -> list[Expense]:
    """A month's live expenses ('2026-12'), newest date first."""
    first, last = rules.month_range(month)
    with transaction() as cur:
        return _expenses(
            cur,
            user_id,
            "e.spent_on between %s and %s and (%s::bigint is null or e.category_id = %s)",
            (first, last, category_id, category_id),
            order="e.spent_on desc, e.id desc",
        )


def whatsapp_batch_count(user_id: int) -> int:
    """How many WhatsApp messages have logged expenses for this user, deleted ones included."""
    with transaction() as cur:
        return cur.execute(
            "select count(distinct wa_message_id) from expenses"
            " where user_id = %s and source <> 'dashboard' and wa_message_id is not null",
            (user_id,),
        ).fetchone()[0]


# --- correction batches ---


def set_reply_id(user_id: int, wa_message_id: str, reply_wa_id: str) -> None:
    """Remember the bot's confirmation id on the batch it confirms."""
    with transaction() as cur:
        cur.execute(
            "update expenses set reply_wa_id = %s where user_id = %s and wa_message_id = %s",
            (reply_wa_id, user_id, wa_message_id),
        )


def batch_by_reply(user_id: int, reply_wa_id: str) -> list[Expense]:
    with transaction() as cur:
        return _expenses(cur, user_id, "e.reply_wa_id = %s", (reply_wa_id,))


def latest_batch(user_id: int) -> list[Expense]:
    """Live expenses of the user's newest WhatsApp message that still has any."""
    with transaction() as cur:
        return _expenses(
            cur,
            user_id,
            "e.wa_message_id = (select wa_message_id from expenses where user_id = %s and deleted_at is null"
            " and source <> 'dashboard' and wa_message_id is not null order by created_at desc, id desc limit 1)",
            (user_id,),
        )


# --- totals ---


def spend_total(user_id: int, start: date, end: date, category_id: int | None = None) -> int:
    """Paise spent from start to end, both inclusive."""
    with transaction() as cur:
        return cur.execute(
            "select coalesce(sum(amount_paise), 0)::bigint from expenses where user_id = %s and deleted_at is null"
            " and spent_on between %s and %s and (%s::bigint is null or category_id = %s)",
            (user_id, start, end, category_id, category_id),
        ).fetchone()[0]


def month_summary(user_id: int, month: str) -> MonthSummary:
    first, last = rules.month_range(month)
    with transaction() as cur:
        cur.row_factory = class_row(CategoryTotal)
        categories = cur.execute(
            "select c.id as category_id, c.name, c.icon, sum(e.amount_paise)::bigint as paise"
            " from expenses e join categories c on c.id = e.category_id"
            " where e.user_id = %s and e.deleted_at is null and e.spent_on between %s and %s"
            " group by c.id order by paise desc, c.name",
            (user_id, first, last),
        ).fetchall()
        cur.row_factory = psycopg.rows.tuple_row
        rows = cur.execute(
            "select spent_on, category_id, sum(amount_paise)::bigint as paise from expenses"
            " where user_id = %s and deleted_at is null and spent_on between %s and %s"
            " group by spent_on, category_id order by paise desc, category_id",
            (user_id, first, last),
        ).fetchall()
    per_day = {}
    for day, category_id, paise in rows:
        per_day.setdefault(day, []).append((category_id, paise))
    month_days = [first + timedelta(n) for n in range((last - first).days + 1)]
    days = [(day, sum(paise for _, paise in per_day.get(day, []))) for day in month_days]
    return MonthSummary(month, sum(t.paise for t in categories), categories, days, per_day)


# --- dedupe and login tokens ---


def mark_processed(wa_message_id: str, user_id: int) -> bool:
    """True the first time a WhatsApp message id is seen, False for redeliveries."""
    with transaction() as cur:
        cur.execute(
            "insert into processed_messages (wa_message_id, user_id) values (%s, %s) on conflict do nothing",
            (wa_message_id, user_id),
        )
        return cur.rowcount == 1


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def create_login_token(user_id: int) -> str:
    """A one-time dashboard login token, valid 15 minutes. Only its hash is stored."""
    raw = secrets.token_urlsafe(32)
    with transaction() as cur:
        cur.execute(
            "insert into login_tokens (token_hash, user_id, expires_at)"
            " values (%s, %s, now() + interval '15 minutes')",
            (_hash(raw), user_id),
        )
    return raw


def redeem_login_token(raw: str) -> int | None:
    """The token's user_id, once; None if unknown, used or expired. One statement, so two clicks can't both win."""
    with transaction() as cur:
        row = cur.execute(
            "update login_tokens set used_at = now()"
            " where token_hash = %s and used_at is null and expires_at > now() returning user_id",
            (_hash(raw),),
        ).fetchone()
    return row[0] if row else None
