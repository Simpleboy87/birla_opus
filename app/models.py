from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy import CheckConstraint, UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Admin(UserMixin, db.Model):
    __tablename__ = "admins"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="admin")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)


class Category(db.Model):
    __tablename__ = "categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    slug = db.Column(db.String(90), nullable=False, unique=True)
    uses_groups = db.Column(db.Boolean, nullable=False, default=False)
    color = db.Column(db.String(7), nullable=False, default="#2447D8")
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    groups = db.relationship("ProductGroup", backref="category",
                             order_by="ProductGroup.sort_order, ProductGroup.name")
    products = db.relationship("Product", backref="category", order_by="Product.name")


class ProductGroup(db.Model):
    __tablename__ = "product_groups"
    __table_args__ = (UniqueConstraint("category_id", "name", name="uq_group_category_name"),)
    id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class Product(db.Model):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("category_id", "group_id", "name", name="uq_product_scope_name"),)
    id = db.Column(db.Integer, primary_key=True)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id"), nullable=False, index=True)
    group_id = db.Column(db.Integer, db.ForeignKey("product_groups.id"), nullable=True, index=True)
    name = db.Column(db.String(120), nullable=False, index=True)
    description = db.Column(db.Text)
    image_filename = db.Column(db.String(255), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    group = db.relationship("ProductGroup", backref="products")
    base_codes = db.relationship("BaseCode", backref="product", order_by="BaseCode.code")


class BaseCode(db.Model):
    __tablename__ = "base_codes"
    __table_args__ = (UniqueConstraint("product_id", "code", name="uq_basecode_product_code"),)
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False, index=True)
    code = db.Column(db.String(40), nullable=False, index=True)
    image_filename = db.Column(db.String(255), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class PackSize(db.Model):
    __tablename__ = "pack_sizes"
    id = db.Column(db.Integer, primary_key=True)
    litres = db.Column(db.Float, nullable=False, unique=True)
    display_name = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class ProductVariant(db.Model):
    __tablename__ = "product_variants"
    __table_args__ = (UniqueConstraint("base_code_id", "pack_size_id", name="uq_variant_code_pack"),
                      CheckConstraint("minimum_stock >= 0", name="ck_variant_min_nonneg"))
    id = db.Column(db.Integer, primary_key=True)
    base_code_id = db.Column(db.Integer, db.ForeignKey("base_codes.id"), nullable=False, index=True)
    pack_size_id = db.Column(db.Integer, db.ForeignKey("pack_sizes.id"), nullable=False, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    minimum_stock = db.Column(db.Integer, nullable=False, default=0)
    base_code = db.relationship("BaseCode", backref="variants")
    pack_size = db.relationship("PackSize")
    inventory = db.relationship("Inventory", uselist=False, backref="variant", cascade="all, delete-orphan")


class Inventory(db.Model):
    __tablename__ = "inventory"
    __table_args__ = (CheckConstraint("quantity >= 0", name="ck_inventory_qty_nonneg"),)
    id = db.Column(db.Integer, primary_key=True)
    variant_id = db.Column(db.Integer, db.ForeignKey("product_variants.id"), nullable=False, unique=True)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class StockTransaction(db.Model):
    """Append-only ledger. Corrections are new ADJUST rows; rows are never edited or deleted."""
    __tablename__ = "stock_transactions"
    __table_args__ = (
        CheckConstraint("transaction_type IN ('IN','OUT','ADJUST')", name="ck_tx_type"),
        CheckConstraint("quantity > 0", name="ck_tx_qty_positive"),
        CheckConstraint("new_quantity >= 0 AND previous_quantity >= 0", name="ck_tx_nonneg"),
        db.Index("ix_tx_variant_created", "variant_id", "created_at"),
    )
    id = db.Column(db.Integer, primary_key=True)
    variant_id = db.Column(db.Integer, db.ForeignKey("product_variants.id"), nullable=False, index=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("admins.id"), nullable=False, index=True)
    transaction_type = db.Column(db.String(10), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)  # always positive; direction = new - previous
    previous_quantity = db.Column(db.Integer, nullable=False)
    new_quantity = db.Column(db.Integer, nullable=False)
    source = db.Column(db.String(10), nullable=False, default="MANUAL")
    reference_id = db.Column(db.String(64), nullable=False, unique=True)  # idempotency key
    note = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    variant = db.relationship("ProductVariant")
    admin = db.relationship("Admin")

    @property
    def delta(self):
        return self.new_quantity - self.previous_quantity


class AICommandLog(db.Model):
    __tablename__ = "ai_command_logs"
    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("admins.id"), nullable=False, index=True)
    original_command = db.Column(db.Text, nullable=False)
    engine = db.Column(db.String(10))
    parsed_action = db.Column(db.String(20))
    parsed_parameters = db.Column(db.Text)
    status = db.Column(db.String(24), nullable=False, index=True)
    message = db.Column(db.Text)
    transaction_id = db.Column(db.Integer, db.ForeignKey("stock_transactions.id"))
    idempotency_key = db.Column(db.String(64), unique=True)
    expires_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    executed_at = db.Column(db.DateTime)
