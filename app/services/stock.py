"""The ONLY code path that changes inventory (manual screens and the AI assistant both use it)."""
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import (BaseCode, Category, Inventory, Product, ProductGroup, ProductVariant,
                      StockTransaction, utcnow)

MAX_QTY = 1_000_000


class StockError(Exception):
    code = "invalid"

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class ValidationFailed(StockError):
    code = "invalid"


class InsufficientStock(StockError):
    code = "insufficient_stock"


@dataclass
class StockResult:
    transaction: StockTransaction
    duplicate: bool = False


def _as_int(value, field="Quantity"):
    if isinstance(value, bool) or value is None:
        raise ValidationFailed(f"{field} must be a whole number.")
    if isinstance(value, str):
        value = value.strip()
        if not value.lstrip("-").isdigit():
            raise ValidationFailed(f"{field} must be a whole number.")
    elif not isinstance(value, int):
        raise ValidationFailed(f"{field} must be a whole number.")
    n = int(value)
    if n > MAX_QTY:
        raise ValidationFailed(f"{field} is too large.")
    return n


def _existing(reference_id):
    return db.session.scalar(select(StockTransaction).where(StockTransaction.reference_id == reference_id))


def _lock_inventory(variant_id):
    """PostgreSQL: row lock with FOR UPDATE. SQLite: the write lock is already held because
    every SQLite transaction begins with BEGIN IMMEDIATE (see db_compat.py)."""
    stmt = select(Inventory).where(Inventory.variant_id == variant_id)
    if db.engine.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    return db.session.scalar(stmt)


def _check_variant_usable(variant_id):
    v = db.session.get(ProductVariant, variant_id)
    if v is None:
        raise ValidationFailed("That product variant does not exist.")
    bc = db.session.get(BaseCode, v.base_code_id)
    p = db.session.get(Product, bc.product_id)
    cat = db.session.get(Category, p.category_id)
    grp = db.session.get(ProductGroup, p.group_id) if p.group_id else None
    if not (v.is_active and bc.is_active and p.is_active and cat.is_active and (grp is None or grp.is_active)
            and v.pack_size.is_active):
        raise ValidationFailed("That variant is switched off. Activate it in Admin > Products first.")
    return v


def apply_movement(*, variant_id, kind, quantity, admin_id, source="MANUAL", reference_id=None, note=None):
    """kind: IN | OUT | ADJUST. For ADJUST, `quantity` is the new counted quantity (>= 0).

    Atomic: inventory update and ledger row commit together or not at all.
    Idempotent: repeating a reference_id returns the original transaction (duplicate=True).
    """
    kind = (kind or "").upper()
    if kind not in ("IN", "OUT", "ADJUST"):
        raise ValidationFailed("Unknown stock action.")
    if source not in ("MANUAL", "AI"):
        raise ValidationFailed("Unknown source.")
    qty = _as_int(quantity)
    if kind == "ADJUST":
        if qty < 0:
            raise ValidationFailed("Counted quantity cannot be negative.")
        if not (note or "").strip():
            raise ValidationFailed("Enter a reason for the adjustment.")
    elif qty <= 0:
        raise ValidationFailed("Quantity must be at least 1 can.")
    reference_id = (reference_id or uuid.uuid4().hex)[:64]
    note = (note or "").strip()[:500] or None

    dup = _existing(reference_id)
    if dup:
        db.session.rollback()
        return StockResult(dup, duplicate=True)
    try:
        _check_variant_usable(variant_id)
        inv = _lock_inventory(variant_id)
        if inv is None:
            inv = Inventory(variant_id=variant_id, quantity=0)
            db.session.add(inv)
            db.session.flush()
        prev = inv.quantity
        if kind == "IN":
            new = prev + qty
        elif kind == "OUT":
            if prev < qty:
                raise InsufficientStock(f"Only {prev} can(s) in stock; cannot take out {qty}. Nothing was changed.")
            new = prev - qty
        else:
            new = qty
            if new == prev:
                raise ValidationFailed(f"Stock is already {prev}. Nothing to adjust.")
        inv.quantity = new
        inv.updated_at = utcnow()
        tx = StockTransaction(variant_id=variant_id, admin_id=admin_id, transaction_type=kind,
                              quantity=abs(new - prev), previous_quantity=prev, new_quantity=new,
                              source=source, reference_id=reference_id, note=note)
        db.session.add(tx)
        db.session.commit()
        return StockResult(tx)
    except IntegrityError:
        db.session.rollback()
        dup = _existing(reference_id)
        if dup:  # two requests raced with the same key: the loser reports the winner
            return StockResult(dup, duplicate=True)
        raise
    except Exception:
        db.session.rollback()
        raise
