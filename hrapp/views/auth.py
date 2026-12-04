from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from .. import db
from ..models import Employee
from ..utils import safe_next

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.home"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        person = Employee.query.filter_by(email=email).first()
        if person and person.check_password(password):
            if not person.is_active:
                flash("This account is no longer active. Contact HR.", "error")
            else:
                login_user(person)
                session.permanent = True
                return redirect(safe_next(request.args.get("next")) or url_for("dashboard.home"))
        else:
            flash("The email or password is wrong.", "error")
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        current = request.form.get("current", "")
        new = request.form.get("new", "")
        confirm = request.form.get("confirm", "")
        if not current_user.check_password(current):
            flash("The current password is wrong.", "error")
        elif len(new) < 8:
            flash("Use a new password of at least 8 characters.", "error")
        elif new != confirm:
            flash("The two new passwords don't match.", "error")
        else:
            current_user.set_password(new)
            db.session.commit()
            flash("Password changed.", "success")
            return redirect(url_for("auth.account"))
    return render_template("account.html")
