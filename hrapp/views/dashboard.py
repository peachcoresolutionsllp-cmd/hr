from datetime import timedelta

from flask import Blueprint, render_template
from flask_login import current_user, login_required

from ..models import Attendance, Employee, Holiday, LeaveApplication, PayrollRun, SalarySlip
from ..payroll_calc import interns_missing_entry
from ..utils import (
    check_interns_once_a_day,
    day_kind,
    holiday_map,
    leave_summary,
    month_key,
    shift_month,
    today_local,
    weekly_offs,
)

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@login_required
def home():
    if current_user.is_staff:
        return staff_dashboard()
    return employee_dashboard()


def on_leave_today(today):
    rows = (
        LeaveApplication.query.filter(
            LeaveApplication.status == "Approved",
            LeaveApplication.from_date <= today,
            LeaveApplication.to_date >= today,
        )
        .join(Employee, LeaveApplication.employee_id == Employee.id)
        .order_by(Employee.name)
        .all()
    )
    return rows


def staff_dashboard():
    check_interns_once_a_day()
    today = today_local()
    kind = day_kind(today, weekly_offs(), holiday_map(today, today))

    people = Employee.query.filter_by(status="Active").all()
    people = [p for p in people if p.date_of_joining <= today]
    marked = {a.employee_id: a.status for a in Attendance.query.filter_by(date=today)}
    counts = {"present": 0, "leave": 0, "absent": 0, "unmarked": 0}
    for p in people:
        status = marked.get(p.id)
        if status in ("Present", "Half Day"):
            counts["present"] += 1
        elif status == "On Leave":
            counts["leave"] += 1
        elif status == "Absent":
            counts["absent"] += 1
        elif status is None:
            counts["unmarked"] += 1

    pending = (
        LeaveApplication.query.filter_by(status="Pending").order_by(LeaveApplication.from_date).all()
    )
    ending = (
        Employee.query.filter(
            Employee.employment_type == "Intern",
            Employee.status == "Active",
            Employee.internship_end.isnot(None),
            Employee.internship_end >= today,
            Employee.internship_end <= today + timedelta(days=30),
        )
        .order_by(Employee.internship_end)
        .all()
    )
    holidays = Holiday.query.filter(Holiday.date >= today).order_by(Holiday.date).limit(3).all()

    last_month = shift_month(today.replace(day=1), -1)
    run = PayrollRun.query.filter_by(month=month_key(last_month)).first()
    missing = interns_missing_entry(month_key(last_month))

    return render_template(
        "dashboard_staff.html",
        kind=kind,
        total=len(people),
        counts=counts,
        pending=pending,
        ending=ending,
        holidays=holidays,
        last_month=last_month,
        run=run,
        missing=missing,
        interns=sum(1 for p in people if p.is_intern),
        leave_today=on_leave_today(today),
    )


def employee_dashboard():
    today = today_local()
    mine = Attendance.query.filter_by(employee_id=current_user.id, date=today).first()
    kind = day_kind(today, weekly_offs(), holiday_map(today, today))
    balances = leave_summary(current_user, today.year)
    my_requests = (
        LeaveApplication.query.filter_by(employee_id=current_user.id)
        .order_by(LeaveApplication.created_at.desc())
        .limit(5)
        .all()
    )
    slips = (
        SalarySlip.query.join(PayrollRun)
        .filter(SalarySlip.employee_id == current_user.id, PayrollRun.status == "Finalized")
        .order_by(PayrollRun.month.desc())
        .limit(3)
        .all()
    )
    holidays = Holiday.query.filter(Holiday.date >= today).order_by(Holiday.date).limit(3).all()
    return render_template(
        "dashboard_employee.html",
        mine=mine,
        kind=kind,
        balances=balances,
        my_requests=my_requests,
        slips=slips,
        holidays=holidays,
        leave_today=on_leave_today(today),
    )
