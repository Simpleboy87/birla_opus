import pytest

from conftest import admin_id


def test_every_admin_route_requires_login(app):
    c = app.test_client()
    for path in ("/", "/history", "/reports", "/admin/catalog", "/assistant", "/stock/in", "/low-stock"):
        r = c.get(path)
        assert r.status_code == 302 and "/login" in r.headers["Location"], path
    for path in ("/api/dashboard", "/api/catalog"):
        assert c.get(path).status_code == 401
    assert c.post("/api/stock", json={"kind": "IN", "variant_id": 1, "quantity": 1}).status_code == 401
    assert c.post("/api/assistant/message", json={"text": "add pb5 1l 1"}).status_code == 401


def test_csrf_is_enforced_when_enabled(app):
    app.config["WTF_CSRF_ENABLED"] = True
    c = app.test_client()
    assert c.post("/login", data={"username": "owner", "password": "correct-horse-1"}).status_code == 400


def test_login_wrong_password(app):
    r = app.test_client().post("/login", data={"username": "owner", "password": "nope"})
    assert r.status_code == 200 and b"Wrong username or password" in r.data


def test_dashboard_is_calculated_from_db(app, client, variant):
    for kind, vid, qty in (("IN", variant[1.0], 3), ("IN", variant[4.0], 10)):
        assert client.post("/api/stock", json={"kind": kind, "variant_id": vid, "quantity": qty}).get_json()["ok"]
    d = client.get("/api/dashboard").get_json()
    assert d["cans"] == 13 and d["litres"] == 43.0   # 3x1 + 10x4, not 13 L
    ext = [c for c in d["cats"] if c["cans"]][0]
    assert ext["cans"] == 13
    assert client.get("/").status_code == 200


def test_unconfigured_combinations_are_not_listed(app, client, variant):
    rows = client.get("/api/catalog").get_json()["variants"]
    assert sorted(r["pack"] for r in rows) == ["1 L", "4 L"]          # no 10 L / 20 L invented


def test_api_out_insufficient_and_duplicate(app, client, variant):
    v = variant[1.0]
    client.post("/api/stock", json={"kind": "IN", "variant_id": v, "quantity": 2})
    r = client.post("/api/stock", json={"kind": "OUT", "variant_id": v, "quantity": 5})
    assert r.status_code == 409 and not r.get_json()["ok"]
    a = client.post("/api/stock", json={"kind": "IN", "variant_id": v, "quantity": 1, "reference_id": "k1"}).get_json()
    b = client.post("/api/stock", json={"kind": "IN", "variant_id": v, "quantity": 1, "reference_id": "k1"}).get_json()
    assert not a["duplicate"] and b["duplicate"] and b["transaction"]["new"] == 3


def test_low_stock_threshold(app, client, variant):
    client.post("/api/stock", json={"kind": "IN", "variant_id": variant[1.0], "quantity": 3})  # min 5
    d = client.get("/api/dashboard").get_json()
    assert d["low"] == 2  # 1 L (3 <= 5) and 4 L (0 <= 5) are both at or below their minimum
    assert b"PB5" in client.get("/low-stock").data


def test_history_filters_and_csv(app, client, variant):
    client.post("/api/stock", json={"kind": "IN", "variant_id": variant[1.0], "quantity": 4})
    assert b"PB5" in client.get("/history?type=IN&code=PB5").data
    assert b"OUT" not in client.get("/history.csv?type=IN").data.split(b"\n", 1)[1]
    assert client.get("/history.csv").mimetype == "text/csv"


def test_search(app, client, variant):
    for q in ("PB5", "power bright", "exterior economy", "4 L"):
        assert b"PB5" in client.get("/search", query_string={"q": q}).data, q


def test_admin_cannot_create_duplicate_base_code(app, client, variant):
    from app.models import Product
    with app.app_context():
        pid = Product.query.filter_by(name="Power Bright").first().id
    client.post(f"/admin/product/{pid}/basecode", data={"code": "pb5"}, follow_redirects=True)
    from app.models import BaseCode
    with app.app_context():
        assert BaseCode.query.filter_by(product_id=pid, code="PB5").count() == 1


def test_renaming_product_keeps_stock_and_history(app, client, variant):
    from app.models import Product
    client.post("/api/stock", json={"kind": "IN", "variant_id": variant[1.0], "quantity": 4})
    with app.app_context():
        p = Product.query.filter_by(name="Power Bright").first()
        pid, cid, gid = p.id, p.category_id, p.group_id
    client.post(f"/admin/product/{pid}", data={"name": "Power Bright Plus", "category_id": cid, "group_id": gid})
    assert b"Power Bright Plus" in client.get("/history").data
    assert client.get("/api/catalog").get_json()["variants"][0]["qty"] == 4


