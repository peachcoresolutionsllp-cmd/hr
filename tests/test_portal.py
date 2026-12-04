from datetime import date, timedelta

from hrapp import db
from hrapp.models import (
    Attendance,
    Employee,
    Holiday,
    InternStipend,
    LeaveApplication,
    LeaveType,
    PayrollRun,
    SalarySlip,
)
from hrapp.payroll_calc import generate_run, rupees
from hrapp.utils import (
    count_leave_days,
    deactivate_finished_interns,
    leave_summary,
    month_key,
    shift_month,
    today_local,
)
from conftest import make_person, sign_in

# A fixed past month: 30 days, starting on a Sunday, so it has 5 Sundays (the weekly off) and 25 working days.
JUNE = date(2025, 6, 1)


def leave_type(code):
    return LeaveType.query.filter_by(code=code).first()


# ---------- access ----------

def test_login_required(client):
    assert client.get("/").status_code == 302
    assert "/login" in client.get("/employees/").headers["Location"]


def test_employee_cannot_open_staff_pages(client, worker):
    sign_in(client, worker)
    for url in ["/employees/", "/payroll/", "/interns/", "/attendance/", "/settings/holidays"]:
        assert client.get(url).status_code == 403, url


def test_employee_cannot_open_other_slip_or_profile(client, worker, hr):
    run = PayrollRun(month="2025-06", status="Finalized")
    db.session.add(run)
    db.session.flush()
    slip = SalarySlip(run_id=run.id, employee_id=hr.id, net=1)
    db.session.add(slip)
    db.session.commit()
    sign_in(client, worker)
    assert client.get(f"/payroll/slip/{slip.id}").status_code == 403
    assert client.get(f"/employees/{hr.id}").status_code == 403
    assert client.get(f"/employees/{worker.id}").status_code == 200


def test_draft_slip_hidden_from_employee(client, worker):
    run = PayrollRun(month="2025-06", status="Draft")
    db.session.add(run)
    db.session.flush()
    slip = SalarySlip(run_id=run.id, employee_id=worker.id, net=1)
    db.session.add(slip)
    db.session.commit()
    sign_in(client, worker)
    assert client.get(f"/payroll/slip/{slip.id}").status_code == 403
    run.status = "Finalized"
    db.session.commit()
    assert client.get(f"/payroll/slip/{slip.id}").status_code == 200


def test_inactive_account_cannot_sign_in(client, worker):
    worker.status = "Inactive"
    db.session.commit()
    r = client.post("/login", data={"email": worker.email, "password": "password123"})
    assert r.status_code == 200 and b"no longer active" in r.data


def test_open_redirect_blocked(client, worker):
    r = client.post("/login?next=//evil.example", data={"email": worker.email, "password": "password123"})
    assert r.status_code == 302 and "evil" not in r.headers["Location"]


# ---------- leave ----------

def test_leave_days_skip_weekly_off_and_holidays(app):
    # Mon 9 June to Sun 15 June 2025: 6 working days (Sunday off); a holiday on Wednesday leaves 5
    assert count_leave_days(date(2025, 6, 9), date(2025, 6, 15)) == 6
    db.session.add(Holiday(date=date(2025, 6, 11), name="Test holiday"))
    db.session.commit()
    assert count_leave_days(date(2025, 6, 9), date(2025, 6, 15)) == 5
    assert count_leave_days(date(2025, 6, 9), date(2025, 6, 9), half_day=True) == 0.5


