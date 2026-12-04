# HR Portal

A self-hosted employee management site: employees, daily attendance, leave with a team leave calendar,
payroll with printable salary slips, and a separate flow for interns. Built with Flask and SQLite.

## Run it

Needs Python 3.10 or newer.

```bash
cd hr_portal
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export FLASK_APP=wsgi:app            # Windows PowerShell: $env:FLASK_APP="wsgi:app"
flask init-db
flask create-admin                   # asks for name, email and password
flask run
```

Open http://127.0.0.1:5000 and sign in with the administrator you just created.
To look around with sample people first, run `flask seed-demo` on a new database instead of `create-admin`
(sign in as `hema@demo.test`, password `demo-pass-123`), then delete the `instance` folder before real use.

## First steps after signing in

1. **Settings, Company and payroll rules**: company name, timezone, weekly off days, PF and ESI rates.
2. **Settings, Holidays**: add the year's holidays.
3. **Settings, Leave types and policies**: set yearly leave days for each employment type. Interns have their own row.
4. **Employees, Add employee**: each new person gets a temporary password to share once.

## Roles

| Role | Can do |
|---|---|
| Employee | Check in and out, see own attendance, apply for leave, see the leave calendar, see own finalized salary slips |
| Manager (anyone others report to) | The above, plus approve or reject leave of their reports |
| HR | Everything about people, attendance, leave, interns, payroll, holidays and leave policies |
| Administrator | HR, plus company settings, access roles, and reopening a finalized payroll |

## Interns

- Add them with Employment Type **Intern**. The form then asks for college and internship dates instead of salary.
- Interns get their own yearly leave allowance, set in Settings.
- Every month, open **Interns, Enter stipends**. For each intern choose **Paid** with an amount, or **Unpaid**.
  Paid interns get a stipend slip with no deductions. Unpaid interns get no slip.
- Interns become **Inactive** automatically the day after their internship end date. This check runs when HR opens the
  dashboard, and you can also run it from cron: `flask deactivate-interns`.
- The dashboard lists internships ending in the next 30 days and interns with no stipend entry for last month.

## Monthly routine

1. Make sure attendance is marked (Daily attendance, or employees check in themselves) and leave is decided.
2. Enter intern stipends for the month.
3. Payroll, **Create draft payroll** for the month. Read the notices at the top.
4. Fix anything, then **Recalculate**. Employees can't see drafts.
5. **Finalize payroll**. Employees can now see and print their slips. Download the CSV for the bank transfer.

## How salary is calculated

- Salary is prorated by paid days. Paid days = days of the month the person was employed, minus loss-of-pay days.
- Loss of pay: Absent = 1 day, Half Day = 0.5, and leave of an unpaid type (such as Loss of Pay) = 1 day. Paid leave costs nothing.
- A working day with no attendance entry is paid as present and counted in a notice on the payroll page, so a missed entry never silently cuts pay.
- PF is the PF rate times earned basic, up to the wage ceiling. ESI is the ESI rate times earned gross, only when the full monthly gross is within the ESI limit. Professional tax is the fixed amount on the employee record.
- Amounts are rounded to whole rupees, halves up. Income tax (TDS) is **not** calculated.

## Please check before real use

- **Payroll rules**: the PF and ESI defaults are common Indian values, not advice. Have your accountant confirm them, and add TDS handling if you need it.
- **Leave days**: the starting yearly leave days are placeholders. Set your own in Settings.
- **Backups**: all data is one file, `instance/hr.db`. Copy it regularly.
- **HTTPS**: for use beyond your own machine, run behind HTTPS and with a production server, for example
  `gunicorn -w 2 -b 127.0.0.1:8000 wsgi:app` behind nginx. Set `HR_SECRET_KEY` to a long random value (otherwise one is created in `instance/secret.key`).
- **Fonts**: pages load Public Sans and Source Serif 4 from Google Fonts and fall back to system fonts if offline.
- Sign-in has no lockout after repeated wrong passwords yet.

## Tests

```bash
pytest
```

26 tests cover access rules, leave balances and approval, attendance, payroll proration, PF and ESI, joiners and leavers,
intern stipends and automatic inactivation.
