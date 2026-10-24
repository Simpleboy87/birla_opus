import time

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import select

from ..extensions import db
from ..models import Admin

bp = Blueprint("auth", __name__)
_FAILS = {}  # (ip, username) -> [timestamps]; per-process brake against password guessing
WINDOW, LIMIT = 300, 6


def _blocked(key):
    now = time.time()
    _FAILS[key] = [t for t in _FAILS.get(key, []) if now - t < WINDOW]
    return len(_FAILS[key]) >= LIMIT


def _safe_next(target):
    return target if target and target.startswith("/") and not target.startswith("//") else url_for("main.dashboard")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        key = (request.remote_addr, username.lower())
        if _blocked(key):
            flash("Too many attempts. Wait a few minutes and try again.", "danger")
        else:
            user = db.session.scalar(select(Admin).where(Admin.username == username))
            if user and user.is_active and user.check_password(request.form.get("password", "")):
                login_user(user, remember=bool(request.form.get("remember")))
                return redirect(_safe_next(request.args.get("next")))
            _FAILS.setdefault(key, []).append(time.time())
            flash("Wrong username or password.", "danger")
    return render_template("login.html")


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


@bp.route("/password", methods=["GET", "POST"])
@login_required
def password():
    if request.method == "POST":
        cur, new, again = (request.form.get(k, "") for k in ("current", "new", "again"))
        if not current_user.check_password(cur):
            flash("Your current password is wrong.", "danger")
        elif len(new) < 8:
            flash("New password must be at least 8 characters.", "danger")
        elif new != again:
            flash("The two new passwords don't match.", "danger")
        else:
            current_user.set_password(new)
            db.session.commit()
            flash("Password changed.", "success")
            return redirect(url_for("main.dashboard"))
    return render_template("password.html")
