from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from .. import db
from ..models import (
    EMPLOYEE_STATUSES,
    EMPLOYMENT_TYPES,
    ROLES,
    Employee,
    PayrollRun,
    SalarySlip,
)
from ..utils import (
    leave_summary,
    next_employee_code,
    parse_date,
    parse_float,
    random_password,
    staff_required,
    today_local,
)

bp = Blueprint("employees", __name__, url_prefix="/employees")


@bp.route("/")
@staff_required
def index():
    q = request.args.get("q", "").strip()
    etype = request.args.get("type", "")
    status = request.args.get("status", "Active")

    query = Employee.query
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Employee.name.ilike(like), Employee.code.ilike(like),
                                 Employee.email.ilike(like), Employee.department.ilike(like)))
    if etype in EMPLOYMENT_TYPES:
        query = query.filter_by(employment_type=etype)
    if status in EMPLOYEE_STATUSES:
        query = query.filter_by(status=status)
    people = query.order_by(Employee.name).all()
    return render_template("employees_list.html", people=people, q=q, etype=etype, status=status,
                           statuses=EMPLOYEE_STATUSES)


def read_form(emp, form):
    """Copy the posted fields onto the employee. Returns a list of error messages."""
    errors = []
    name = form.get("name", "").strip()
    email = form.get("email", "").strip().lower()
    joining = parse_date(form.get("date_of_joining"))
    etype = form.get("employment_type", "")

    if not name:
        errors.append("Enter the employee's name.")
    if not email or "@" not in email:
        errors.append("Enter a valid email address. It is the sign-in name.")
    else:
        clash = Employee.query.filter(Employee.email == email, Employee.id != (emp.id or 0)).first()
        if clash:
            errors.append(f"{email} is already used by {clash.name}.")
    if joining is None:
        errors.append("Enter the date of joining.")
    if etype not in EMPLOYMENT_TYPES:
        errors.append("Choose an employment type.")

    leaving = parse_date(form.get("date_of_leaving"))
    start, end = parse_date(form.get("internship_start")), parse_date(form.get("internship_end"))
    if joining and leaving and leaving < joining:
        errors.append("The leaving date is before the joining date.")
    if start and end and end < start:
        errors.append("The internship end date is before its start date.")

    manager_id = form.get("manager_id", type=int)
    if manager_id and emp.id and manager_id == emp.id:
        errors.append("An employee can't be their own manager.")
    if errors:
        return errors

    emp.name, emp.email, emp.phone = name, email, form.get("phone", "").strip() or None
    emp.employment_type = etype
    emp.department = form.get("department", "").strip() or None
    emp.designation = form.get("designation", "").strip() or None
    emp.date_of_joining, emp.date_of_leaving = joining, leaving
    emp.manager_id = manager_id or None
    status = form.get("status", "Active")
    emp.status = status if status in EMPLOYEE_STATUSES else "Active"
    emp.bank_name = form.get("bank_name", "").strip() or None
    emp.bank_account = form.get("bank_account", "").strip() or None
    emp.ifsc = form.get("ifsc", "").strip().upper() or None

    if etype == "Intern":
        emp.college = form.get("college", "").strip() or None
        emp.internship_start, emp.internship_end = start, end
        emp.basic = emp.hra = emp.other_allowance = emp.prof_tax = 0
        emp.pf_applicable = emp.esi_applicable = False
    else:
        emp.college = emp.internship_start = emp.internship_end = None
        emp.basic = max(parse_float(form.get("basic")), 0)
        emp.hra = max(parse_float(form.get("hra")), 0)
        emp.other_allowance = max(parse_float(form.get("other_allowance")), 0)
        emp.prof_tax = max(parse_float(form.get("prof_tax")), 0)
        emp.pf_applicable = form.get("pf_applicable") == "on"
        emp.esi_applicable = form.get("esi_applicable") == "on"

    role = form.get("role", "employee")
    if current_user.is_admin and role in ROLES:
        emp.role = role
    return []


def manager_choices(exclude_id=None):
    q = Employee.query.filter_by(status="Active")
    if exclude_id:
        q = q.filter(Employee.id != exclude_id)
    return q.order_by(Employee.name).all()


@bp.route("/new", methods=["GET", "POST"])
@staff_required
def new():
    emp = Employee(date_of_joining=today_local(), status="Active", employment_type="Full-time", role="employee")
    if request.method == "POST":
        errors = read_form(emp, request.form)
        if errors:
            for e in errors:
                flash(e, "error")
            # keep what was typed so nothing is lost
            emp.name = request.form.get("name", "")
            emp.email = request.form.get("email", "")
        else:
            emp.code = next_employee_code()
            temp = random_password()
            emp.set_password(temp)
            db.session.add(emp)
            db.session.commit()
            flash(f"{emp.name} added. Temporary password: {temp}. Share it once; they can change it in My account.",
                  "success")
            return redirect(url_for("employees.detail", emp_id=emp.id))
    return render_template("employee_form.html", emp=emp, managers=manager_choices(), roles=ROLES,
                           statuses=EMPLOYEE_STATUSES, is_new=True)


@bp.route("/<int:emp_id>")
@login_required
def detail(emp_id):
    emp = db.get_or_404(Employee, emp_id)
    if not current_user.is_staff and current_user.id != emp.id:
        abort(403)
    slips = (
        SalarySlip.query.join(PayrollRun)
        .filter(SalarySlip.employee_id == emp.id)
        .order_by(PayrollRun.month.desc())
        .limit(6)
        .all()
    )
    return render_template("employee_detail.html", emp=emp, balances=leave_summary(emp, today_local().year),
                           slips=slips)


@bp.route("/<int:emp_id>/edit", methods=["GET", "POST"])
@staff_required
def edit(emp_id):
    emp = db.get_or_404(Employee, emp_id)
    if request.method == "POST":
        errors = read_form(emp, request.form)
        if errors:
            db.session.rollback()
            for e in errors:
                flash(e, "error")
        else:
            db.session.commit()
            flash("Changes saved.", "success")
            return redirect(url_for("employees.detail", emp_id=emp.id))
    return render_template("employee_form.html", emp=emp, managers=manager_choices(emp.id), roles=ROLES,
                           statuses=EMPLOYEE_STATUSES, is_new=False)


@bp.route("/<int:emp_id>/reset-password", methods=["POST"])
@staff_required
def reset_password(emp_id):
    emp = db.get_or_404(Employee, emp_id)
    if emp.is_admin and not current_user.is_admin:
        abort(403)
    temp = random_password()
    emp.set_password(temp)
    db.session.commit()
    flash(f"New temporary password for {emp.name}: {temp}. Share it once.", "success")
    return redirect(url_for("employees.detail", emp_id=emp.id))
