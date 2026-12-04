"""Monthly salary and stipend calculation.

Rules (all documented in README.md):
- Salary is prorated by paid days: paid days = days in the employment period of that month minus loss-of-pay days.
- Loss-of-pay days: Absent = 1, Half Day = 0.5, leave of an unpaid type = 1 (or 0.5 for a half day).
- Working days with no attendance entry are treated as present and counted in `unmarked_days` so HR can check them.
- PF applies to earned basic (up to the wage ceiling), ESI to earned gross when full monthly gross is within the limit.
- Interns get no salary structure. Their slip is the stipend HR entered by hand for that month, with no deductions.
"""

from decimal import ROUND_HALF_UP, Decimal

from . import db
from .models import Attendance, Employee, InternStipend, SalarySlip
from .utils import (
    daterange,
    day_kind,
    get_float_setting,
    holiday_map,
    month_bounds,
    parse_month,
    today_local,
    weekly_offs,
)


def rupees(value):
    """Round to a whole rupee, halves up."""
    return float(Decimal(str(value or 0)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def employment_period(emp, first, last):
    start = max(first, emp.date_of_joining)
    end = min(last, emp.date_of_leaving) if emp.date_of_leaving else last
    return (start, end) if start <= end else None


def lop_and_unmarked(emp, start, end, today):
    rows = {
        r.date: r
        for r in Attendance.query.filter(
            Attendance.employee_id == emp.id, Attendance.date >= start, Attendance.date <= end
        )
    }
    offs, holidays = weekly_offs(), holiday_map(start, end)
    lop, unmarked = 0.0, 0
    for d in daterange(start, end):
        row = rows.get(d)
        if row is None:
            if day_kind(d, offs, holidays) is None and d < today:
                unmarked += 1
            continue
        paid_leave = bool(row.leave and row.leave.leave_type.paid)
        has_unpaid_leave = bool(row.leave and not row.leave.leave_type.paid)
        if row.status == "Absent":
            lop += 1
        elif row.status == "Half Day":
            lop += 0 if paid_leave else 0.5
        elif row.status == "On Leave" and has_unpaid_leave:
            lop += 1
    return lop, unmarked


def compute_slip(emp, first, last, today):
    period = employment_period(emp, first, last)
    if period is None:
        return None
    start, end = period
    days_in_month = last.day
    lop, unmarked = lop_and_unmarked(emp, start, end, today)
    total_days = (end - start).days + 1
    paid_days = max(total_days - lop, 0)
    factor = min(paid_days / days_in_month, 1)

    basic = rupees((emp.basic or 0) * factor)
    hra = rupees((emp.hra or 0) * factor)
    other = rupees((emp.other_allowance or 0) * factor)
    gross = basic + hra + other

    pf = esi = 0.0
    if emp.pf_applicable:
        wage = basic
        ceiling = get_float_setting("pf_wage_ceiling")
        if ceiling > 0:
            wage = min(wage, ceiling)
        pf = rupees(wage * get_float_setting("pf_rate") / 100)
    limit = get_float_setting("esi_gross_limit")
    if emp.esi_applicable and (limit <= 0 or emp.gross_monthly <= limit):
        esi = rupees(gross * get_float_setting("esi_rate") / 100)
    prof_tax = rupees(emp.prof_tax) if paid_days > 0 else 0.0

    total_deductions = pf + esi + prof_tax
    return SalarySlip(
        kind="Salary",
        days_in_month=days_in_month,
        paid_days=paid_days,
        lop_days=lop,
        unmarked_days=unmarked,
        basic=basic,
        hra=hra,
        other_allowance=other,
        gross=gross,
        pf=pf,
        esi=esi,
        prof_tax=prof_tax,
        total_deductions=total_deductions,
        net=gross - total_deductions,
        note="No salary set for this employee" if emp.gross_monthly == 0 else None,
    )


def stipend_slip(entry, last):
    amount = rupees(entry.amount)
    return SalarySlip(
        kind="Stipend",
        days_in_month=last.day,
        stipend=amount,
        gross=amount,
        net=amount,
        note=entry.remarks,
    )


def generate_run(run):
    """Rebuild every slip of a draft run from current employees, attendance and stipend entries."""
    first, last = month_bounds(parse_month(run.month))
    today = today_local()
    SalarySlip.query.filter_by(run_id=run.id).delete()
    stipends = {s.employee_id: s for s in InternStipend.query.filter_by(month=run.month)}

    for emp in Employee.query.order_by(Employee.code):
        if emp.is_intern:
            entry = stipends.get(emp.id)
            if not (entry and entry.is_paid and entry.amount > 0):
                continue
            slip = stipend_slip(entry, last)
        else:
            still_working = emp.status == "Active"
            left_this_month = emp.date_of_leaving and emp.date_of_leaving >= first
            if not (still_working or left_this_month):
                continue
            slip = compute_slip(emp, first, last, today)
        if slip is not None:
            slip.run_id = run.id
            slip.employee_id = emp.id
            db.session.add(slip)
    db.session.commit()


def interns_missing_entry(month):
    """Active interns working in that month who have no stipend entry (paid or unpaid) yet."""
    first, last = month_bounds(parse_month(month))
    entered = {s.employee_id for s in InternStipend.query.filter_by(month=month)}
    missing = []
    for emp in Employee.query.filter_by(employment_type="Intern", status="Active").order_by(Employee.name):
        if emp.id not in entered and employment_period(emp, first, last):
            missing.append(emp)
    return missing
