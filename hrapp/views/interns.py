from flask import Blueprint, flash, redirect, render_template, request, url_for

from .. import db
from ..models import EMPLOYEE_STATUSES, Employee, InternStipend, PayrollRun
from ..payroll_calc import employment_period
from ..utils import (
    month_bounds,
    month_key,
    parse_float,
    parse_month,
    shift_month,
    staff_required,
    today_local,
)

bp = Blueprint("interns", __name__, url_prefix="/interns")


@bp.route("/")
@staff_required
def index():
    status = request.args.get("status", "Active")
    query = Employee.query.filter_by(employment_type="Intern")
    if status in EMPLOYEE_STATUSES:
        query = query.filter_by(status=status)
    else:
        status = "All"
    interns = query.order_by(Employee.internship_end.is_(None), Employee.internship_end, Employee.name).all()
    month = month_key(today_local())
    entries = {s.employee_id: s for s in InternStipend.query.filter_by(month=month)}
    return render_template("interns_list.html", interns=interns, entries=entries, month=month,
                           status=status, statuses=EMPLOYEE_STATUSES)


@bp.route("/stipends", methods=["GET", "POST"])
@staff_required
def stipends():
    first = parse_month(request.values.get("month"))
    month = month_key(first)
    start, end = month_bounds(first)
    run = PayrollRun.query.filter_by(month=month).first()
    locked = run is not None and run.status == "Finalized"

    entries = {s.employee_id: s for s in InternStipend.query.filter_by(month=month)}
    interns = [
        e
        for e in Employee.query.filter_by(employment_type="Intern").order_by(Employee.name)
        if employment_period(e, start, end) and (e.status == "Active" or e.id in entries)
    ]

    if request.method == "POST":
        if locked:
            flash("Payroll for this month is finalized. Ask an administrator to reopen it to change stipends.",
                  "error")
            return redirect(url_for("interns.stipends", month=month))
        errors = []
        for e in interns:
            mode = request.form.get(f"mode_{e.id}", "")
            remarks = request.form.get(f"remarks_{e.id}", "").strip()[:200] or None
            entry = entries.get(e.id)
            if mode == "":
                if entry:
                    db.session.delete(entry)
                continue
            if mode == "paid":
                amount = parse_float(request.form.get(f"amount_{e.id}"))
                if amount <= 0:
                    errors.append(f"Enter the stipend amount for {e.name}, or mark them unpaid.")
                    continue
            elif mode == "unpaid":
                amount = 0.0
            else:
                continue
            if entry is None:
                entry = InternStipend(employee_id=e.id, month=month)
                db.session.add(entry)
            entry.is_paid, entry.amount, entry.remarks = mode == "paid", amount, remarks
        if errors:
            db.session.rollback()
            for message in errors:
                flash(message, "error")
        else:
            db.session.commit()
            flash("Stipend entries saved.", "success")
            if run is not None:
                flash("Payroll for this month is still a draft. Open it and choose Recalculate to include "
                      "these changes.", "info")
            return redirect(url_for("interns.stipends", month=month))
        entries = {s.employee_id: s for s in InternStipend.query.filter_by(month=month)}

    return render_template("interns_stipends.html", first=first, month=month, interns=interns, entries=entries,
                           run=run, locked=locked, prev_month=shift_month(first, -1),
                           next_month=shift_month(first, 1))
