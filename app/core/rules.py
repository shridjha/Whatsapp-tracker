import calendar
import re
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MAX_PAISE = 10_00_000 * 100  # ₹10 lakh: anything bigger is almost surely a misheard amount


def to_paise(rupees: str | Decimal | int) -> int:
    """Rupees from a user, Gemini or a form → integer paise. Raises ValueError if unusable."""
    if isinstance(rupees, float):
        raise TypeError("pass rupees as str, Decimal or int, never float")
    if isinstance(rupees, bool):
        raise ValueError("not an amount")
    text = str(rupees).replace("₹", "").replace(",", "").strip()
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"not an amount: {rupees!r}") from None
    if not amount.is_finite():
        raise ValueError(f"not an amount: {rupees!r}")
    paise = int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if not 0 < paise <= MAX_PAISE:
        raise ValueError(f"amount out of range: {rupees!r}")
    return paise


def today_ist(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(IST).date()


def month_start(d: date) -> date:
    return d.replace(day=1)


def week_start(d: date) -> date:
    """Monday of d's week."""
    return d - timedelta(days=d.weekday())


def month_range(month: str) -> tuple[date, date]:
    """'2026-02' → (1 Feb, 28 Feb), both inclusive."""
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(f"month must look like 2026-02, got {month!r}")
    year, mon = int(month[:4]), int(month[5:])
    if not 1 <= mon <= 12:
        raise ValueError(f"no such month: {month!r}")
    return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])


def format_inr(paise: int) -> str:
    """12345600 → '₹1,23,456'; paise shown only when non-zero: 15050 → '₹150.50'."""
    rupees, rest = divmod(paise, 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        digits = ",".join([head, *groups, tail])
    return f"₹{digits}" + (f".{rest:02d}" if rest else "")
