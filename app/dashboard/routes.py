"""Dashboard pages. Login is the one-time link from the bot; the session is a signed 30-day cookie."""
import math
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import env
from app.core import repo, rules
from app.dashboard import icons

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["inr"] = rules.format_inr
templates.env.globals.update(drawings=icons.DRAWINGS, guess_icon=icons.guess, first_letter=icons.letter)

COOKIE = "session"
MAX_AGE = 30 * 24 * 3600  # seconds
THEMES = ("light", "dark")
EXPIRED = "It has expired or was already used. Ask the bot anything in the chat for a new link."
ASK = "Ask the bot anything in the chat to get a login link."


def _signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(env("SESSION_SECRET"), salt="dashboard-session")


def current_user_id(request: Request) -> int | None:
    """The logged-in user's id from the session cookie; None if missing, forged or older than 30 days."""
    value = request.cookies.get(COOKIE)
    if not value:
        return None
    try:
        return int(_signer().loads(value, max_age=MAX_AGE))
    except (BadSignature, ValueError, TypeError):
        return None


def render(request: Request, name: str, status: int = 200, **context) -> Response:
    chosen = request.cookies.get("theme")
    context["theme"] = chosen if chosen in THEMES else None  # None follows the phone's own setting
    response = templates.TemplateResponse(request, name, context, status_code=status)
    response.headers["Cache-Control"] = "no-store"  # spending data must not sit in shared caches
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def ask_for_link(request: Request) -> Response:
    return render(request, "message.html", 401, heading="Log in from the chat", message=ASK)


@router.get("/login")
def login(request: Request) -> Response:
    token = request.query_params.get("t", "")
    user_id = repo.redeem_login_token(token) if token else None
    if user_id is None:
        if current_user_id(request) is not None:  # an old button in the chat, in a browser that is still logged in
            return RedirectResponse("/", status_code=303)
        return render(request, "message.html", 400, heading="This link no longer works", message=EXPIRED)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        COOKIE, _signer().dumps(user_id), max_age=MAX_AGE, path="/",
        httponly=True, samesite="lax", secure=env("BASE_URL").startswith("https://"),
    )
    return response


@router.post("/logout")
def logout() -> Response:
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax")
    return response


@router.post("/theme")
def set_theme(theme: str = Form("")) -> Response:
    """Remember light or dark in this browser."""
    response = RedirectResponse("/categories", status_code=303)
    if theme in THEMES:
        response.set_cookie(
            "theme", theme, max_age=365 * 24 * 3600, path="/",
            httponly=True, samesite="lax", secure=env("BASE_URL").startswith("https://"),
        )
    return response


def pick_month(value: str | None, today: date) -> str:
    """The ?month= value if it is a real month from 2000 up to this one, else this month."""
    current = f"{today:%Y-%m}"
    try:
        if value and rules.month_range(value)[0].year >= 2000 and value <= current:
            return value
    except ValueError:
        pass
    return current


