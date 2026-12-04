import calendar
import secrets
import string
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

from flask import abort, flash, redirect, url_for
from flask_login import current_user

from . import db
from .models import (
    Attendance,
    Employee,
    Holiday,
    LeaveAdjustment,
    LeaveApplication,
    LeavePolicy,
    LeaveType,
    Setting,
)

DEFAULT_SETTINGS = {
    "company_name": "Your Company",
    "timezone": "Asia/Kolkata",
    "weekly_off": "6",  # Monday is 0, Sunday is 6
    "pf_rate": "12",
    "pf_wage_ceiling": "15000",  # 0 means no ceiling
    "esi_rate": "0.75",
    "esi_gross_limit": "21000",
    "last_intern_check": "",
}


# ---------- settings ----------

def get_setting(key):
    row = db.session.get(Setting, key)
    return row.value if row is not None else DEFAULT_SETTINGS.get(key, "")


def get_float_setting(key):
    try:
        return float(get_setting(key))
    except ValueError:
        return 0.0


def set_setting(key, value):
    row = db.session.get(Setting, key)
    if row is None:
        db.session.add(Setting(key=key, value=str(value)))
    else:
        row.value = str(value)


def weekly_offs():
    return {int(x) for x in get_setting("weekly_off").split(",") if x.strip().isdigit()}


# ---------- dates ----------

def now_local():
    """Current local time as a naive datetime, in the company timezone."""
    try:
        tz = ZoneInfo(get_setting("timezone"))
    except Exception:
        tz = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(tz).replace(tzinfo=None)


def today_local():
    return now_local().date()


def parse_date(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_float(value, default=0.0):
    try:
        number = float((value or "").strip().replace(",", ""))
    except ValueError:
        return default
    return number


def month_key(d):
    return f"{d.year:04d}-{d.month:02d}"


def parse_month(value, default=None):
    """Return the first day of the month for 'YYYY-MM', or the default (this month)."""
    try:
        y, m = (value or "").split("-")
        return date(int(y), int(m), 1)
    except (ValueError, TypeError):
        return default or today_local().replace(day=1)


def month_bounds(first):
    return first, date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])


def shift_month(first, delta):
    index = first.year * 12 + (first.month - 1) + delta
    return date(index // 12, index % 12 + 1, 1)


def daterange(start, end):
    for i in range((end - start).days + 1):
        yield start + timedelta(days=i)


# ---------- working days and holidays ----------

def holiday_map(start, end):
    rows = Holiday.query.filter(Holiday.date >= start, Holiday.date <= end).all()
    return {h.date: h.name for h in rows}


def day_kind(d, offs, holidays):
    """'Holiday', 'Week Off' or None for a normal working day."""
    if d in holidays:
        return "Holiday"
    if d.weekday() in offs:
        return "Week Off"
    return None


def working_days(start, end):
    offs = weekly_offs()
    holidays = holiday_map(start, end)
    return [d for d in daterange(start, end) if day_kind(d, offs, holidays) is None]


# ---------- leave ----------

def count_leave_days(start, end, half_day=False):
    days = len(working_days(start, end))
    if half_day:
        return 0.5 if days else 0
    return float(days)


def leave_summary(employee, year):
    """Allocated, used, pending and available days for each leave type in a calendar year."""
    policies = {
        p.leave_type_id: p.days
        for p in LeavePolicy.query.filter_by(employment_type=employee.employment_type)
    }
    adjustments = {}
    for a in LeaveAdjustment.query.filter_by(employee_id=employee.id, year=year):
        adjustments[a.leave_type_id] = adjustments.get(a.leave_type_id, 0) + a.days

    used, pending = {}, {}
    apps = LeaveApplication.query.filter(
        LeaveApplication.employee_id == employee.id,
        LeaveApplication.status.in_(["Approved", "Pending"]),
        LeaveApplication.from_date >= date(year, 1, 1),
        LeaveApplication.from_date <= date(year, 12, 31),
    )
    for a in apps:
        bucket = used if a.status == "Approved" else pending
        bucket[a.leave_type_id] = bucket.get(a.leave_type_id, 0) + a.days

    rows = []
    for t in LeaveType.query.order_by(LeaveType.id):
        allocated = policies.get(t.id, 0) + adjustments.get(t.id, 0)
        u, p = used.get(t.id, 0), pending.get(t.id, 0)
        rows.append(
            {
                "type": t,
                "allocated": allocated,
                "used": u,
                "pending": p,
                "available": allocated - u - p,
                "limited": t.paid,
            }
        )
    return rows


def apply_leave_to_attendance(app):
    """Write the approved leave days into the attendance register."""
    for d in working_days(app.from_date, app.to_date):
        row = Attendance.query.filter_by(employee_id=app.employee_id, date=d).first()
        if row is None:
            row = Attendance(employee_id=app.employee_id, date=d, status="On Leave")
            db.session.add(row)
        row.status = "Half Day" if app.half_day else "On Leave"
        row.leave_id = app.id
        row.note = f"{app.leave_type.name}"


def remove_leave_from_attendance(app):
    Attendance.query.filter_by(leave_id=app.id).delete()


# ---------- permissions ----------

def staff_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if not current_user.is_staff:
            abort(403)
        return view(*args, **kwargs)

    return wrapper


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapper


def can_decide_leave(user, application):
    if user.is_staff:
        return application.employee_id != user.id or user.is_admin
    return application.employee.manager_id == user.id


# ---------- interns ----------

def deactivate_finished_interns():
    """Mark interns Inactive once their internship end date has passed. Returns the count."""
    today = today_local()
    interns = Employee.query.filter(
        Employee.employment_type == "Intern",
        Employee.status == "Active",
        Employee.internship_end.isnot(None),
        Employee.internship_end < today,
    ).all()
    for e in interns:
        e.status = "Inactive"
        if not e.date_of_leaving:
            e.date_of_leaving = e.internship_end
    set_setting("last_intern_check", today.isoformat())
    db.session.commit()
    return len(interns)


def check_interns_once_a_day():
    if get_setting("last_intern_check") != today_local().isoformat():
        deactivate_finished_interns()


# ---------- misc ----------

def next_employee_code():
    last = Employee.query.order_by(Employee.id.desc()).first()
    number = (last.id if last else 0) + 1
    while Employee.query.filter_by(code=f"EMP-{number:04d}").first():
        number += 1
    return f"EMP-{number:04d}"


def random_password(length=10):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def safe_next(target):
    """Only allow redirects to a path on this site."""
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return None


def flash_errors(errors):
    for e in errors:
        flash(e, "error")
