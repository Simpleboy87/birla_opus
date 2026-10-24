import csv
import io
import re

import os
import uuid
from flask import Blueprint, Response, flash, redirect, render_template, request, url_for, current_app
from werkzeug.utils import secure_filename
from sqlalchemy import func, select

from ..extensions import db
from ..models import BaseCode, Category, Inventory, PackSize, Product, ProductGroup, ProductVariant
from ..services import inventory as inv
from ..services.stock import StockError, apply_movement
from ..utils import admin_required, pack_label, slugify
from flask_login import current_user


bp = Blueprint("admin", __name__, url_prefix="/admin")
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-_/]{0,39}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _back(default="admin.catalog", **kw):
    nxt = request.form.get("back", "")
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for(default, **kw))


def _name(field="name", maxlen=80):
    v = " ".join(request.form.get(field, "").split())
    return v[:maxlen]


def _unique_slug(name, exclude_id=None):
    base, n = slugify(name), 0
    while True:
        s = base if n == 0 else f"{base}-{n}"
        hit = db.session.scalar(select(Category.id).where(Category.slug == s))
        if hit is None or hit == exclude_id:
            return s
        n += 1


def _get_or_create_variant(base_code, pack, minimum=0):
    v = db.session.scalar(select(ProductVariant).where(ProductVariant.base_code_id == base_code.id,
                                                       ProductVariant.pack_size_id == pack.id))
    if v is None:
        v = ProductVariant(base_code_id=base_code.id, pack_size_id=pack.id, minimum_stock=minimum, is_active=True)
        v.inventory = Inventory(quantity=0)
        db.session.add(v)
        db.session.flush()
    return v


# ------------------------------------------------------------------ catalog
@bp.get("/catalog")
@admin_required
def catalog():
    from collections import defaultdict
    from ..services.inventory import variant_rows

    q = request.args.get("q", "").strip().lower()
    cats = db.session.scalars(
        select(Category).order_by(Category.sort_order, Category.name)
    ).all()

    # Aggregate stock by product and pack size.
    stock_by_product = defaultdict(dict)

    for row in variant_rows():
        product_stock = stock_by_product[row.product_id]
        pack_key = row.pack

        if pack_key not in product_stock:
            product_stock[pack_key] = {
                "name": row.pack,
                "litres": row.litres,
                "qty": 0
            }

        product_stock[pack_key]["qty"] += int(row.qty or 0)

    return render_template(
        "admin/catalog.html",
        cats=cats,
        q=q,
        stock_by_product=dict(stock_by_product)
    )


@bp.post("/category/add")
@admin_required
def category_add():
    name = _name()
    if not name:
        flash("Enter a category name.", "danger")
    elif db.session.scalar(select(Category.id).where(func.lower(Category.name) == name.lower())):
        flash("A category with that name already exists.", "danger")
    else:
        color = request.form.get("color", "")
        n = db.session.scalar(select(func.count(Category.id))) or 0
        db.session.add(Category(name=name, slug=_unique_slug(name), uses_groups=bool(request.form.get("uses_groups")),
                                color=color if COLOR_RE.match(color) else "#2447D8", sort_order=n + 1))
        db.session.commit()
        flash(f"Category '{name}' added.", "success")
    return _back()


@bp.post("/category/<int:cid>/edit")
@admin_required
def category_edit(cid):
    c = db.session.get(Category, cid)
    if not c:
        flash("Category not found.", "danger")
        return _back()
    if request.form.get("action") == "toggle":
        c.is_active = not c.is_active
        flash(f"'{c.name}' {'activated' if c.is_active else 'deactivated'}. History is kept.", "success")
    else:
        name = _name()
        clash = db.session.scalar(select(Category.id).where(func.lower(Category.name) == name.lower(), Category.id != cid))
        if not name or clash:
            flash("Enter a unique category name.", "danger")
            return _back()
        c.name, c.slug = name, _unique_slug(name, cid)
        color = request.form.get("color", "")
        if COLOR_RE.match(color):
            c.color = color
        c.uses_groups = bool(request.form.get("uses_groups"))
        flash("Category saved.", "success")
    db.session.commit()
    return _back()


