import threading

import pytest

from conftest import admin_id


def _apply(app, vid, kind, qty, **kw):
    from app.services.stock import apply_movement
    with app.app_context():
        return apply_movement(variant_id=vid, kind=kind, quantity=qty, admin_id=admin_id(app), **kw)


def _qty(app, vid):
    from app.extensions import db
    from app.models import Inventory
    with app.app_context():
        db.session.expire_all()
        return Inventory.query.filter_by(variant_id=vid).one().quantity


def test_in_then_out_records_previous_and_new(app, variant):
    v = variant[1.0]
    r = _apply(app, v, "IN", 10)
    assert (r.transaction.previous_quantity, r.transaction.new_quantity) == (0, 10)
    r = _apply(app, v, "OUT", 3)
    assert (r.transaction.previous_quantity, r.transaction.new_quantity) == (10, 7)
    assert _qty(app, v) == 7


def test_negative_stock_rejected_and_unchanged(app, variant):
    from app.services.stock import InsufficientStock
    v = variant[1.0]
    _apply(app, v, "IN", 2)
    with pytest.raises(InsufficientStock):
        _apply(app, v, "OUT", 3)
    assert _qty(app, v) == 2


@pytest.mark.parametrize("bad", [0, -1, "abc", 1.5, None, True])
def test_bad_quantities_rejected(app, variant, bad):
    from app.services.stock import StockError
    with pytest.raises(StockError):
        _apply(app, variant[1.0], "IN", bad)


def test_same_reference_applies_once(app, variant):
    v = variant[1.0]
    a = _apply(app, v, "IN", 5, reference_id="abc123")
    b = _apply(app, v, "IN", 5, reference_id="abc123")
    assert not a.duplicate and b.duplicate
    assert _qty(app, v) == 5


def test_adjustment_needs_reason_and_keeps_history(app, variant):
    from app.models import StockTransaction
    from app.services.stock import ValidationFailed
    v = variant[1.0]
    _apply(app, v, "IN", 5)
    with pytest.raises(ValidationFailed):
        _apply(app, v, "ADJUST", 3)
    r = _apply(app, v, "ADJUST", 3, note="Recount")
    assert (r.transaction.previous_quantity, r.transaction.new_quantity, r.transaction.quantity) == (5, 3, 2)
    with app.app_context():
        assert StockTransaction.query.count() == 2  # IN + ADJUST; the rejected adjustment wrote nothing


def test_concurrent_outs_never_oversell(app, variant):
    v = variant[1.0]
    _apply(app, v, "IN", 5)
    results = []

    def worker():
        from app.services.stock import StockError
        try:
            _apply(app, v, "OUT", 1)
            results.append("ok")
        except StockError:
            results.append("rejected")

    threads = [threading.Thread(target=worker) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 5 and results.count("rejected") == 7
    assert _qty(app, v) == 0


def test_concurrent_same_reference_applies_once(app, variant):
    v = variant[1.0]
    out = []

    def worker():
        out.append(_apply(app, v, "IN", 4, reference_id="samekey").duplicate)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert out.count(False) == 1 and _qty(app, v) == 4


def test_inactive_variant_cannot_be_changed(app, variant):
    from app.extensions import db
    from app.models import ProductVariant
    from app.services.stock import ValidationFailed
    with app.app_context():
        db.session.get(ProductVariant, variant[1.0]).is_active = False
        db.session.commit()
    with pytest.raises(ValidationFailed):
        _apply(app, variant[1.0], "IN", 1)