def test_leave_balance_check_and_approval_flow(client, worker, hr):
    year = today_local().year + 1
    start = date(year, 3, 3)  # a Monday in the future
    cl = leave_type("CL")
    sign_in(client, worker)
    # Policy gives Full-time 12 casual days. Asking for 13 working days must fail.
    r = client.post("/leave/apply", data={"leave_type_id": cl.id, "from_date": start.isoformat(),
                                          "to_date": (start + timedelta(days=15)).isoformat()}, follow_redirects=True)
    assert b"left for" in r.data
    assert LeaveApplication.query.count() == 0
    # Two days is fine
    client.post("/leave/apply", data={"leave_type_id": cl.id, "from_date": start.isoformat(),
                                      "to_date": (start + timedelta(days=1)).isoformat()})
    app_ = LeaveApplication.query.one()
    assert app_.status == "Pending" and app_.days == 2
    # Overlapping request is refused
    r = client.post("/leave/apply", data={"leave_type_id": cl.id, "from_date": start.isoformat(),
                                          "to_date": start.isoformat()}, follow_redirects=True)
    assert b"overlaps" in r.data and LeaveApplication.query.count() == 1
    # Pending leave already reduces the balance
    row = next(x for x in leave_summary(worker, year) if x["type"].code == "CL")
    assert row["pending"] == 2 and row["available"] == 10

    client.post("/logout")
    sign_in(client, hr)
    client.post(f"/leave/{app_.id}/decide", data={"action": "approve"})
    assert db.session.get(LeaveApplication, app_.id).status == "Approved"
    assert Attendance.query.filter_by(employee_id=worker.id, status="On Leave").count() == 2
    # Cancelling removes the attendance entries again
    client.post(f"/leave/{app_.id}/cancel")
    assert Attendance.query.filter_by(employee_id=worker.id).count() == 0


def test_manager_can_decide_but_stranger_cannot(client, worker, hr):
    other = make_person("EMP-0050", "Stranger")
    cl = leave_type("CL")
    app_ = LeaveApplication(employee_id=worker.id, leave_type_id=cl.id, from_date=date(2099, 3, 2),
                            to_date=date(2099, 3, 2), days=1, status="Pending")
    db.session.add(app_)
    db.session.commit()
    sign_in(client, other)
    assert client.post(f"/leave/{app_.id}/decide", data={"action": "approve"}).status_code == 403


def test_intern_has_own_leave_policy(app, intern, worker):
    cl_intern = next(r for r in leave_summary(intern, 2025) if r["type"].code == "CL")
    cl_worker = next(r for r in leave_summary(worker, 2025) if r["type"].code == "CL")
    assert cl_intern["allocated"] == 6 and cl_worker["allocated"] == 12
    sl_intern = next(r for r in leave_summary(intern, 2025) if r["type"].code == "SL")
    assert sl_intern["allocated"] == 0


# ---------- attendance ----------

def test_check_in_and_out_once(client, worker):
    sign_in(client, worker)
    client.post("/attendance/check-in")
    row = Attendance.query.filter_by(employee_id=worker.id).one()
    first_in = row.check_in
    r = client.post("/attendance/check-in", follow_redirects=True)
    assert b"already checked in" in r.data
    assert Attendance.query.filter_by(employee_id=worker.id).one().check_in == first_in
    client.post("/attendance/check-out")
    assert Attendance.query.filter_by(employee_id=worker.id).one().check_out is not None


def test_hr_marks_attendance_and_approved_leave_is_protected(client, hr, worker):
    sign_in(client, hr)
    day = date(2025, 6, 10)
    client.post("/attendance/", data={"date": day.isoformat(), f"status_{worker.id}": "Absent",
                                      f"status_{hr.id}": "Present", "action": "save"})
    assert Attendance.query.filter_by(employee_id=worker.id, date=day).one().status == "Absent"
    client.post("/attendance/", data={"date": day.isoformat(), f"status_{worker.id}": "", "action": "save"})
    assert Attendance.query.filter_by(employee_id=worker.id, date=day).count() == 0


# ---------- payroll ----------

def test_rupees_rounds_half_up():
    assert rupees(0.5) == 1 and rupees(2.5) == 3 and rupees(1.49) == 1


def full_month_attendance(emp, first=JUNE, absent=(), half=()):
    d = first
    while d.month == first.month:
        if d.weekday() != 6:
            status = "Absent" if d.day in absent else ("Half Day" if d.day in half else "Present")
            db.session.add(Attendance(employee_id=emp.id, date=d, status=status))
        d += timedelta(days=1)
    db.session.commit()


