import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hrapp import create_app, db  # noqa: E402
from hrapp.cli import seed_defaults  # noqa: E402
from hrapp.models import Employee  # noqa: E402


@pytest.fixture()
def app(tmp_path):
    app = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
    })
    with app.app_context():
        db.create_all()
        seed_defaults()
        yield app
        db.session.remove()


def make_person(code, name, role="employee", etype="Full-time", **kw):
    e = Employee(
        code=code, name=name, email=f"{name.split()[0].lower()}@test.local", role=role, employment_type=etype,
        date_of_joining=kw.pop("date_of_joining", date(2025, 1, 1)), **kw,
    )
    e.set_password("password123")
    db.session.add(e)
    db.session.commit()
    return e


@pytest.fixture()
def hr(app):
    return make_person("EMP-0001", "Hema", role="hr", basic=40000, hra=10000)


@pytest.fixture()
def admin(app):
    return make_person("EMP-0009", "Root", role="admin")


@pytest.fixture()
def worker(app, hr):
    return make_person("EMP-0002", "Arun", basic=30000, hra=10000, other_allowance=0, manager_id=hr.id)


@pytest.fixture()
def intern(app, hr):
    return make_person("EMP-0003", "Anitha", etype="Intern", manager_id=hr.id,
                       internship_start=date(2025, 6, 1), internship_end=date(2099, 1, 1))


@pytest.fixture()
def client(app):
    return app.test_client()


def sign_in(client, person):
    r = client.post("/login", data={"email": person.email, "password": "password123"})
    assert r.status_code == 302
    return client
