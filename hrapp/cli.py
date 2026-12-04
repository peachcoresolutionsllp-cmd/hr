import random
from datetime import date, timedelta

import click

from . import db
from .models import (
    Attendance,
    Employee,
    Holiday,
    InternStipend,
    LeaveApplication,
    LeavePolicy,
    LeaveType,
)
from .utils import (
    apply_leave_to_attendance,
    count_leave_days,
    deactivate_finished_interns,
    month_key,
    set_setting,
    shift_month,
    today_local,
    weekly_offs,
)

DEFAULT_LEAVE_TYPES = [
    ("Casual Leave", "CL", True),
    ("Sick Leave", "SL", True),
    ("Loss of Pay", "LOP", False),
]
# Placeholder yearly days. Change them in Settings, Leave types and policies.
DEFAULT_POLICY = {
    "Full-time": {"CL": 12, "SL": 12},
    "Part-time": {"CL": 6, "SL": 6},
    "Contract": {"CL": 6, "SL": 6},
    "Intern": {"CL": 6, "SL": 0},
}


def seed_defaults():
    if LeaveType.query.count() == 0:
        for name, code, paid in DEFAULT_LEAVE_TYPES:
            db.session.add(LeaveType(name=name, code=code, paid=paid))
        db.session.flush()
        by_code = {t.code: t for t in LeaveType.query}
        for emp_type, days in DEFAULT_POLICY.items():
            for code, d in days.items():
                db.session.add(LeavePolicy(employment_type=emp_type, leave_type_id=by_code[code].id, days=d))
    set_setting("weekly_off", "6")
    db.session.commit()