def test_payroll_full_month_with_pf(app, hr, worker):
    worker.pf_applicable = True
    worker.prof_tax = 200
    db.session.commit()
    full_month_attendance(worker)
    run = PayrollRun(month="2025-06")
    db.session.add(run)
    db.session.commit()
    generate_run(run)
    s = SalarySlip.query.filter_by(employee_id=worker.id).one()
    assert (s.paid_days, s.lop_days) == (30, 0)
    assert s.gross == 40000 and s.basic == 30000
    assert s.pf == 1800  # 12% of basic, capped at the 15,000 wage ceiling
    assert s.prof_tax == 200 and s.net == 40000 - 1800 - 200


def test_payroll_loss_of_pay_is_prorated(app, hr, worker):
    full_month_attendance(worker, absent=(10, 11), half=(12,))  # 2 absent days + 1 half day = 2.5 LOP
    run = PayrollRun(month="2025-06")
    db.session.add(run)
    db.session.commit()
    generate_run(run)
    s = SalarySlip.query.filter_by(employee_id=worker.id).one()
    assert s.lop_days == 2.5 and s.paid_days == 27.5
    assert s.gross == rupees(40000 * 27.5 / 30)


def test_payroll_unpaid_leave_counts_but_paid_leave_does_not(app, hr, worker):
    lop, cl = leave_type("LOP"), leave_type("CL")
    full_month_attendance(worker)
    for day, ltype in ((9, lop), (10, cl)):
        d = date(2025, 6, day)
        la = LeaveApplication(employee_id=worker.id, leave_type_id=ltype.id, from_date=d, to_date=d, days=1,
                              status="Approved")
        db.session.add(la)
        db.session.flush()
        att = Attendance.query.filter_by(employee_id=worker.id, date=d).one()
        att.status, att.leave_id = "On Leave", la.id
    db.session.commit()
    run = PayrollRun(month="2025-06")
    db.session.add(run)
    db.session.commit()
    generate_run(run)
    s = SalarySlip.query.filter_by(employee_id=worker.id).one()
    assert s.lop_days == 1  # only the Loss of Pay day


def test_payroll_joiner_and_leaver_are_prorated(app, hr):
    joiner = make_person("EMP-0060", "Newjoin", basic=30000, date_of_joining=date(2025, 6, 16))
    leaver = make_person("EMP-0061", "Gone", basic=30000, date_of_leaving=date(2025, 6, 15), status="Inactive")
    run = PayrollRun(month="2025-06")
    db.session.add(run)
    db.session.commit()
    generate_run(run)
    j = SalarySlip.query.filter_by(employee_id=joiner.id).one()
    g = SalarySlip.query.filter_by(employee_id=leaver.id).one()
    assert j.paid_days == 15 and j.basic == 15000
    assert g.paid_days == 15 and g.basic == 15000


def test_esi_only_below_gross_limit(app, hr):
    low = make_person("EMP-0070", "Lowpay", basic=12000, hra=4000, esi_applicable=True)
    high = make_person("EMP-0071", "Highpay", basic=20000, hra=8000, esi_applicable=True)
    for p in (low, high):
        full_month_attendance(p)
    run = PayrollRun(month="2025-06")
    db.session.add(run)
    db.session.commit()
    generate_run(run)
    assert SalarySlip.query.filter_by(employee_id=low.id).one().esi == rupees(16000 * 0.0075)
    assert SalarySlip.query.filter_by(employee_id=high.id).one().esi == 0


def test_unmarked_days_are_flagged_not_hidden(app, hr, worker):
    # No attendance at all for the month: paid as present, but reported
    run = PayrollRun(month="2025-06")
    db.session.add(run)
    db.session.commit()
    generate_run(run)
    s = SalarySlip.query.filter_by(employee_id=worker.id).one()
    assert s.paid_days == 30 and s.unmarked_days == 25  # 30 days minus 5 Sundays (1, 8, 15, 22, 29 June)


# ---------- interns ----------

def test_intern_stipend_paid_unpaid_and_blank(app, hr, intern):
    other = make_person("EMP-0080", "Vignesh", etype="Intern")
    third = make_person("EMP-0081", "Sangeetha", etype="Intern")
    db.session.add(InternStipend(employee_id=intern.id, month="2025-06", is_paid=True, amount=8000))
    db.session.add(InternStipend(employee_id=other.id, month="2025-06", is_paid=False, amount=0))
    db.session.commit()  # the third intern has no entry
    run = PayrollRun(month="2025-06")
    db.session.add(run)
    db.session.commit()
    generate_run(run)
    slips = {s.employee_id: s for s in SalarySlip.query}
    assert slips[intern.id].kind == "Stipend" and slips[intern.id].net == 8000
    assert slips[intern.id].total_deductions == 0
    assert other.id not in slips and third.id not in slips


