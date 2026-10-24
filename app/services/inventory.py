"""Read-side queries. Every number shown anywhere is calculated here from the database."""
import re

from sqlalchemy import func, or_, select

from ..extensions import db
from ..models import (BaseCode, Category, Inventory, PackSize, Product, ProductGroup, ProductVariant,
                      StockTransaction)

QTY = func.coalesce(Inventory.quantity, 0)


def _scoped(*cols):
    """Only valid (configured + active at every level) variants."""
    return (select(*cols).select_from(ProductVariant)
            .join(BaseCode, BaseCode.id == ProductVariant.base_code_id)
            .join(PackSize, PackSize.id == ProductVariant.pack_size_id)
            .join(Product, Product.id == BaseCode.product_id)
            .join(Category, Category.id == Product.category_id)
            .outerjoin(ProductGroup, ProductGroup.id == Product.group_id)
            .outerjoin(Inventory, Inventory.variant_id == ProductVariant.id)
            .where(ProductVariant.is_active.is_(True), BaseCode.is_active.is_(True),
                   PackSize.is_active.is_(True), Product.is_active.is_(True), Category.is_active.is_(True),
                   or_(ProductGroup.id.is_(None), ProductGroup.is_active.is_(True))))


def _filters(stmt, category_id=None, group_id=None, product_id=None):
    if category_id:
        stmt = stmt.where(Category.id == category_id)
    if group_id:
        stmt = stmt.where(ProductGroup.id == group_id)
    if product_id:
        stmt = stmt.where(Product.id == product_id)
    return stmt


def pack_summary(category_id=None, group_id=None, product_id=None):
    """Cans per pack size, total cans, and total litres = sum(cans x pack litres)."""
    stmt = _filters(_scoped(PackSize.id, func.sum(QTY)).group_by(PackSize.id), category_id, group_id, product_id)
    by_pack = {pid: int(c or 0) for pid, c in db.session.execute(stmt).all()}
    packs = db.session.scalars(select(PackSize).where(PackSize.is_active.is_(True)).order_by(PackSize.litres)).all()
    rows = [{"id": p.id, "name": p.display_name, "litres": p.litres, "cans": by_pack.get(p.id, 0)} for p in packs]
    return {"packs": rows, "cans": sum(r["cans"] for r in rows),
            "litres": round(sum(r["cans"] * r["litres"] for r in rows), 2)}


def variant_count():
    return db.session.scalar(_scoped(func.count(ProductVariant.id))) or 0


def last_update():
    return db.session.scalar(select(func.max(StockTransaction.created_at)))


def low_stock_count():
    stmt = _scoped(func.count(ProductVariant.id)).where(ProductVariant.minimum_stock > 0,
                                                       QTY <= ProductVariant.minimum_stock)
    return db.session.scalar(stmt) or 0


def variant_rows(category_id=None, group_id=None, product_id=None, product_ids=None, code=None,
                 pack_litres=None, pack_id=None, base_code_id=None, low_only=False):
    last = (select(StockTransaction.variant_id.label("vid"),
                   func.max(StockTransaction.created_at).label("last_move"))
            .group_by(StockTransaction.variant_id).subquery())
    stmt = _scoped(
        ProductVariant.id.label("variant_id"), Category.id.label("category_id"), Category.name.label("category"),
        ProductGroup.id.label("group_id"), ProductGroup.name.label("group"),
        Product.id.label("product_id"), Product.name.label("product"),
        BaseCode.id.label("base_code_id"), BaseCode.code.label("code"),
        PackSize.id.label("pack_id"), PackSize.display_name.label("pack"), PackSize.litres.label("litres"),
        QTY.label("qty"), ProductVariant.minimum_stock.label("minimum_stock"), last.c.last_move.label("last_move"),
    ).outerjoin(last, last.c.vid == ProductVariant.id)
    stmt = _filters(stmt, category_id, group_id, product_id)
    if product_ids:
        stmt = stmt.where(Product.id.in_(product_ids))
    if code:
        stmt = stmt.where(func.upper(BaseCode.code) == code.upper())
    if pack_litres is not None:
        stmt = stmt.where(func.abs(PackSize.litres - pack_litres) < 0.0005)
    if pack_id:
        stmt = stmt.where(PackSize.id == pack_id)
    if base_code_id:
        stmt = stmt.where(BaseCode.id == base_code_id)
    if low_only:
        stmt = stmt.where(ProductVariant.minimum_stock > 0, QTY <= ProductVariant.minimum_stock)
    stmt = stmt.order_by(Category.sort_order, Category.name, ProductGroup.name, Product.name, BaseCode.code,
                         PackSize.litres)
    return db.session.execute(stmt).all()


def aggregate(rows, key):
    """Group variant rows in Python; litres are always cans x pack litres."""
    out = {}
    for r in rows:
        k = key(r)
        d = out.setdefault(k, {"cans": 0, "litres": 0.0, "variants": 0})
        d["cans"] += r.qty
        d["litres"] += r.qty * r.litres
        d["variants"] += 1
    for d in out.values():
        d["litres"] = round(d["litres"], 2)
    return out


def search(q):
    """Product name, base code, category, group, pack size (e.g. 'PB5', 'Exterior Economy', '4 L')."""
    q = (q or "").strip().lower()
    pack = None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:ltrs?|litres?|liters?|lit|l)\b", q)
    if m:
        pack = float(m.group(1))
        q = (q[:m.start()] + " " + q[m.end():]).strip()
    rows = variant_rows(pack_litres=pack)
    words = q.split()

    def hit(r):
        hay = " ".join(str(x or "") for x in (r.product, r.code, r.category, r.group)).lower()
        return all(w in hay for w in words)
    return [r for r in rows if hit(r)]