@bp.post("/group/add")
@admin_required
def group_add():
    c = db.session.get(Category, request.form.get("category_id", type=int))
    name = _name()
    if not c or not name:
        flash("Choose a category and enter a group name.", "danger")
    elif db.session.scalar(select(ProductGroup.id).where(ProductGroup.category_id == c.id,
                                                         func.lower(ProductGroup.name) == name.lower())):
        flash("That group already exists in this category.", "danger")
    else:
        c.uses_groups = True
        db.session.add(ProductGroup(category_id=c.id, name=name, sort_order=len(c.groups) + 1))
        db.session.commit()
        flash(f"Group '{name}' added to {c.name}.", "success")
    return _back()


@bp.post("/group/<int:gid>/edit")
@admin_required
def group_edit(gid):
    g = db.session.get(ProductGroup, gid)
    if not g:
        flash("Group not found.", "danger")
        return _back()
    if request.form.get("action") == "toggle":
        g.is_active = not g.is_active
        flash(f"'{g.name}' {'activated' if g.is_active else 'deactivated'}.", "success")
    else:
        name = _name()
        clash = db.session.scalar(select(ProductGroup.id).where(
            ProductGroup.category_id == g.category_id, func.lower(ProductGroup.name) == name.lower(),
            ProductGroup.id != gid))
        if not name or clash:
            flash("Enter a unique group name.", "danger")
            return _back()
        g.name = name
        flash("Group saved.", "success")
    db.session.commit()
    return _back()


def _scope_ok(category_id, group_id):
    c = db.session.get(Category, category_id) if category_id else None
    if not c:
        return None, None, "Choose a category."
    g = None
    if group_id:
        g = db.session.get(ProductGroup, group_id)
        if not g or g.category_id != c.id:
            return None, None, "That group does not belong to the chosen category."
    elif c.uses_groups and any(x.is_active for x in c.groups):
        pass  # ungrouped products are allowed and shown directly under the category
    return c, g, None


def _product_clash(cid, gid, name, exclude=None):
    q = select(Product.id).where(Product.category_id == cid, func.lower(Product.name) == name.lower())
    q = q.where(Product.group_id == gid) if gid else q.where(Product.group_id.is_(None))
    if exclude:
        q = q.where(Product.id != exclude)
    return db.session.scalar(q) is not None


@bp.post("/product/add")
@admin_required
def product_add():
    name = _name(maxlen=120)
    c, g, err = _scope_ok(request.form.get("category_id", type=int), request.form.get("group_id", type=int))
    if err or not name:
        flash(err or "Enter a product name.", "danger")
    elif _product_clash(c.id, g.id if g else None, name):
        flash("That product already exists there.", "danger")
    else:
        p = Product(category_id=c.id, group_id=g.id if g else None, name=name,
                    description=(request.form.get("description") or "").strip()[:500] or None)
        db.session.add(p)
        db.session.commit()
        flash(f"Product '{name}' added. Now add its base codes.", "success")
        return redirect(url_for("admin.product", pid=p.id))
    return _back()