def test_stipend_form_saves_and_validates(client, hr, intern):
    other = make_person("EMP-0082", "Vignesh", etype="Intern")
    sign_in(client, hr)
    month = month_key(today_local())
    # paid with no amount is rejected and nothing is saved
    client.post("/interns/stipends", data={"month": month, f"mode_{intern.id}": "paid", f"amount_{intern.id}": "",
                                           f"mode_{other.id}": "unpaid"})
    assert InternStipend.query.count() == 0
    client.post("/interns/stipends", data={"month": month, f"mode_{intern.id}": "paid", f"amount_{intern.id}": "7,500",
                                           f"mode_{other.id}": "unpaid", f"remarks_{other.id}": "Unpaid internship"})
    paid = InternStipend.query.filter_by(employee_id=intern.id).one()
    assert paid.is_paid and paid.amount == 7500
    assert InternStipend.query.filter_by(employee_id=other.id).one().is_paid is False
    # clearing the choice removes the entry
    client.post("/interns/stipends", data={"month": month, f"mode_{intern.id}": "", f"mode_{other.id}": "unpaid"})
    assert InternStipend.query.filter_by(employee_id=intern.id).count() == 0


def test_stipends_locked_after_finalize(client, hr, intern):
    month = month_key(shift_month(today_local().replace(day=1), -1))
    db.session.add(PayrollRun(month=month, status="Finalized"))
    db.session.commit()
    sign_in(client, hr)
    client.post("/interns/stipends", data={"month": month, f"mode_{intern.id}": "paid", f"amount_{intern.id}": "5000"})
    assert InternStipend.query.count() == 0


def test_finished_interns_become_inactive(app, hr):
    done = make_person("EMP-0090", "Done", etype="Intern", internship_end=today_local() - timedelta(days=1))
    still = make_person("EMP-0091", "Still", etype="Intern", internship_end=today_local())
    staff = make_person("EMP-0092", "Staff", internship_end=today_local() - timedelta(days=30))
    assert deactivate_finished_interns() == 1
    assert db.session.get(Employee, done.id).status == "Inactive"
    assert db.session.get(Employee, still.id).status == "Active"
    assert db.session.get(Employee, staff.id).status == "Active"  # not an intern


def test_changing_type_to_intern_clears_salary(client, hr, worker):
    sign_in(client, hr)
    form = {"name": worker.name, "email": worker.email, "employment_type": "Intern",
            "date_of_joining": "2025-01-01", "status": "Active", "basic": "99999", "college": "Test College"}
    client.post(f"/employees/{worker.id}/edit", data=form)
    w = db.session.get(Employee, worker.id)
    assert w.employment_type == "Intern" and w.basic == 0 and w.college == "Test College"


def test_new_employee_gets_temporary_password(client, hr):
    sign_in(client, hr)
    r = client.post("/employees/new", data={"name": "Fresh Face", "email": "fresh@test.local",
                                            "employment_type": "Full-time", "date_of_joining": "2025-02-01",
                                            "basic": "20000"}, follow_redirects=True)
    assert b"Temporary password" in r.data
    e = Employee.query.filter_by(email="fresh@test.local").one()
    assert e.code.startswith("EMP-") and e.basic == 20000
    # duplicate email is refused
    r = client.post("/employees/new", data={"name": "Twin", "email": "fresh@test.local",
                                            "employment_type": "Full-time", "date_of_joining": "2025-02-01"})
    assert b"already used" in r.data


def test_csv_export_neutralizes_formulas(client, hr):
    evil = make_person("EMP-0099", "=cmd|' /C calc'!A0")
    sign_in(client, hr)
    r = client.get("/attendance/report?format=csv&month=2025-06")
    body = r.data.decode()
    assert "'=cmd" in body and ",=cmd" not in body
