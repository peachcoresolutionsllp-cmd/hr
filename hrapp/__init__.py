import os
import secrets
from datetime import timedelta

from flask import Flask
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()


def _secret_key(app):
    """Use HR_SECRET_KEY if set, otherwise create one once and keep it in the instance folder."""
    env = os.environ.get("HR_SECRET_KEY")
    if env:
        return env
    path = os.path.join(app.instance_path, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
        os.chmod(path, 0o600)
    with open(path) as f:
        return f.read().strip()


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    app.config.update(
        SECRET_KEY=_secret_key(app),
        SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", "sqlite:///hr.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if config:
        app.config.update(config)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Sign in to continue."

    from . import models  # noqa: F401  (registers the tables)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(models.Employee, int(user_id))

    from .views import attendance, auth, dashboard, employees, interns, leave, payroll, settings

    for module in (auth, dashboard, employees, attendance, leave, payroll, interns, settings):
        app.register_blueprint(module.bp)

    from . import filters, cli

    filters.register(app)
    cli.register(app)
    return app