# ------------------------------------------------------------------ product images
@bp.post("/product/<int:pid>/image")
@admin_required
def product_image(pid):
    p = db.session.get(Product, pid)
    if not p:
        flash("Product not found.", "danger")
        return redirect(url_for("admin.catalog"))

    upload_dir = os.path.join(
        current_app.static_folder, "uploads", "products"
    )
    os.makedirs(upload_dir, exist_ok=True)

    old_name = p.image_filename

    if request.form.get("action") == "remove":
        p.image_filename = None
        db.session.commit()

        if old_name and secure_filename(old_name) == old_name:
            old_path = os.path.join(upload_dir, old_name)
            if os.path.isfile(old_path):
                os.remove(old_path)

        flash("Product image removed.", "success")
        return redirect(url_for("admin.product", pid=pid))

    image = request.files.get("image")
    if not image or not image.filename:
        flash("Please choose an image first.", "danger")
        return redirect(url_for("admin.product", pid=pid))

    ext = os.path.splitext(image.filename)[1].lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        flash("Use a JPG, JPEG, PNG or WebP image.", "danger")
        return redirect(url_for("admin.product", pid=pid))

    image.stream.seek(0, os.SEEK_END)
    size = image.stream.tell()
    image.stream.seek(0)

    if size <= 0 or size > 5 * 1024 * 1024:
        flash("Image must be smaller than 5 MB.", "danger")
        return redirect(url_for("admin.product", pid=pid))

    filename = uuid.uuid4().hex + ext
    image.save(os.path.join(upload_dir, filename))

    try:
        p.image_filename = filename
        db.session.commit()
    except Exception:
        db.session.rollback()
        saved_path = os.path.join(upload_dir, filename)
        if os.path.isfile(saved_path):
            os.remove(saved_path)
        raise

    if old_name and secure_filename(old_name) == old_name:
        old_path = os.path.join(upload_dir, old_name)
        if os.path.isfile(old_path):
            os.remove(old_path)

    flash("Product image uploaded successfully.", "success")
    return redirect(url_for("admin.product", pid=pid))

@bp.route("/product/<int:pid>", methods=["GET", "POST"])
@admin_required
def product(pid):
    p = db.session.get(Product, pid)
    if not p:
        flash("Product not found.", "danger")
        return redirect(url_for("admin.catalog"))
    if request.method == "POST":
        if request.form.get("action") == "toggle":
            p.is_active = not p.is_active
            db.session.commit()
            flash(f"'{p.name}' {'activated' if p.is_active else 'deactivated'}. Its history is kept.", "success")
        else:
            name = _name(maxlen=120)
            c, g, err = _scope_ok(request.form.get("category_id", type=int), request.form.get("group_id", type=int))
            if err or not name:
                flash(err or "Enter a product name.", "danger")
            elif _product_clash(c.id, g.id if g else None, name, exclude=p.id):
                flash("Another product already has that name there.", "danger")
            else:
                p.name, p.category_id, p.group_id = name, c.id, (g.id if g else None)
                p.description = (request.form.get("description") or "").strip()[:500] or None
                db.session.commit()
                flash("Product saved. Stock and history are unchanged.", "success")
        return redirect(url_for("admin.product", pid=pid))
    packs = db.session.scalars(select(PackSize).where(PackSize.is_active.is_(True)).order_by(PackSize.litres)).all()
    cats = db.session.scalars(select(Category).where(Category.is_active.is_(True)).order_by(Category.name)).all()
    variants = {(v.base_code_id, v.pack_size_id): v for b in p.base_codes for v in b.variants}
    qty = {v.id: (v.inventory.quantity if v.inventory else 0) for v in variants.values()}
    return render_template("admin/product.html", p=p, packs=packs, cats=cats, variants=variants, qty=qty)


@bp.post("/product/<int:pid>/basecode")
@admin_required
def basecode_add(pid):
    p = db.session.get(Product, pid)
    code = request.form.get("code", "").strip().upper()
    if not p or not CODE_RE.match(code):
        flash("Base code can use letters, numbers, - _ / (e.g. PB5, TLI1).", "danger")
    elif db.session.scalar(select(BaseCode.id).where(BaseCode.product_id == pid, BaseCode.code == code)):
        flash(f"{code} already exists for {p.name}.", "danger")
    else:
        db.session.add(BaseCode(product_id=pid, code=code))
        db.session.commit()
        flash(f"Base code {code} added. Tick the pack sizes that exist for it.", "success")
    return redirect(url_for("admin.product", pid=pid))

