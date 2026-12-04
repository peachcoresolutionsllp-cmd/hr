import calendar
from collections import defaultdict

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import LEAVE_STATUSES, Employee, LeaveApplication, LeaveType
from ..utils import (
    apply_leave_to_attendance,
    can_decide_leave,
    count_leave_days,
    daterange,
    day_kind,
    holiday_map,
    leave_summary,
    month_bounds,
    now_local,
    parse_date,
    parse_month,
    remove_leave_from_attendance,
    shift_month,
    today_local,
    weekly_offs,
)

bp = Blueprint("leave", __name__, url_prefix="/leave")


@bp.route("/")
@login_required
def mine():
    today = today_local()
    history = (
        LeaveApplication.query.filter_by(employee_id=current_user.id)
        .order_by(LeaveApplication.from_date.desc())
        .all()
    )
    return render_template(
        "leave_mine.html",
        balances=leave_summary(current_user, today.year),
        types=LeaveType.query.order_by(LeaveType.id).all(),
        history=history,
        year=today.year,
    )


@bp.route("/apply", methods=["POST"])
@login_required
def apply():
    form = request.form
    ltype = db.session.get(LeaveType, form.get("leave_type_id", type=int) or 0)
    start, end = parse_date(form.get("from_date")), parse_date(form.get("to_date"))
    half = form.get("half_day") == "on"
    reason = form.get("reason", "").strip()[:300]

    problem = None
    if ltype is None:
        problem = "Choose a leave type."
    elif start is None or end is None:
        problem = "Enter both the first and last day of leave."
    elif end < start:
        problem = "The last day is before the first day."
    elif start.year != end.year:
        problem = "Apply separately for each calendar year."
    elif half and start != end:
        problem = "A half day must be a single date. Set both dates to the same day."

    days = 0
    if problem is None:
        days = count_leave_days(start, end, half)
        if days == 0:
            problem = "Those dates are all holidays or weekly offs, so no leave is needed."
    if problem is None:
        overlap = LeaveApplication.query.filter(
            LeaveApplication.employee_id == current_user.id,
            LeaveApplication.status.in_(["Pending", "Approved"]),
            LeaveApplication.from_date <= end,
            LeaveApplication.to_date >= start,
        ).first()
        if overlap:
            problem = (f"You already have leave from {overlap.from_date:%d %b} to "
                       f"{overlap.to_date:%d %b} that overlaps these dates.")
    if problem is None and ltype.paid:
        row = next(r for r in leave_summary(current_user, start.year) if r["type"].id == ltype.id)
        if days > row["available"]:
            problem = (f"You have {row['available']:g} day(s) of {ltype.name} left for {start.year} "
                       f"but asked for {days:g}. Choose Loss of Pay or ask HR to adjust your balance.")

    if problem:
        flash(problem, "error")
    else:
        db.session.add(LeaveApplication(employee_id=current_user.id, leave_type_id=ltype.id, from_date=start,
                                        to_date=end, half_day=half, days=days, reason=reason, status="Pending"))
        db.session.commit()
        flash(f"Leave request sent: {days:g} day(s) of {ltype.name}. You'll see the decision here.", "success")
    return redirect(url_for("leave.mine"))


@bp.route("/requests")
@login_required
def requests():
    is_manager = Employee.query.filter_by(manager_id=current_user.id).first() is not None
    if not (current_user.is_staff or is_manager):
        abort(403)
    status = request.args.get("status", "Pending")
    query = LeaveApplication.query.join(Employee, LeaveApplication.employee_id == Employee.id)
    if not current_user.is_staff:
        query = query.filter(Employee.manager_id == current_user.id)
    if status in LEAVE_STATUSES:
        query = query.filter(LeaveApplication.status == status)
    else:
        status = "All"
    rows = query.order_by(LeaveApplication.from_date.desc() if status != "Pending"
                          else LeaveApplication.from_date).all()
    return render_template("leave_requests.html", rows=rows, status=status, statuses=LEAVE_STATUSES,
                           can_decide=lambda a: can_decide_leave(current_user, a))


@bp.route("/<int:app_id>/decide", methods=["POST"])
@login_required
def decide(app_id):
    app = db.get_or_404(LeaveApplication, app_id)
    if not can_decide_leave(current_user, app):
        abort(403)
    if app.status != "Pending":
        flash("This request was already decided.", "error")
        return redirect(url_for("leave.requests"))
    action = request.form.get("action")
    if action not in ("approve", "reject"):
        abort(400)
    app.status = "Approved" if action == "approve" else "Rejected"
    app.approver_id = current_user.id
    app.decided_at = now_local()
    app.decision_note = request.form.get("note", "").strip()[:300] or None
    db.session.flush()
    if action == "approve":
        apply_leave_to_attendance(app)
    db.session.commit()
    flash(f"{app.employee.name}'s leave {app.status.lower()}.", "success")
    return redirect(url_for("leave.requests"))


@bp.route("/<int:app_id>/cancel", methods=["POST"])
@login_required
def cancel(app_id):
    app = db.get_or_404(LeaveApplication, app_id)
    owner = app.employee_id == current_user.id
    if not (owner or current_user.is_staff):
        abort(403)
    if app.status not in ("Pending", "Approved"):
        flash("Only pending or approved leave can be cancelled.", "error")
    elif owner and not current_user.is_staff and app.status == "Approved" and app.from_date <= today_local():
        flash("Leave that has already started can only be cancelled by HR.", "error")
    else:
        was_approved = app.status == "Approved"
        app.status = "Cancelled"
        if was_approved:
            remove_leave_from_attendance(app)
        db.session.commit()
        flash("Leave cancelled.", "success")
    return redirect(request.referrer or url_for("leave.mine"))


@bp.route("/calendar")
@login_required
def calendar_view():
    first = parse_month(request.args.get("month"))
    group = request.args.get("group", "all")
    first, last = month_bounds(first)
    weeks = calendar.Calendar(0).monthdatescalendar(first.year, first.month)
    start, end = weeks[0][0], weeks[-1][-1]
    holidays, offs = holiday_map(start, end), weekly_offs()

    query = (
        LeaveApplication.query.join(Employee, LeaveApplication.employee_id == Employee.id)
        .filter(
            LeaveApplication.status.in_(["Approved", "Pending"]),
            LeaveApplication.from_date <= end,
            LeaveApplication.to_date >= start,
        )
        .order_by(Employee.name)
    )
    if group == "interns":
        query = query.filter(Employee.employment_type == "Intern")
    elif group == "employees":
        query = query.filter(Employee.employment_type != "Intern")
    else:
        group = "all"

    by_day = defaultdict(list)
    for a in query:
        for d in daterange(max(a.from_date, start), min(a.to_date, end)):
            if day_kind(d, offs, holidays) is None:
                by_day[d].append(a)

    return render_template(
        "leave_calendar.html",
        first=first,
        weeks=weeks,
        by_day=by_day,
        holidays=holidays,
        offs=offs,
        group=group,
        prev_month=shift_month(first, -1),
        next_month=shift_month(first, 1),
    )
