import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


@pytest.fixture()
def app():
    from app import create_app
    from app.extensions import db
    from app.cli import make_admin, seed_catalog
    path = tempfile.mktemp(suffix=".db")
    app = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite:///" + path, "TESTING": True,
                      "WTF_CSRF_ENABLED": False, "SECRET_KEY": "test", "AI_API_KEY": None})
    with app.app_context():
        db.create_all()
        seed_catalog()
        make_admin("owner", "correct-horse-1")
    yield app
    with app.app_context():
        db.session.remove()
        db.engine.dispose()
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except OSError:
            pass


@pytest.fixture()
def variant(app):
    """Power Bright / PB5 / 1 L and 4 L, both with zero stock (nothing is seeded)."""
    from app.extensions import db
    from app.models import BaseCode, Inventory, PackSize, Product, ProductVariant
    with app.app_context():
        p = Product.query.filter_by(name="Power Bright").first()
        bc = BaseCode(product_id=p.id, code="PB5")
        db.session.add(bc)
        db.session.flush()
        ids = {}
        for litres in (1.0, 4.0):
            ps = PackSize.query.filter_by(litres=litres).first()
            v = ProductVariant(base_code_id=bc.id, pack_size_id=ps.id, minimum_stock=5)
            v.inventory = Inventory(quantity=0)
            db.session.add(v)
            db.session.flush()
            ids[litres] = v.id
        db.session.commit()
        return ids


@pytest.fixture()
def client(app):
    c = app.test_client()
    c.post("/login", data={"username": "owner", "password": "correct-horse-1"})
    return c


def admin_id(app):
    from app.models import Admin
    with app.app_context():
        return Admin.query.filter_by(username="owner").first().id
