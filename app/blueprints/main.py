from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from sqlalchemy import select

from ..extensions import db
from ..models import BaseCode, Category, Product, ProductGroup, ProductVariant
from ..services import inventory as inv
from ..utils import admin_required, localdt

bp = Blueprint("main", __name__)


def dashboard_data():
    cats = db.session.scalars(select(Category).where(Category.is_active.is_(True))
                              .order_by(Category.sort_order, Category.name)).all()
    total = inv.pack_summary()
    return {"total": total, "variants": inv.variant_count(), "low": inv.low_stock_count(),
            "last_update": inv.last_update(),
            "cats": [{"c": c, "s": inv.pack_summary(category_id=c.id)} for c in cats]}


@bp.get("/")
@admin_required
def dashboard():
    return render_template("dashboard.html", d=dashboard_data(), low_rows=inv.variant_rows(low_only=True)[:6])


@bp.get("/api/dashboard")
@admin_required
def api_dashboard():
    d = dashboard_data()
    return jsonify(ok=True, cans=d["total"]["cans"], litres=d["total"]["litres"], variants=d["variants"],
                   low=d["low"], last_update=localdt(d["last_update"]),
                   cats=[{"id": x["c"].id, "cans": x["s"]["cans"], "litres": x["s"]["litres"],
                          "packs": {str(p["id"]): p["cans"] for p in x["s"]["packs"]}} for x in d["cats"]],
                   packs=[{"name": p["name"], "cans": p["cans"]} for p in d["total"]["packs"]])


def _product_cards(products):
    return [{"p": p, "s": inv.pack_summary(product_id=p.id),
             "codes": sum(1 for b in p.base_codes if b.is_active)} for p in products]


@bp.get("/category/<slug>")
@admin_required
def category(slug):
    c = db.session.scalar(select(Category).where(Category.slug == slug, Category.is_active.is_(True)))
    if not c:
        abort(404)
    groups = [g for g in c.groups if g.is_active] if c.uses_groups else []
    cards = [{"g": g, "s": inv.pack_summary(group_id=g.id),
              "n": sum(1 for p in g.products if p.is_active)} for g in groups]
    direct = [p for p in c.products if p.is_active and (not c.uses_groups or p.group_id is None)]
    return render_template("browse.html", c=c, group=None, group_cards=cards, product_cards=_product_cards(direct),
                           summary=inv.pack_summary(category_id=c.id))


@bp.get("/group/<int:group_id>")
@admin_required
def group(group_id):
    g = db.session.get(ProductGroup, group_id)
    if not g or not g.is_active:
        abort(404)
    prods = [p for p in g.products if p.is_active]
    return render_template("browse.html", c=g.category, group=g, group_cards=[], product_cards=_product_cards(prods),
                           summary=inv.pack_summary(group_id=g.id))


@bp.get("/product/<int:product_id>")
@admin_required
def product(product_id):
    p = db.session.get(Product, product_id)
    if not p or not p.is_active:
        abort(404)

    rows = inv.variant_rows(product_id=p.id)
    shown = {r.code for r in rows}
    empty = [b for b in p.base_codes if b.is_active and b.code not in shown]

    base_code_cards = []

    if not p.category.uses_groups:
        for b in p.base_codes:
            if not b.is_active:
                continue

            code_rows = inv.variant_rows(base_code_id=b.id)
            packs = {1: 0, 4: 0, 10: 0, 20: 0}

            for r in code_rows:
                for size in packs:
                    if abs(float(r.litres) - size) < 0.0005:
                        packs[size] += int(r.qty or 0)
                        break

            base_code_cards.append({
                "code": b.code,
                "image_filename": b.image_filename or p.image_filename,
                "packs": packs,
                "cans": sum(packs.values()),
            })

    return render_template(
        "product.html",
        p=p,
        rows=rows,
        empty_codes=empty,
        summary=inv.pack_summary(product_id=p.id),
        base_code_cards=base_code_cards,
    )


@bp.get("/search")
@admin_required
def search():
    q = request.args.get("q", "").strip()
    return render_template("search.html", q=q, rows=inv.search(q) if q else [])


@bp.get("/api/catalog")
@admin_required
def api_catalog():
    return jsonify(ok=True, variants=[
        {"id": r.variant_id, "category": r.category, "group": r.group, "product": r.product, "code": r.code,
         "pack": r.pack, "litres": r.litres, "qty": r.qty} for r in inv.variant_rows()])




@bp.get("/low-stock")
@admin_required
def low_stock():
    cat = request.args.get("category_id", type=int)
    prod = request.args.get("product_id", type=int)

    # Only genuinely low-stock variants
    low_rows = inv.variant_rows(
        category_id=cat,
        product_id=prod,
        low_only=True,
    )

    # Separate Interior and Exterior, then separate pack sizes
    sections = {
        "Interior": {1: [], 4: [], 10: [], 20: []},
        "Exterior": {1: [], 4: [], 10: [], 20: []},
    }

    # Keep any additional active categories too
    for c in db.session.scalars(
        select(Category)
        .where(Category.is_active.is_(True))
        .order_by(Category.name)
    ).all():
        if c.name not in sections:
            sections[c.name] = {1: [], 4: [], 10: [], 20: []}

    for r in low_rows:
        category_name = (r.category or "").strip()
        category_key = next(
            (name for name in sections if name.lower() == category_name.lower()),
            None,
        )

        if not category_key:
            continue

        litres = float(r.litres or 0)

        for size in (1, 4, 10, 20):
            if abs(litres - size) < 0.0005:
                sections[category_key][size].append(r)
                break

    cats = db.session.scalars(
        select(Category)
        .where(Category.is_active.is_(True))
        .order_by(Category.name)
    ).all()

    prods = db.session.scalars(
        select(Product)
        .where(Product.is_active.is_(True))
        .order_by(Product.name)
    ).all()

    return render_template(
        "low_stock.html",
        sections=sections,
        cats=cats,
        prods=prods,
        cat=cat,
        prod=prod,
    )


@bp.post("/variants/<int:variant_id>/threshold")
@admin_required
def threshold(variant_id):
    v = db.session.get(ProductVariant, variant_id)
    raw = request.form.get("minimum_stock", "").strip()
    if not v or not raw.isdigit() or int(raw) > 1_000_000:
        flash("Minimum stock must be a whole number (0 or more).", "danger")
    else:
        v.minimum_stock = int(raw)
        db.session.commit()
        flash("Minimum stock updated.", "success")
    return redirect(request.form.get("back") if (request.form.get("back") or "").startswith("/")
                    else url_for("main.low_stock"))
