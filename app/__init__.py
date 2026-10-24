import os

from flask import Flask, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix

from config import BASE_DIR, Config

from . import db_compat  # noqa: F401  (registers SQLite transaction listeners)
from .extensions import csrf, db, login_manager, migrate
from .utils import localdt, pack_label


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
    if app.config["APP_ENV"] == "production" and app.config["SECRET_KEY"] == Config.DEV_SECRET:
        raise RuntimeError("SECRET_KEY must be set when APP_ENV=production")
    os.makedirs(os.path.join(BASE_DIR, "instance"), exist_ok=True)
    if app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite"):
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"connect_args": {"timeout": 30}}
    else:
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"

    from .models import Admin

    @login_manager.user_loader
    def load_user(user_id):
        u = db.session.get(Admin, int(user_id))
        return u if u and u.is_active else None

    @login_manager.unauthorized_handler
    def unauthorized():
        if request.path.startswith("/api/"):
            return jsonify(ok=False, error="Please sign in again."), 401
        return redirect(url_for("auth.login", next=request.path))

    from .blueprints import register_blueprints
    register_blueprints(app)

    app.jinja_env.filters["localdt"] = localdt
    app.jinja_env.filters["pack"] = pack_label

    @app.context_processor
    def inject_nav():
        low = 0
        if current_user.is_authenticated:
            from .services.inventory import low_stock_count
            low = low_stock_count()
        return {"nav_low_count": low}

    @app.get("/healthz")
    def healthz():
        db.session.execute(db.text("SELECT 1"))
        return {"status": "ok"}

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def _err(code, msg):
        if request.path.startswith("/api/"):
            return jsonify(ok=False, error=msg), code
        return render_template("error.html", code=code, message=msg), code

    @app.errorhandler(CSRFError)
    def csrf_error(_e):
        return _err(400, "Your session expired. Refresh the page and try again.")

    @app.errorhandler(403)
    def forbidden(_e):
        return _err(403, "You do not have permission to do that.")

    @app.errorhandler(404)
    def not_found(_e):
        return _err(404, "That page does not exist.")

    @app.errorhandler(500)
    def server_error(_e):
        db.session.rollback()
        return _err(500, "Something went wrong. Nothing was changed.")

    from .cli import register_cli
    register_cli(app)
    return app
