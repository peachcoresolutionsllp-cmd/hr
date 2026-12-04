from zoneinfo import ZoneInfo

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .. import db
from ..models import (
    EMPLOYMENT_TYPES,
    Employee,
    Holiday,
    LeaveAdjustment,
    LeavePolicy,
    LeaveType,
)
from ..utils import (
    admin_required,
    get_setting,
    parse_date,
    parse_float,
    set_setting,
    staff_required,
    today_local,
    weekly_offs,
)

bp = Blueprint("settings", __name__, url_prefix="/settings")

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@bp.route("/", methods=["GET", "POST"])
@admin_required
def general():
    if request.method == "POST":
        form = request.form
        try:
            ZoneInfo(form.get("timezone", "").strip())
            tz_ok = True
        except Exception:
            tz_ok = False
        if not tz_ok:
            flash("That timezone isn't recognised. Use a name like Asia/Kolkata.", "error")
        else:
            set_setting("company_name", form.get("company_name", "").strip() or "Your Company")
            set_setting("timezone", form.get("timezone").strip())
            offs = [str(i) for i in range(7) if form.get(f"off_{i}") == "on"]
            set_setting("weekly_off", ",".join(offs))
            for key in ("pf_rate", "pf_wage_ceiling", "esi_rate", "esi_gross_limit"):
                set_setting(key, max(parse_float(form.get(key)), 0))
            db.session.commit()
            flash("Settings saved.", "success")
            return redirect(url_for("settings.general"))
    return render_template("settings_general.html", get=get_setting, offs=weekly_offs(), weekdays=WEEKDAYS)


@bp.route("/holidays", methods=["GET", "POST"])
@staff_required
def holidays():
    year = request.args.get("year", type=int) or today_local().year
    if request.method == "POST":
        day = parse_date(request.form.get("date"))
        name = request.form.get("name", "").strip()
        if day is None or not name:
            flash("Enter both the date and the holiday name.", "error")
        elif Holiday.query.filter_by(date=day).first():
            flash(f"{day:%d %b %Y} already has a holiday.", "error")
        else:
            db.session.add(Holiday(date=day, name=name))
            db.session.commit()
            flash(f"Added {name}.", "success")
        return redirect(url_for("settings.holidays", year=day.year if day else year))
    rows = (
        Holiday.query.filter(Holiday.date >= f"{year}-01-01", Holiday.date <= f"{year}-12-31")
        .order_by(Holiday.date)
        .all()
    )
    return render_template("settings_holidays.html", rows=rows, year=year)


@bp.route("/holidays/<int:holiday_id>/delete", methods=["POST"])
@staff_required
def delete_holiday(holiday_id):
    h = db.get_or_404(Holiday, holiday_id)
    year = h.date.year
    db.session.delete(h)
    db.session.commit()
    flash(f"Removed {h.name}.", "success")
    return redirect(url_for("settings.holidays", year=year))


@bp.route("/leave", methods=["GET", "POST"])
@staff_required
def leave():
    types = LeaveType.query.order_by(LeaveType.id).all()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_type":
            name = request.form.get("name", "").strip()
            code = request.form.get("code", "").strip().upper()
            if not name or not code:
                flash("Enter both a name and a short code for the leave type.", "error")
            elif LeaveType.query.filter((LeaveType.name == name) | (LeaveType.code == code)).first():
                flash("A leave type with that name or code already exists.", "error")
            else:
                db.session.add(LeaveType(name=name, code=code, paid=request.form.get("paid") == "on"))
                db.session.commit()
                flash(f"Added {name}.", "success")
        elif action == "policy":
            for i, etype in enumerate(EMPLOYMENT_TYPES):
                for t in types:
                    if not t.paid:
                        continue
                    days = max(parse_float(request.form.get(f"p_{i}_{t.id}")), 0)
                    row = LeavePolicy.query.filter_by(employment_type=etype, leave_type_id=t.id).first()
                    if row is None:
                        db.session.add(LeavePolicy(employment_type=etype, leave_type_id=t.id, days=days))
                    else:
                        row.days = days
            db.session.commit()
            flash("Yearly leave days saved.", "success")
        elif action == "adjust":
            emp = db.session.get(Employee, request.form.get("employee_id", type=int) or 0)
            ltype = db.session.get(LeaveType, request.form.get("leave_type_id", type=int) or 0)
            days = parse_float(request.form.get("days"), default=None) if request.form.get("days") else None
            year = request.form.get("year", type=int) or today_local().year
            if not emp or not ltype or days is None or days == 0:
                flash("Choose an employee and a leave type, and enter the days to add or remove.", "error")
            else:
                db.session.add(LeaveAdjustment(employee_id=emp.id, leave_type_id=ltype.id, year=year, days=days,
                                               reason=request.form.get("reason", "").strip() or None))
                db.session.commit()
                flash(f"Adjusted {ltype.name} for {emp.name} by {days:g} day(s) for {year}.", "success")
        return redirect(url_for("settings.leave"))

    policy = {(p.employment_type, p.leave_type_id): p.days for p in LeavePolicy.query}
    adjustments = LeaveAdjustment.query.order_by(LeaveAdjustment.created_at.desc()).limit(15).all()
    people = Employee.query.filter_by(status="Active").order_by(Employee.name).all()
    return render_template("settings_leave.html", types=types, policy=policy, adjustments=adjustments,
                           people=people, etypes=EMPLOYMENT_TYPES, year=today_local().year)
