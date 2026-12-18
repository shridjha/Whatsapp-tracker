import calendar
import re
from datetime import UTC, date, datetime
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


def month_range(month: str) -> tuple[date, date]:
    """'2026-02' → (1 Feb, 28 Feb), both inclusive."""
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(f"month must look like 2026-02, got {month!r}")
    year, mon = int(month[:4]), int(month[5:])
    if not 1 <= mon <= 12:
        raise ValueError(f"no such month: {month!r}")
    return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])
