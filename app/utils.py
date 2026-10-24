import re
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import abort, current_app
from flask_login import current_user

from .extensions import login_manager


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "item"


def pack_label(litres):
    return f"{float(litres):g} L"


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(current_app.config.get("TIMEZONE", "Asia/Kolkata"))
    except Exception:  # tzdata missing: fall back to IST offset
        return timezone(timedelta(hours=5, minutes=30))


def to_local(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).astimezone(_tz())


def localdt(dt, fmt="%d %b %Y, %I:%M %p"):
    d = to_local(dt)
    return d.strftime(fmt) if d else "Never"


def local_day_start_utc(day):
    """date -> naive UTC datetime for local midnight of that day."""
    local = datetime(day.year, day.month, day.day, tzinfo=_tz())
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def admin_required(fn):
    """Server-side authentication + authorisation for every admin route and API."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return login_manager.unauthorized()
        if current_user.role != "admin" or not current_user.is_active:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper
