import csv
import io

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from .. import db
from ..models import ATTENDANCE_STATUSES, EMPLOYMENT_TYPES, Attendance, Employee
from ..utils import (
    daterange,
    day_kind,
    holiday_map,
    month_bounds,
    now_local,
    parse_date,
    parse_month,
    safe_next,
    shift_month,
    staff_required,
    today_local,
    weekly_offs,
)

bp = Blueprint("attendance", __name__, url_prefix="/attendance")


def people_on(day):
    """Employees whose employment covers this date."""
    return (
        Employee.query.filter(
            Employee.date_of_joining <= day,
            or_(Employee.date_of_leaving.is_(None), Employee.date_of_leaving >= day),
            or_(Employee.status == "Active", Employee.date_of_leaving.isnot(None)),
        )
        .order_by(Employee.name)
        .all()
    )


@bp.route("/", methods=["GET", "POST"])
@staff_required
def day():
    d = parse_date(request.values.get("date")) or today_local()
    people = people_on(d)
    rows = {a.employee_id: a for a in Attendance.query.filter_by(date=d)}
    kind = day_kind(d, weekly_offs(), holiday_map(d, d))

    if request.method == "POST":
        action = request.form.get("action")
        if action == "all_present" and kind:
            flash(f"{d:%d %b} is a {kind.lower()}. Mark only the people who worked.", "error")
            return redirect(url_for("attendance.day", date=d.isoformat()))
        changed = 0
        for p in people:
            row = rows.get(p.id)
            if row is not None and row.leave_id:
                continue  # set by an approved leave; change it by cancelling the leave
            if action == "all_present":
                if row is None:
                    db.session.add(Attendance(employee_id=p.id, date=d, status="Present"))
                    changed += 1
                continue
            value = request.form.get(f"status_{p.id}", "")
            if value == "":
                if row is not None:
                    db.session.delete(row)
                    changed += 1
            elif value in ATTENDANCE_STATUSES:
                if row is None:
                    row = Attendance(employee_id=p.id, date=d, status=value)
                    db.session.add(row)
                    changed += 1
                elif row.status != value:
                    row.status = value
                    changed += 1
        db.session.commit()
        flash(f"Attendance saved for {d:%A, %d %b %Y}." if changed else "Nothing changed.", "success")
        return redirect(url_for("attendance.day", date=d.isoformat()))

    return render_template("attendance_day.html", d=d, people=people, rows=rows, kind=kind)


def register_people(first, last, group):
    query = Employee.query.filter(
        Employee.date_of_joining <= last,
        or_(Employee.date_of_leaving.is_(None), Employee.date_of_leaving >= first),
        or_(Employee.status == "Active", Employee.date_of_leaving.isnot(None)),
    )
    if group == "interns":
        query = query.filter(Employee.employment_type == "Intern")
    elif group == "employees":
        query = query.filter(Employee.employment_type != "Intern")
    return query.order_by(Employee.name).all()


def csv_safe(value):
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


@bp.route("/report")
@staff_required
def report():
    first, last = month_bounds(parse_month(request.args.get("month")))
    group = request.args.get("group", "all")
    if group not in ("all", "employees", "interns"):
        group = "all"
    days = list(daterange(first, last))
    offs, holidays = weekly_offs(), holiday_map(first, last)
    today = today_local()

    people = register_people(first, last, group)
    marked = {}
    for a in Attendance.query.filter(Attendance.date >= first, Attendance.date <= last):
        marked[(a.employee_id, a.date)] = a.status

    table = []
    for p in people:
        cells, tally = [], {"Present": 0, "Half Day": 0, "On Leave": 0, "Absent": 0, "Unmarked": 0}
        for d in days:
            in_job = p.date_of_joining <= d and (p.date_of_leaving is None or d <= p.date_of_leaving)
            status = marked.get((p.id, d))
            kind = day_kind(d, offs, holidays)
            if not in_job:
                cells.append((d, None))
            elif status:
                cells.append((d, status))
                if status in tally:
                    tally[status] += 1
            elif kind:
                cells.append((d, kind))
            else:
                cells.append((d, "Unmarked" if d < today else None))
                if d < today:
                    tally["Unmarked"] += 1
        table.append({"person": p, "cells": cells, "tally": tally})

    if request.args.get("format") == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["Code", "Name", "Type", "Present", "Half Day", "On Leave", "Absent", "Unmarked"]
                        + [d.day for d in days])
        for r in table:
            t = r["tally"]
            writer.writerow([csv_safe(r["person"].code), csv_safe(r["person"].name), r["person"].employment_type,
                             t["Present"], t["Half Day"], t["On Leave"], t["Absent"], t["Unmarked"]]
                            + [{"Present": "P", "Absent": "A", "Half Day": "H", "On Leave": "L", "Holiday": "HOL",
                                "Week Off": "WO"}.get(s, "") if s else "" for _, s in r["cells"]])
        return Response(out.getvalue(), mimetype="text/csv", headers={
            "Content-Disposition": f"attachment; filename=attendance-{first:%Y-%m}.csv"})

    return render_template("attendance_report.html", first=first, days=days, table=table, group=group,
                           holidays=holidays, offs=offs, prev_month=shift_month(first, -1),
                           next_month=shift_month(first, 1))


@bp.route("/employee/<int:emp_id>")
@login_required
def employee(emp_id):
    emp = db.get_or_404(Employee, emp_id)
    if not current_user.is_staff and current_user.id != emp.id:
        abort(403)
    first, last = month_bounds(parse_month(request.args.get("month")))
    offs, holidays = weekly_offs(), holiday_map(first, last)
    rows = {a.date: a for a in Attendance.query.filter(
        Attendance.employee_id == emp.id, Attendance.date >= first, Attendance.date <= last)}
    days = []
    tally = {"Present": 0, "Half Day": 0, "On Leave": 0, "Absent": 0}
    for d in daterange(first, last):
        row = rows.get(d)
        days.append({"date": d, "row": row, "kind": day_kind(d, offs, holidays), "holiday": holidays.get(d)})
        if row and row.status in tally:
            tally[row.status] += 1
    today = today_local()
    return render_template("attendance_employee.html", emp=emp, first=first, days=days, tally=tally,
                           mine=current_user.id == emp.id, today_row=rows.get(today) if first <= today <= last else None,
                           prev_month=shift_month(first, -1), next_month=shift_month(first, 1))


@bp.route("/check-in", methods=["POST"])
@login_required
def check_in():
    now = now_local()
    row = Attendance.query.filter_by(employee_id=current_user.id, date=now.date()).first()
    if row is not None and row.leave_id and row.status == "On Leave":
        flash("You're on approved leave today, so there's nothing to check in.", "error")
    elif row is not None and row.check_in:
        flash(f"You already checked in at {row.check_in:%H:%M}.", "error")
    else:
        if row is None:
            row = Attendance(employee_id=current_user.id, date=now.date(), status="Present")
            db.session.add(row)
        if not row.leave_id:
            row.status = "Present"
        row.check_in = now
        db.session.commit()
        flash(f"Checked in at {now:%H:%M}.", "success")
    return redirect(safe_next(request.form.get("next")) or url_for("dashboard.home"))


@bp.route("/check-out", methods=["POST"])
@login_required
def check_out():
    now = now_local()
    row = Attendance.query.filter_by(employee_id=current_user.id, date=now.date()).first()
    if row is None or not row.check_in:
        flash("Check in first, then check out at the end of the day.", "error")
    elif row.check_out:
        flash(f"You already checked out at {row.check_out:%H:%M}.", "error")
    else:
        row.check_out = now
        db.session.commit()
        flash(f"Checked out at {now:%H:%M}.", "success")
    return redirect(safe_next(request.form.get("next")) or url_for("dashboard.home"))
