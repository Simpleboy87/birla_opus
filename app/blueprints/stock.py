import csv
import io
import uuid
from datetime import timedelta

from flask import Blueprint, Response, abort, jsonify, render_template, request
from flask_login import current_user
from sqlalchemy import select

from ..extensions import db
from ..models import Admin, BaseCode, Category, PackSize, Product, ProductGroup, ProductVariant, StockTransaction
from ..services.stock import StockError, apply_movement
from ..utils import admin_required, local_day_start_utc, localdt, parse_date

bp = Blueprint("stock", __name__)
TITLES = {"in": "Stock IN", "out": "Stock OUT", "adjust": "Correct stock"}


@bp.get("/stock/<kind>")
@admin_required
def stock_form(kind):
    if kind not in TITLES:
        abort(404)
    return render_template("stock_form.html", kind=kind, title=TITLES[kind], ref=uuid.uuid4().hex,
                           preselect=request.args.get("variant", type=int))


@bp.post("/api/stock")
@admin_required
def api_stock():
    data = request.get_json(silent=True) or {}
    kind = str(data.get("kind", "")).upper()
    try:
        vid = int(data.get("variant_id"))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Choose a product, base code and pack size first."), 400
    try:
        res = apply_movement(variant_id=vid, kind=kind, quantity=data.get("quantity"), admin_id=current_user.id,
                             source="MANUAL", reference_id=data.get("reference_id"), note=data.get("note"))
    except StockError as e:
        return jsonify(ok=False, error=e.message, code=e.code), (409 if e.code == "insufficient_stock" else 400)
    t = res.transaction
    return jsonify(ok=True, duplicate=res.duplicate, transaction={
        "id": t.id, "type": t.transaction_type, "quantity": t.quantity, "previous": t.previous_quantity,
        "new": t.new_quantity, "reference": t.reference_id, "at": localdt(t.created_at)})


def _tx_query(args):
    q = (db.session.query(StockTransaction, Product.name.label("product"), BaseCode.code.label("code"),
                          PackSize.display_name.label("pack"), Category.name.label("category"),
                          ProductGroup.name.label("group"), Admin.username.label("admin"))
         .join(ProductVariant, StockTransaction.variant_id == ProductVariant.id)
         .join(BaseCode, ProductVariant.base_code_id == BaseCode.id)
         .join(PackSize, ProductVariant.pack_size_id == PackSize.id)
         .join(Product, BaseCode.product_id == Product.id)
         .join(Category, Product.category_id == Category.id)
         .outerjoin(ProductGroup, Product.group_id == ProductGroup.id)
         .join(Admin, StockTransaction.admin_id == Admin.id))
    d1, d2 = parse_date(args.get("from")), parse_date(args.get("to"))
    if d1:
        q = q.filter(StockTransaction.created_at >= local_day_start_utc(d1))
    if d2:
        q = q.filter(StockTransaction.created_at < local_day_start_utc(d2 + timedelta(days=1)))
    for field, col in (("category_id", Category.id), ("group_id", ProductGroup.id), ("product_id", Product.id),
                       ("pack_id", PackSize.id), ("admin_id", Admin.id)):
        val = args.get(field, type=int)
        if val:
            q = q.filter(col == val)
    if args.get("code"):
        q = q.filter(BaseCode.code.ilike(args["code"].strip()))
    if args.get("type") in ("IN", "OUT", "ADJUST"):
        q = q.filter(StockTransaction.transaction_type == args["type"])
    if args.get("source") in ("MANUAL", "AI"):
        q = q.filter(StockTransaction.source == args["source"])
    return q.order_by(StockTransaction.created_at.desc(), StockTransaction.id.desc())


@bp.get("/history")
@admin_required
def history():
    page = max(request.args.get("page", 1, type=int), 1)
    size = 50
    q = _tx_query(request.args)
    total = q.count()
    rows = q.offset((page - 1) * size).limit(size).all()
    lists = {"cats": db.session.scalars(select(Category).order_by(Category.name)).all(),
             "groups": db.session.scalars(select(ProductGroup).order_by(ProductGroup.name)).all(),
             "prods": db.session.scalars(select(Product).order_by(Product.name)).all(),
             "packs": db.session.scalars(select(PackSize).order_by(PackSize.litres)).all(),
             "admins": db.session.scalars(select(Admin).order_by(Admin.username)).all()}
    args = {k: v for k, v in request.args.items() if k != "page" and v}
    return render_template("history.html", rows=rows, total=total, page=page, pages=max((total + size - 1) // size, 1),
                           args=args, **lists)


@bp.get("/history/<int:tx_id>")
@admin_required
def history_detail(tx_id):
    row = _tx_query(request.args).filter(StockTransaction.id == tx_id).first()
    if not row:
        abort(404)
    return render_template("history_detail.html", r=row)


@bp.get("/history.csv")
@admin_required
def history_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Category", "Group", "Product", "Base code", "Pack", "Action", "Quantity", "Previous",
                "New", "Admin", "Source", "Reference", "Note"])
    for r in _tx_query(request.args).all():
        t = r.StockTransaction
        w.writerow([localdt(t.created_at, "%Y-%m-%d %H:%M"), r.category, r.group or "", r.product, r.code, r.pack,
                    t.transaction_type, t.quantity, t.previous_quantity, t.new_quantity, r.admin, t.source,
                    t.reference_id, t.note or ""])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=stock-history.csv"})