@bp.post("/basecode/<int:bid>/image")
@admin_required
def basecode_image(bid):
    b = db.session.get(BaseCode, bid)
    if not b:
        flash("Base code not found.", "danger")
        return redirect(url_for("admin.catalog"))

    upload_dir = os.path.join(current_app.static_folder, "uploads", "products")
    os.makedirs(upload_dir, exist_ok=True)
    old_name = b.image_filename

    if request.form.get("action") == "remove":
        b.image_filename = None
        db.session.commit()
        if old_name and secure_filename(old_name) == old_name:
            old_path = os.path.join(upload_dir, old_name)
            if os.path.isfile(old_path):
                os.remove(old_path)
        flash(f"Image removed for {b.code}.", "success")
        return redirect(url_for("admin.product", pid=b.product_id))

    image = request.files.get("image")
    if not image or not image.filename:
        flash("Please choose an image first.", "danger")
        return redirect(url_for("admin.product", pid=b.product_id))

    ext = os.path.splitext(image.filename)[1].lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        flash("Use JPG, JPEG, PNG or WebP.", "danger")
        return redirect(url_for("admin.product", pid=b.product_id))

    image.stream.seek(0, os.SEEK_END)
    size = image.stream.tell()
    image.stream.seek(0)
    if size <= 0 or size > 5 * 1024 * 1024:
        flash("Image must be smaller than 5 MB.", "danger")
        return redirect(url_for("admin.product", pid=b.product_id))

    filename = uuid.uuid4().hex + ext
    image.save(os.path.join(upload_dir, filename))
    try:
        b.image_filename = filename
        db.session.commit()
    except Exception:
        db.session.rollback()
        saved_path = os.path.join(upload_dir, filename)
        if os.path.isfile(saved_path):
            os.remove(saved_path)
        raise

    if old_name and secure_filename(old_name) == old_name:
        old_path = os.path.join(upload_dir, old_name)
        if os.path.isfile(old_path):
            os.remove(old_path)

    flash(f"Image uploaded for {b.code}.", "success")
    return redirect(url_for("admin.product", pid=b.product_id))


@bp.post("/basecode/<int:bid>/save")
@admin_required
def basecode_save(bid):
    b = db.session.get(BaseCode, bid)
    if not b:
        flash("Base code not found.", "danger")
        return redirect(url_for("admin.catalog"))
    action = request.form.get("action")
    if action == "toggle":
        b.is_active = not b.is_active
        flash(f"{b.code} {'activated' if b.is_active else 'deactivated'}.", "success")
    else:
        new = request.form.get("code", "").strip().upper()
        if new and new != b.code:
            if not CODE_RE.match(new) or db.session.scalar(select(BaseCode.id).where(
                    BaseCode.product_id == b.product_id, BaseCode.code == new, BaseCode.id != bid)):
                flash("Enter a unique, valid base code.", "danger")
                return redirect(url_for("admin.product", pid=b.product_id))
            b.code = new
        packs = db.session.scalars(select(PackSize).where(PackSize.is_active.is_(True))).all()
        for ps in packs:
            on = f"pk_{ps.id}" in request.form
            raw = request.form.get(f"min_{ps.id}", "0").strip()
            minimum = int(raw) if raw.isdigit() and int(raw) <= 1_000_000 else 0
            existing = db.session.scalar(select(ProductVariant).where(ProductVariant.base_code_id == b.id,
                                                                      ProductVariant.pack_size_id == ps.id))
            if on:
                v = _get_or_create_variant(b, ps, minimum)
                v.is_active, v.minimum_stock = True, minimum
            elif existing:
                existing.is_active = False
        flash(f"{b.code} saved.", "success")
    db.session.commit()
    return redirect(url_for("admin.product", pid=b.product_id))


# ------------------------------------------------------------------ pack sizes
@bp.route("/packs", methods=["GET", "POST"])
@admin_required
def packs():
    if request.method == "POST":
        if request.form.get("action") == "toggle":
            ps = db.session.get(PackSize, request.form.get("id", type=int))
            if ps:
                ps.is_active = not ps.is_active
                db.session.commit()
                flash("Pack size updated.", "success")
        else:
            try:
                litres = float(request.form.get("litres", ""))
                assert 0 < litres <= 1000
            except (ValueError, AssertionError):
                flash("Enter litres as a number between 0 and 1000.", "danger")
                return redirect(url_for("admin.packs"))
            if db.session.scalar(select(PackSize.id).where(func.abs(PackSize.litres - litres) < 0.0005)):
                flash("That pack size already exists.", "danger")
            else:
                db.session.add(PackSize(litres=litres, display_name=pack_label(litres)))
                db.session.commit()
                flash(f"{pack_label(litres)} added.", "success")
        return redirect(url_for("admin.packs"))
    return render_template("admin/packs.html",
                           packs=db.session.scalars(select(PackSize).order_by(PackSize.litres)).all())