def test_csv_import_creates_structure_and_audited_stock(app, client):
    import io
    csv_text = "category,group,product,base_code,pack_litres,minimum_stock,quantity\nOil Paints,,Sparkle Gloss,SP1,1,4,15\n"
    client.post("/admin/data", data={"file": (io.BytesIO(csv_text.encode()), "x.csv")}, content_type="multipart/form-data")
    rows = client.get("/api/catalog").get_json()["variants"]
    assert [(r["code"], r["pack"], r["qty"]) for r in rows] == [("SP1", "1 L", 15)]
    assert b"CSV import" in client.get("/history/1").data


def test_seed_has_no_fake_stock_or_codes(app):
    from app.models import BaseCode, Inventory, Product
    with app.app_context():
        assert BaseCode.query.count() == 0 and Inventory.query.count() == 0
        names = {p.name for p in Product.query.all()}
        assert {"Power Bright", "Neo Star", "True Vision", "Sparkle Gloss", "Satin Gloss"} <= names


# ------------------------------------------------------------------ AI assistant
def _say(client, text):
    return client.post("/api/assistant/message", json={"text": text}).get_json()


def test_ai_flow_preview_confirm_and_double_confirm(app, client, variant):
    r = _say(client, "Add PB5 4 litre 10 cans")
    assert r["type"] == "confirm" and ["Stock after", "10 cans"] in r["preview"]
    from app.models import StockTransaction
    with app.app_context():
        assert StockTransaction.query.count() == 0                     # nothing changed before confirming
    ok = client.post("/api/assistant/confirm", json={"log_id": r["log_id"]}).get_json()
    again = client.post("/api/assistant/confirm", json={"log_id": r["log_id"]}).get_json()
    assert ok["type"] == "result" and "Current stock: 10" in ok["message"]
    assert "already recorded" in again["message"]
    assert client.get("/api/catalog").get_json()["variants"][1]["qty"] == 10
    with app.app_context():
        t = StockTransaction.query.one()
        assert t.source == "AI" and t.admin_id == admin_id(app)


def test_ai_never_guesses(app, client, variant):
    assert _say(client, "Add ZZ9 1L 3 cans")["type"] == "error"                 # unknown base code
    assert _say(client, "Add PB5 3 cans")["type"] == "clarify"                  # missing pack
    assert _say(client, "Add PB5 10L 3 cans")["type"] == "error"                # variant not configured
    assert _say(client, "Add PB5 1L cans")["type"] == "clarify"                 # missing quantity
    assert _say(client, "Add PB5 1L 0 cans")["type"] == "clarify"
    assert _say(client, "PB5 1L ke 3 can out karo")["type"] == "error"         # would go negative


def test_ai_same_code_in_two_products_asks(app, client, variant):
    from app.extensions import db
    from app.models import BaseCode, Inventory, PackSize, Product, ProductVariant
    with app.app_context():
        p2 = Product.query.filter_by(name="Neo Star").first()
        bc = BaseCode(product_id=p2.id, code="PB5")
        db.session.add(bc)
        db.session.flush()
        v = ProductVariant(base_code_id=bc.id, pack_size_id=PackSize.query.filter_by(litres=1.0).first().id)
        v.inventory = Inventory(quantity=0)
        db.session.add(v)
        db.session.commit()
    r = _say(client, "Add PB5 1L 2 cans")
    assert r["type"] == "clarify" and len(r["options"]) == 2
    r2 = _say(client, r["options"][0]["text"])
    assert r2["type"] == "confirm"


def test_ai_read_only_queries_do_not_change_stock(app, client, variant):
    client.post("/api/stock", json={"kind": "IN", "variant_id": variant[1.0], "quantity": 7})
    r = _say(client, "PB5 1L ka kitna stock hai?")
    assert r["type"] == "info" and "7 can" in r["message"]
    r = _say(client, "Exterior economy me total stock kitna hai?")
    assert "Exterior / Economy" in r["message"] and "7 cans" in r["message"]
    r = _say(client, "Power Bright ke saare base aur stock dikhao")
    assert r["type"] == "info" and len(r["table"]["rows"]) == 2
    from app.models import StockTransaction
    with app.app_context():
        assert StockTransaction.query.count() == 1


def test_ai_unavailable_falls_back_to_rules(app, client, variant):
    app.config["AI_API_KEY"] = "bad"
    app.config["AI_API_URL"] = "http://127.0.0.1:9/v1/messages"
    app.config["AI_TIMEOUT"] = 1
    assert _say(client, "Add PB5 4 litre 10 cans")["type"] == "confirm"
    assert client.post("/api/stock", json={"kind": "IN", "variant_id": variant[1.0], "quantity": 1}).get_json()["ok"]


def test_ai_confirm_belongs_to_the_admin_who_asked(app, client, variant):
    from app.cli import make_admin
    with app.app_context():
        make_admin("second", "another-pass-1")
    r = _say(client, "Add PB5 4 litre 1 can")
    other = app.test_client()
    other.post("/login", data={"username": "second", "password": "another-pass-1"})
    assert other.post("/api/assistant/confirm", json={"log_id": r["log_id"]}).get_json()["type"] == "error"