def register(app):
    @app.cli.command("init-db")
    def init_db():
        """Create the tables and the default leave types."""
        db.create_all()
        seed_defaults()
        click.echo("Database ready.")

    @app.cli.command("create-admin")
    @click.option("--name", prompt=True)
    @click.option("--email", prompt=True)
    @click.password_option()
    def create_admin(name, email, password):
        """Create an administrator who can sign in."""
        from .utils import next_employee_code

        db.create_all()
        seed_defaults()
        if Employee.query.filter_by(email=email.lower()).first():
            raise click.ClickException("An account with that email already exists.")
        if len(password) < 8:
            raise click.ClickException("Use a password of at least 8 characters.")
        admin = Employee(
            code=next_employee_code(), name=name, email=email.lower(), role="admin",
            date_of_joining=today_local(), employment_type="Full-time", designation="Administrator",
        )
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        click.echo(f"Administrator {email} created.")

    @app.cli.command("deactivate-interns")
    def deactivate_interns():
        """Mark interns Inactive after their end date. Safe to run daily from cron."""
        click.echo(f"{deactivate_finished_interns()} intern(s) marked Inactive.")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Fill the database with sample people, attendance and leave so you can try every screen."""
        db.create_all()
        seed_defaults()
        if Employee.query.filter(Employee.email.like("%@demo.test")).first():
            raise click.ClickException("Demo data is already loaded.")
        rng = random.Random(7)
        today = today_local()
        password = "demo-pass-123"

        people = [
            # name, designation, dept, type, basic, hra, other, pf, esi
            ("Hema Raman", "HR Manager", "Human Resources", "Full-time", 42000, 16000, 8000, True, False, "hr"),
            ("Arun Kumar", "Senior Developer", "Engineering", "Full-time", 52000, 20000, 10000, True, False, "employee"),
            ("Priya Nair", "Developer", "Engineering", "Full-time", 34000, 13000, 5000, True, False, "employee"),
            ("Karthik S", "QA Engineer", "Engineering", "Full-time", 24000, 9000, 3000, True, False, "employee"),
            ("Divya M", "Designer", "Design", "Full-time", 28000, 10000, 4000, True, False, "employee"),
            ("Suresh B", "Support Executive", "Support", "Full-time", 14000, 5000, 2000, True, True, "employee"),
            ("Meena L", "Content Writer", "Marketing", "Part-time", 16000, 6000, 0, False, True, "employee"),
            ("Ravi Chandran", "Sales Executive", "Sales", "Contract", 22000, 8000, 2000, False, False, "employee"),
        ]
        interns = [
            ("Anitha R", "Kongu Engineering College", "Engineering", -40, 50),
            ("Vignesh P", "PSG College of Technology", "Engineering", -20, 70),
            ("Sangeetha K", "Bannari Amman Institute", "Design", -100, 12),
        ]

        created = []
        manager = None
        for name, desig, dept, etype, basic, hra, other, pf, esi, role in people:
            e = Employee(
                code=f"EMP-{len(created) + 1:04d}", name=name, email=f"{name.split()[0].lower()}@demo.test",
                role=role, employment_type=etype, department=dept, designation=desig,
                date_of_joining=date(today.year - 1, 6, 1), basic=basic, hra=hra, other_allowance=other,
                pf_applicable=pf, esi_applicable=esi, prof_tax=200 if basic > 21000 else 0,
                bank_name="Demo Bank", bank_account=f"00{rng.randint(10**9, 10**10 - 1)}", ifsc="DEMO0001234",
            )
            e.set_password(password)
            if manager is not None and role == "employee":
                e.manager = manager
            db.session.add(e)
            created.append(e)
            if role == "hr":
                manager = e
        arun = created[1]
        for name, college, dept, start_off, end_off in interns:
            e = Employee(
                code=f"EMP-{len(created) + 1:04d}", name=name, email=f"{name.split()[0].lower()}@demo.test",
                employment_type="Intern", department=dept, designation="Intern", college=college,
                date_of_joining=today + timedelta(days=start_off), internship_start=today + timedelta(days=start_off),
                internship_end=today + timedelta(days=end_off), manager=arun,
            )
            e.set_password(password)
            db.session.add(e)
            created.append(e)
        db.session.flush()

        for fixed, label in [((1, 1), "New Year's Day"), ((1, 26), "Republic Day"), ((8, 15), "Independence Day"),
                             ((10, 2), "Gandhi Jayanti"), ((12, 25), "Christmas")]:
            d = date(today.year, *fixed)
            if not Holiday.query.filter_by(date=d).first():
                db.session.add(Holiday(date=d, name=label))
        db.session.flush()

        # Attendance for last month and this month up to yesterday
        offs = weekly_offs()
        start = shift_month(today.replace(day=1), -1)
        holiday_dates = {h.date for h in Holiday.query}
        d = start
        while d < today:
            if d.weekday() not in offs and d not in holiday_dates:
                for e in created:
                    if d < e.date_of_joining:
                        continue
                    roll = rng.random()
                    status = "Present" if roll < 0.92 else ("Half Day" if roll < 0.96 else "Absent")
                    db.session.add(Attendance(employee_id=e.id, date=d, status=status))
            d += timedelta(days=1)
        db.session.flush()

        # A few leave applications
        cl = LeaveType.query.filter_by(code="CL").first()
        sl = LeaveType.query.filter_by(code="SL").first()
        samples = [
            (created[2], cl, today + timedelta(days=5), today + timedelta(days=6), "Pending"),
            (created[4], sl, today + timedelta(days=2), today + timedelta(days=2), "Approved"),
            (created[8], cl, today + timedelta(days=9), today + timedelta(days=9), "Pending"),
            (created[3], cl, today - timedelta(days=12), today - timedelta(days=11), "Approved"),
        ]
        for emp, ltype, f, t, status in samples:
            days = count_leave_days(f, t)
            if days == 0:
                continue
            app_ = LeaveApplication(employee_id=emp.id, leave_type_id=ltype.id, from_date=f, to_date=t,
                                    days=days, reason="Personal work", status=status)
            db.session.add(app_)
            db.session.flush()
            if status == "Approved":
                app_.approver_id = created[0].id
                for r in Attendance.query.filter(Attendance.employee_id == emp.id,
                                                 Attendance.date >= f, Attendance.date <= t):
                    db.session.delete(r)
                db.session.flush()
                apply_leave_to_attendance(app_)

        # Last month's stipends: two paid, one unpaid
        last = month_key(shift_month(today.replace(day=1), -1))
        db.session.add(InternStipend(employee_id=created[8].id, month=last, is_paid=True, amount=8000))
        db.session.add(InternStipend(employee_id=created[9].id, month=last, is_paid=True, amount=6000))
        db.session.add(InternStipend(employee_id=created[10].id, month=last, is_paid=False, amount=0,
                                     remarks="Unpaid internship"))
        db.session.commit()
        click.echo(f"Demo data loaded. Sign in as hema@demo.test (HR) or arun@demo.test (employee). Password: {password}")
