from datetime import date

from flask import render_template
from flask_login import current_user

from .models import ATTENDANCE_STATUSES, EMPLOYMENT_TYPES
from .utils import get_setting, parse_month, today_local

ATT_CLASS = {
    "Present": "p",
    "Absent": "a",
    "Half Day": "h",
    "On Leave": "l",
    "Holiday": "hol",
    "Week Off": "wo",
}
ATT_LETTER = {"Present": "P", "Absent": "A", "Half Day": "H", "On Leave": "L", "Holiday": "•", "Week Off": ""}


def _indian_group(whole):
    if len(whole) <= 3:
        return whole
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])


def money(value, decimals=False):
    """Rupees with Indian digit grouping, e.g. 1,23,456."""
    value = float(value or 0)
    sign = "-" if value < 0 else ""
    whole, frac = f"{abs(value):.2f}".split(".")
    text = _indian_group(whole)
    if decimals or frac != "00":
        text += "." + frac
    return f"{sign}₹{text}"


def num(value):
    """A day count: 2 stays 2, 1.5 stays 1.5."""
    value = float(value or 0)
    return str(int(value)) if value == int(value) else f"{value:g}"


def dmy(value):
    return value.strftime("%d %b %Y") if value else ""


def dm(value):
    return value.strftime("%d %b") if value else ""


def month_label(value):
    if isinstance(value, str):
        value = parse_month(value)
    return value.strftime("%B %Y")


def register(app):
    app.jinja_env.filters.update(money=money, num=num, dmy=dmy, dm=dm, month_label=month_label)

    @app.context_processor
    def inject():
        return {
            "company_name": get_setting("company_name"),
            "today": today_local(),
            "att_class": ATT_CLASS,
            "att_letter": ATT_LETTER,
            "ATTENDANCE_STATUSES": ATTENDANCE_STATUSES,
            "EMPLOYMENT_TYPES": EMPLOYMENT_TYPES,
            "user": current_user,
        }

    @app.errorhandler(403)
    def forbidden(_):
        return render_template("error.html", code=403, title="You can't open this page",
                               message="Your account doesn't have access to it. Ask HR if you think it should."), 403

    @app.errorhandler(404)
    def not_found(_):
        return render_template("error.html", code=404, title="Page not found",
                               message="The page may have moved, or the link is wrong."), 404