# ------------------------------------------------------------------ CSV import / export
HEADER = ["category", "group", "product", "base_code", "pack_litres", "minimum_stock", "quantity"]


@bp.get("/export.csv")
@admin_required
def export_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(HEADER)
    for r in inv.variant_rows():
        w.writerow([r.category, r.group or "", r.product, r.code, f"{r.litres:g}", r.minimum_stock, r.qty])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=products-inventory.csv"})


@bp.route("/data", methods=["GET", "POST"])
@admin_required
def data():
    report = None
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename.lower().endswith(".csv"):
            flash("Choose a .csv file.", "danger")
        else:
            report = _import(f.read().decode("utf-8-sig", errors="replace"))
    return render_template("admin/data.html", header=HEADER, report=report)


def _import(text):
    done, errors = 0, []
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or not {"category", "product", "base_code", "pack_litres"} <= set(reader.fieldnames):
        return {"done": 0, "errors": ["Header must include: " + ", ".join(HEADER)]}
    for n, row in enumerate(reader, start=2):
        try:
            cat_name, grp_name = (row.get("category") or "").strip(), (row.get("group") or "").strip()
            prod_name, code = (row.get("product") or "").strip(), (row.get("base_code") or "").strip().upper()
            litres = float(row.get("pack_litres") or "")
            minimum = int(row.get("minimum_stock") or 0)
            qty = int(row.get("quantity") or 0)
            if not (cat_name and prod_name and CODE_RE.match(code) and 0 < litres <= 1000 and minimum >= 0 and qty >= 0):
                raise ValueError("missing or invalid value")
            c = db.session.scalar(select(Category).where(func.lower(Category.name) == cat_name.lower()))
            if not c:
                c = Category(name=cat_name, slug=_unique_slug(cat_name), uses_groups=bool(grp_name),
                             sort_order=(db.session.scalar(select(func.count(Category.id))) or 0) + 1)
                db.session.add(c)
                db.session.flush()
            g = None
            if grp_name:
                g = db.session.scalar(select(ProductGroup).where(ProductGroup.category_id == c.id,
                                                                 func.lower(ProductGroup.name) == grp_name.lower()))
                if not g:
                    g = ProductGroup(category_id=c.id, name=grp_name)
                    c.uses_groups = True
                    db.session.add(g)
                    db.session.flush()
            q = select(Product).where(Product.category_id == c.id, func.lower(Product.name) == prod_name.lower())
            q = q.where(Product.group_id == g.id) if g else q.where(Product.group_id.is_(None))
            p = db.session.scalar(q)
            if not p:
                p = Product(category_id=c.id, group_id=g.id if g else None, name=prod_name)
                db.session.add(p)
                db.session.flush()
            b = db.session.scalar(select(BaseCode).where(BaseCode.product_id == p.id, BaseCode.code == code))
            if not b:
                b = BaseCode(product_id=p.id, code=code)
                db.session.add(b)
                db.session.flush()
            ps = db.session.scalar(select(PackSize).where(func.abs(PackSize.litres - litres) < 0.0005))
            if not ps:
                ps = PackSize(litres=litres, display_name=pack_label(litres))
                db.session.add(ps)
                db.session.flush()
            v = _get_or_create_variant(b, ps, minimum)
            v.minimum_stock = minimum
            current = v.inventory.quantity if v.inventory else 0
            db.session.commit()
            if qty > current:  # opening/extra stock is recorded as an audited IN
                apply_movement(variant_id=v.id, kind="IN", quantity=qty - current, admin_id=current_user.id,
                               note="CSV import")
            done += 1
        except (ValueError, StockError) as e:
            db.session.rollback()
            errors.append(f"Line {n}: {getattr(e, 'message', e)}")
    return {"done": done, "errors": errors[:50]}
