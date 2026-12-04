import csv
import io

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .. import db
from ..models import PayrollRun, SalarySlip
from ..payroll_calc import generate_run, interns_missing_entry
from ..utils import (
    admin_required,
    month_key,
    now_local,
    parse_month,
    shift_month,
    staff_required,
    today_local,
)
from .attendance import csv_safe

bp = Blueprint("payroll", __name__, url_prefix="/payroll")


@bp.route("/")
@staff_required
def index():
    runs = PayrollRun.query.order_by(PayrollRun.month.desc()).all()
    default_month = month_key(shift_month(today_local().replace(day=1), -1))
    return render_template("payroll_list.html", runs=runs, default_month=default_month,
                           max_month=month_key(today_local()))


@bp.route("/create", methods=["POST"])
@staff_required
def create():
    first = parse_month(request.form.get("month"), default=None)
    key = month_key(first)
    if first > today_local().replace(day=1):
        flash("You can't run payroll for a month that hasn't started.", "error")
        return redirect(url_for("payroll.index"))
    run = PayrollRun.query.filter_by(month=key).first()
    if run is None:
        run = PayrollRun(month=key, status="Draft")
        db.session.add(run)
        db.session.commit()
        generate_run(run)
        flash(f"Payroll for {first:%B %Y} created as a draft. Check it, then finalize.", "success")
    else:
        flash(f"Payroll for {first:%B %Y} already exists.", "error")
    return redirect(url_for("payroll.run", run_id=run.id))


@bp.route("/<int:run_id>")
@staff_required
def run(run_id):
    run = db.get_or_404(PayrollRun, run_id)
    slips = sorted(run.slips, key=lambda s: s.employee.name)
    totals = {
        "gross": sum(s.gross for s in slips),
        "deductions": sum(s.total_deductions for s in slips),
        "net": sum(s.net for s in slips),
    }
    return render_template(
        "payroll_run.html",
        run=run,
        slips=slips,
        totals=totals,
        missing=interns_missing_entry(run.month),
        no_salary=[s for s in slips if s.note and s.kind == "Salary"],
        unmarked=[s for s in slips if s.unmarked_days],
    )


@bp.route("/<int:run_id>/regenerate", methods=["POST"])
@staff_required
def regenerate(run_id):
    run = db.get_or_404(PayrollRun, run_id)
    if run.status != "Draft":
        flash("A finalized payroll can't be regenerated. Ask an administrator to reopen it.", "error")
    else:
        generate_run(run)
        flash("Payroll recalculated from the latest attendance, leave and stipend entries.", "success")
    return redirect(url_for("payroll.run", run_id=run.id))


@bp.route("/<int:run_id>/finalize", methods=["POST"])
@staff_required
def finalize(run_id):
    run = db.get_or_404(PayrollRun, run_id)
    if run.status == "Draft":
        run.status = "Finalized"
        run.finalized_at = now_local()
        db.session.commit()
        flash("Payroll finalized. Employees can now see their salary slips.", "success")
    return redirect(url_for("payroll.run", run_id=run.id))


@bp.route("/<int:run_id>/reopen", methods=["POST"])
@admin_required
def reopen(run_id):
    run = db.get_or_404(PayrollRun, run_id)
    if run.status == "Finalized":
        run.status = "Draft"
        run.finalized_at = None
        db.session.commit()
        flash("Payroll reopened as a draft. Salary slips are hidden from employees until you finalize again.",
              "success")
    return redirect(url_for("payroll.run", run_id=run.id))


@bp.route("/<int:run_id>/export.csv")
@staff_required
def export(run_id):
    run = db.get_or_404(PayrollRun, run_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Code", "Name", "Type", "Paid days", "Loss of pay days", "Basic", "HRA", "Other allowance",
                     "Stipend", "Gross", "PF", "ESI", "Professional tax", "Total deductions", "Net pay",
                     "Bank", "Account", "IFSC"])
    for s in sorted(run.slips, key=lambda s: s.employee.name):
        e = s.employee
        writer.writerow([csv_safe(e.code), csv_safe(e.name), e.employment_type, s.paid_days, s.lop_days, s.basic,
                         s.hra, s.other_allowance, s.stipend, s.gross, s.pf, s.esi, s.prof_tax,
                         s.total_deductions, s.net, csv_safe(e.bank_name), csv_safe(e.bank_account),
                         csv_safe(e.ifsc)])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=payroll-{run.month}.csv"})


@bp.route("/slip/<int:slip_id>")
@login_required
def slip(slip_id):
    slip = db.get_or_404(SalarySlip, slip_id)
    if not current_user.is_staff:
        if slip.employee_id != current_user.id or slip.run.status != "Finalized":
            abort(403)
    return render_template("payroll_slip.html", slip=slip, emp=slip.employee, run=slip.run,
                           first=parse_month(slip.run.month))


@bp.route("/mine")
@login_required
def mine():
    slips = (
        SalarySlip.query.join(PayrollRun)
        .filter(SalarySlip.employee_id == current_user.id, PayrollRun.status == "Finalized")
        .order_by(PayrollRun.month.desc())
        .all()
    )
    return render_template("payroll_mine.html", slips=slips)
