from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy import UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

from . import db

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


EMPLOYMENT_TYPES = ["Full-time", "Part-time", "Contract", "Intern"]
EMPLOYEE_STATUSES = ["Active", "Inactive", "Left"]
ROLES = ["employee", "hr", "admin"]
ATTENDANCE_STATUSES = ["Present", "Absent", "Half Day", "On Leave", "Holiday", "Week Off"]
LEAVE_STATUSES = ["Pending", "Approved", "Rejected", "Cancelled"]


class Employee(UserMixin, db.Model):
    __tablename__ = "employee"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False)
    phone = db.Column(db.String(30))
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="employee")
    status = db.Column(db.String(20), nullable=False, default="Active")

    employment_type = db.Column(db.String(20), nullable=False, default="Full-time")
    department = db.Column(db.String(80))
    designation = db.Column(db.String(80))
    date_of_joining = db.Column(db.Date, nullable=False)
    date_of_leaving = db.Column(db.Date)
    manager_id = db.Column(db.Integer, db.ForeignKey("employee.id"))

    bank_name = db.Column(db.String(80))
    bank_account = db.Column(db.String(40))
    ifsc = db.Column(db.String(20))

    # Salary structure (monthly). Not used for interns, who get a manual stipend.
    basic = db.Column(db.Float, nullable=False, default=0)
    hra = db.Column(db.Float, nullable=False, default=0)
    other_allowance = db.Column(db.Float, nullable=False, default=0)
    pf_applicable = db.Column(db.Boolean, nullable=False, default=False)
    esi_applicable = db.Column(db.Boolean, nullable=False, default=False)
    prof_tax = db.Column(db.Float, nullable=False, default=0)

    # Internship details
    college = db.Column(db.String(120))
    internship_start = db.Column(db.Date)
    internship_end = db.Column(db.Date)

    manager = db.relationship("Employee", remote_side=[id], backref="reports")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self):  # Flask-Login: inactive people cannot sign in
        return self.status == "Active"

    @property
    def is_staff(self):
        return self.role in ("admin", "hr")

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_intern(self):
        return self.employment_type == "Intern"

    @property
    def gross_monthly(self):
        return (self.basic or 0) + (self.hra or 0) + (self.other_allowance or 0)


class LeaveType(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), unique=True, nullable=False)
    code = db.Column(db.String(10), unique=True, nullable=False)
    paid = db.Column(db.Boolean, nullable=False, default=True)


class LeavePolicy(db.Model):
    """Yearly leave days for one leave type and one employment type."""

    id = db.Column(db.Integer, primary_key=True)
    employment_type = db.Column(db.String(20), nullable=False)
    leave_type_id = db.Column(db.Integer, db.ForeignKey("leave_type.id"), nullable=False)
    days = db.Column(db.Float, nullable=False, default=0)
    leave_type = db.relationship("LeaveType")
    __table_args__ = (UniqueConstraint("employment_type", "leave_type_id"),)


class LeaveAdjustment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    leave_type_id = db.Column(db.Integer, db.ForeignKey("leave_type.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    days = db.Column(db.Float, nullable=False)
    reason = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=utcnow)
    employee = db.relationship("Employee")
    leave_type = db.relationship("LeaveType")


class LeaveApplication(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    leave_type_id = db.Column(db.Integer, db.ForeignKey("leave_type.id"), nullable=False)
    from_date = db.Column(db.Date, nullable=False)
    to_date = db.Column(db.Date, nullable=False)
    half_day = db.Column(db.Boolean, nullable=False, default=False)
    days = db.Column(db.Float, nullable=False)
    reason = db.Column(db.String(300))
    status = db.Column(db.String(20), nullable=False, default="Pending")
    approver_id = db.Column(db.Integer, db.ForeignKey("employee.id"))
    decided_at = db.Column(db.DateTime)
    decision_note = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=utcnow)

    employee = db.relationship("Employee", foreign_keys=[employee_id])
    approver = db.relationship("Employee", foreign_keys=[approver_id])
    leave_type = db.relationship("LeaveType")


class Holiday(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)


class Setting(db.Model):
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.String(200), nullable=False, default="")


class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(20), nullable=False)
    check_in = db.Column(db.DateTime)
    check_out = db.Column(db.DateTime)
    note = db.Column(db.String(200))
    leave_id = db.Column(db.Integer, db.ForeignKey("leave_application.id"))

    employee = db.relationship("Employee")
    leave = db.relationship("LeaveApplication")
    __table_args__ = (UniqueConstraint("employee_id", "date"),)


class InternStipend(db.Model):
    """One manual entry per intern per month: paid (with an amount) or unpaid."""

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    month = db.Column(db.String(7), nullable=False)  # YYYY-MM
    is_paid = db.Column(db.Boolean, nullable=False, default=False)
    amount = db.Column(db.Float, nullable=False, default=0)
    remarks = db.Column(db.String(200))
    employee = db.relationship("Employee")
    __table_args__ = (UniqueConstraint("employee_id", "month"),)


class PayrollRun(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    month = db.Column(db.String(7), unique=True, nullable=False)  # YYYY-MM
    status = db.Column(db.String(20), nullable=False, default="Draft")  # Draft or Finalized
    created_at = db.Column(db.DateTime, default=utcnow)
    finalized_at = db.Column(db.DateTime)
    slips = db.relationship("SalarySlip", backref="run", cascade="all, delete-orphan")


class SalarySlip(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey("payroll_run.id"), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    kind = db.Column(db.String(10), nullable=False, default="Salary")  # Salary or Stipend

    days_in_month = db.Column(db.Integer, default=0)
    paid_days = db.Column(db.Float, default=0)
    lop_days = db.Column(db.Float, default=0)
    unmarked_days = db.Column(db.Integer, default=0)

    basic = db.Column(db.Float, default=0)
    hra = db.Column(db.Float, default=0)
    other_allowance = db.Column(db.Float, default=0)
    stipend = db.Column(db.Float, default=0)
    gross = db.Column(db.Float, default=0)
    pf = db.Column(db.Float, default=0)
    esi = db.Column(db.Float, default=0)
    prof_tax = db.Column(db.Float, default=0)
    total_deductions = db.Column(db.Float, default=0)
    net = db.Column(db.Float, default=0)
    note = db.Column(db.String(200))

    employee = db.relationship("Employee")
    __table_args__ = (UniqueConstraint("run_id", "employee_id"),)
