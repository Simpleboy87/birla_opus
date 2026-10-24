from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user

from ..services import assistant as svc
from ..utils import admin_required

bp = Blueprint("assistant", __name__)


@bp.get("/assistant")
@admin_required
def page():
    return render_template("assistant.html")


@bp.post("/api/assistant/message")
@admin_required
def message():
    return jsonify(svc.handle_message(current_user, (request.get_json(silent=True) or {}).get("text", "")))


@bp.post("/api/assistant/confirm")
@admin_required
def confirm():
    return jsonify(svc.confirm(current_user, (request.get_json(silent=True) or {}).get("log_id")))


@bp.post("/api/assistant/cancel")
@admin_required
def cancel():
    return jsonify(svc.cancel(current_user, (request.get_json(silent=True) or {}).get("log_id")))