def _percent(part: int, whole: int) -> int:
    return (part * 200 // whole + 1) // 2  # rounded half up


def _bar(value: int, largest: int) -> float:
    """Bar length in % of the largest; a tiny non-zero amount still shows (2%)."""
    if not value:
        return 0.0
    return max(round(value * 100 / largest, 1), 2.0)


def huge_days(days: list[tuple[date, int]]) -> list[tuple[date, int]]:
    """The days, biggest first, whose bars are cut short in the By day chart so the others can be read, like
    the day rent is paid. At most three, the smallest at least 2.5 times the next day, with three normal days left.
    """
    ranked = sorted((day for day in days if day[1]), key=lambda day: -day[1])
    cut = 0
    for n in range(1, min(3, len(ranked) - 3) + 1):
        if ranked[n - 1][1] >= 2.5 * ranked[n][1]:
            cut = n
    return ranked[:cut]


def day_chart(days: list[tuple[date, int]]) -> dict:
    """Bar heights for the By day chart. Cut bars fill the height; the biggest normal day then gets 70% of it."""
    cut = huge_days(days)
    cut_days = {d for d, _ in cut}
    largest = max((paise for d, paise in days if d not in cut_days), default=0)
    room = 0.7 if cut else 1
    amounts = []  # cut days with their amount written above; one too close to a bigger one would overlap it
    for d, _ in cut:
        if all(abs((d - other).days) >= 12 for other in amounts):
            amounts.append(d)
    return {
        "columns": [(d, paise, 100.0 if d in cut_days else round(_bar(paise, largest) * room, 1)) for d, paise in days],
        "cut_days": cut_days, "cut_amounts": amounts,
    }


def ring(categories: list[repo.CategoryTotal]) -> list[tuple[repo.CategoryTotal, str, tuple[float, float] | None]]:
    """The month's ring: one SVG path per category, clockwise from the top, biggest first (as they come).

    The smallest slice is as wide as its gap and rounded corners need, so a ₹20 category still shows; the
    bigger ones give up that room. The last value is where the slice's icon goes, in % of the ring's box;
    None where it doesn't fit.
    """
    centre, outer, inner = 150, 146, 108
    gap, corner = 4, 5  # the 10px rounded stroke in the stylesheet draws the corners
    total, full = sum(c.paise for c in categories), 2 * math.pi
    smallest = min((gap + 2 * corner + 3) / inner, full / max(len(categories), 1))
    extra = [max(full * c.paise / total - smallest, 0) for c in categories]
    scale = (full - smallest * len(categories)) / (sum(extra) or 1)

    def point(radius: float, angle: float) -> tuple[float, float]:
        return centre + radius * math.sin(angle), centre - radius * math.cos(angle)

    def at(radius: float, angle: float) -> str:
        return "{:.2f} {:.2f}".format(*point(radius, angle))

    slices, start = [], 0.0
    far, near, between = outer - corner, inner + corner, (outer + inner) / 2
    for c, more in zip(categories, extra):
        width = smallest + more * scale
        middle, start = start + width / 2, start + width
        half_far, half_near = (max(width / 2 - (gap / 2 + corner) / r, 0) for r in (far, near))
        path = (
            f"M{at(far, middle - half_far)}"
            f"A{far} {far} 0 {int(half_far * 2 > math.pi)} 1 {at(far, middle + half_far)}"
            f"L{at(near, middle + half_near)}"
            f"A{near} {near} 0 {int(half_near * 2 > math.pi)} 0 {at(near, middle - half_near)}Z"
        )
        x, y = point(between, middle)
        slices.append((c, path, (round(x / 3, 2), round(y / 3, 2)) if width * between > 30 else None))
    return slices


def month_nav(month: str, today: date, base: str) -> dict:
    """Title and ‹ Previous / Next › links; `base` is the link start, like "/?" or "/entries?"."""
    first, last = rules.month_range(month)
    current = month == f"{today:%Y-%m}"
    return {
        "month": month, "title": f"{first:%B %Y}", "month_name": f"{first:%B}", "year": first.year, "current": current, "base": base,
        "prev_month": f"{first - timedelta(days=1):%Y-%m}",
        "next_month": None if current else f"{last + timedelta(days=1):%Y-%m}",
    }


def month_view(user_id: int, month: str, today: date) -> dict:
    first, last = rules.month_range(month)
    current = month == f"{today:%Y-%m}"
    summary = repo.month_summary(user_id, month)

    # Compare with the same days of last month while this month is still running.
    prev_first, prev_last = rules.month_range(f"{first - timedelta(days=1):%Y-%m}")
    prev_end = min(prev_first + timedelta(days=today.day - 1), prev_last) if current else prev_last
    # \u2060, which can't be seen, stops a new line between "1–" and the day
    label = f"{prev_first:%B}" if prev_end == prev_last else f"1–\u2060{prev_end.day} {prev_first:%B}"
    prev_total = repo.spend_total(user_id, prev_first, prev_end)
    delta = summary.total - prev_total
    direction = "more" if delta > 0 else "less"
    if prev_total == 0:
        change = {"text": f"Nothing logged in {label} to compare"}
    elif delta == 0:
        change = {"text": f"Same as {label}"}
    else:
        percent = _percent(abs(delta), prev_total) or "Under 1"
        change = {"direction": direction, "paise": abs(delta), "text": f"{percent}% {direction} than {label}"}

    days = today.day if current else last.day
    top_category = max((t.paise for t in summary.categories), default=0)
    entries, looks = repo.list_expenses(user_id, month), {t.category_id: t for t in summary.categories}
    spent_today = Counter()  # paise per category id
    for e in entries:
        if e.spent_on == today:
            spent_today[e.category_id] += e.amount_paise
    top_day, top_paise = max(summary.days, key=lambda day: day[1])
    return {
        **month_nav(month, today, "/?"),
        "total": summary.total,
        "change": change,
        "today_paise": spent_today.total(),
        "today_categories": [looks[category_id] for category_id, _ in spent_today.most_common()],  # biggest first
        "average": (summary.total + 50 * days) // (100 * days) * 100,  # whole rupees
        # (total, share %, bar width % of the largest)
        "ring": ring(summary.categories),
        "categories": [(t, _percent(t.paise, summary.total), _bar(t.paise, top_category)) for t in summary.categories],
        **day_chart(summary.days),
        "top_day": top_day, "top_paise": top_paise,
        "looks": looks,
        "recent": entries[:10],
    }


@router.get("/")
def month(request: Request, month: str | None = None) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    today = rules.today_ist()
    view = month_view(user_id, pick_month(month, today), today)
    return render(request, "month.html", logged_in=True, page="month", **view)


# --- entries ---
# shortcut: no CSRF tokens on forms; SameSite=Lax stops other sites posting them. Add tokens before other users join.

SOURCES = {"text": "Chat", "voice": "Voice", "dashboard": "Dashboard"}


def not_found(request: Request, what: str = "entry") -> Response:
    return render(request, "message.html", 404, heading=f"{what.capitalize()} not found", message=f"That {what} doesn't exist or was deleted.", logged_in=True)


def _rupees(paise: int) -> str:
    """Amount as typed in a form: 2000 → "20", 125050 → "1250.50"."""
    rupees, rest = divmod(paise, 100)
    return f"{rupees}.{rest:02d}" if rest else str(rupees)


def _parse_entry(user_id: int, values: dict, today: date) -> tuple[dict, dict[str, str]]:
    """Form values → fields for core, plus what is wrong with each field in plain words."""
    fields, errors = {}, {}
    try:
        fields["amount_paise"] = rules.to_paise(values["amount"])
    except (ValueError, TypeError):
        errors["amount"] = "Amount must be a number above 0 and at most ₹10,00,000, like 250 or 1,250.50."
    fields["label"] = values["label"].strip()
    if not 0 < len(fields["label"]) <= repo.MAX_LABEL:
        errors["label"] = f"What was it? Write 1 to {repo.MAX_LABEL} characters."
    try:
        fields["spent_on"] = date.fromisoformat(values["spent_on"])
        if not date(2000, 1, 1) <= fields["spent_on"] <= today:
            raise ValueError
    except ValueError:
        errors["spent_on"] = "Pick a date from 2000 up to today."
    try:
        fields["category_id"] = int(values["category_id"])
        if fields["category_id"] not in {c.id for c in repo.list_categories(user_id)}:
            raise ValueError
    except ValueError:
        errors["category_id"] = "Pick a category from your list."
    return fields, errors


@router.get("/entries")
def entries(request: Request, month: str | None = None, category: str | None = None) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    today = rules.today_ist()
    month = pick_month(month, today)
    categories = repo.list_categories(user_id)
    category_id = int(category) if category and category.isdecimal() else None
    if category_id not in {c.id for c in categories}:
        category_id = None
    entries = repo.list_expenses(user_id, month, category_id)
    base = f"/entries?category={category_id}&" if category_id else "/entries?"
    return render(
        request, "entries.html", logged_in=True, page="entries",
        **month_nav(month, today, base), categories=categories, category_id=category_id,
        looks={c.id: c for c in categories},
        entries=entries, total=sum(e.amount_paise for e in entries), sources=SOURCES, today=today,
    )


def _entry_form(request: Request, user_id: int, values: dict, errors: dict[str, str] | None = None,
                expense: repo.Expense | None = None) -> Response:
    """The add form, or the edit form when there is an expense."""
    return render(
        request, "entry_form.html", 400 if errors else 200, logged_in=True, expense=expense, values=values,
        errors=errors or {}, categories=repo.list_categories(user_id), today=rules.today_ist().isoformat(),
        max_label=repo.MAX_LABEL,
    )


@router.get("/entries/new")
def new_entry_page(request: Request) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    return _entry_form(request, user_id, {"spent_on": rules.today_ist().isoformat()})


@router.post("/entries")
def add_entry(request: Request, spent_on: str = Form(""), label: str = Form(""),
              amount: str = Form(""), category_id: str = Form("")) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    values = {"spent_on": spent_on, "label": label, "amount": amount, "category_id": category_id}
    fields, errors = _parse_entry(user_id, values, rules.today_ist())
    if errors:
        return _entry_form(request, user_id, values, errors)
    repo.add_expenses(user_id, [repo.NewExpense(source="dashboard", **fields)])
    return RedirectResponse(f"/entries?month={fields['spent_on']:%Y-%m}", status_code=303)


@router.get("/entries/{expense_id}")
def edit_entry_page(request: Request, expense_id: int) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    try:
        expense = repo.get_expense(user_id, expense_id)
    except repo.NotFound:
        return not_found(request)
    values = {"spent_on": expense.spent_on.isoformat(), "label": expense.label,
              "amount": _rupees(expense.amount_paise), "category_id": str(expense.category_id)}
    return _entry_form(request, user_id, values, expense=expense)


@router.post("/entries/{expense_id}")
def edit_entry(request: Request, expense_id: int, spent_on: str = Form(""), label: str = Form(""),
               amount: str = Form(""), category_id: str = Form("")) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    try:
        expense = repo.get_expense(user_id, expense_id)
        values = {"spent_on": spent_on, "label": label, "amount": amount, "category_id": category_id}
        fields, errors = _parse_entry(user_id, values, rules.today_ist())
        if errors:
            return _entry_form(request, user_id, values, errors, expense)
        repo.update_expense(user_id, expense_id, **fields)
    except repo.NotFound:
        return not_found(request)
    return RedirectResponse(f"/entries?month={fields['spent_on']:%Y-%m}", status_code=303)


@router.post("/entries/{expense_id}/delete")
def delete_entry(request: Request, expense_id: int) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    try:
        expense = repo.get_expense(user_id, expense_id)
        repo.delete_expense(user_id, expense_id)
    except repo.NotFound:
        return not_found(request)
    return RedirectResponse(f"/entries?month={expense.spent_on:%Y-%m}", status_code=303)


# --- categories ---


def _categories_page(request: Request, user_id: int, error: str | None = None, typed: str = "",
                     error_for: int | None = None) -> Response:
    """`error_for` is the category whose form the error belongs to; None means the add form."""
    today = rules.today_ist()
    spent = {t.category_id: t.paise for t in repo.month_summary(user_id, f"{today:%Y-%m}").categories}
    return render(
        request, "categories.html", 400 if error else 200, logged_in=True, page="categories",
        categories=repo.list_categories(user_id), spent=spent, month_title=f"{today:%B}",
        error=error, typed=typed, error_for=error_for, max_name=repo.MAX_NAME,
    )


@router.get("/categories")
def categories(request: Request) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    return _categories_page(request, user_id)


@router.post("/categories")
def add_category(request: Request, name: str = Form("")) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    try:
        repo.add_category(user_id, name)
    except ValueError as e:
        return _categories_page(request, user_id, str(e), name)
    return RedirectResponse("/categories", status_code=303)


@router.post("/categories/{category_id}/rename")
def rename_category(request: Request, category_id: int, name: str = Form("")) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    try:
        repo.rename_category(user_id, category_id, name)
    except repo.NotFound:
        return not_found(request, "category")
    except ValueError as e:
        return _categories_page(request, user_id, str(e), name, category_id)
    return RedirectResponse("/categories", status_code=303)


@router.get("/categories/{category_id}/icon")
def category_icon_page(request: Request, category_id: int) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    category = next((c for c in repo.list_categories(user_id) if c.id == category_id and not c.is_other), None)
    if category is None:
        return not_found(request, "category")
    return render(request, "category_icon.html", logged_in=True, category=category, names=list(icons.ICONS))


@router.post("/categories/{category_id}/icon")
def set_category_icon(request: Request, category_id: int, icon: str = Form("")) -> Response:
    """An empty icon goes back to picking one from the name."""
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    if icon and icon not in icons.ICONS:
        return not_found(request, "icon")
    try:
        repo.set_category_icon(user_id, category_id, icon or None)
    except repo.NotFound:
        return not_found(request, "category")
    return RedirectResponse("/categories", status_code=303)


@router.post("/categories/{category_id}/delete")
def delete_category(request: Request, category_id: int) -> Response:
    user_id = current_user_id(request)
    if user_id is None:
        return ask_for_link(request)
    try:
        repo.delete_category(user_id, category_id)
    except repo.NotFound:
        return not_found(request, "category")
    except ValueError as e:  # Other
        return _categories_page(request, user_id, str(e), error_for=category_id)
    return RedirectResponse("/categories", status_code=303)
