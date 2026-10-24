import os

import click
from sqlalchemy import select

from .extensions import db
from .models import Admin, Category, PackSize, Product, ProductGroup
from .utils import pack_label, slugify

COLORS = {"Exterior": "#D9532B", "Interior": "#2447D8", "Oil Paints": "#A8741A", "WaterProof": "#0C8F9C",
          "Primer": "#6B4FD8"}
# Names only. No base codes and no stock quantities are ever seeded.
SEED = [
    ("Exterior", True, {"Economy": ["Power Bright", "Alfa Power Bright", "Power Bright Shine",
                                    "Alfa Power Bright Shine"],
                        "Premium": ["Neo Star", "Neo Star Shine", "Alfa Neo Star", "Alfa Neo Star Shine"],
                        "Luxury": ["True Life", "True Look", "True Flex", "True Vision"]}),
    ("Interior", True, {"Economy": [], "Premium": [], "Luxury": []}),
    ("Oil Paints", False, ["Sparkle Gloss", "Satin Gloss"]),
    ("WaterProof", False, []),
    ("Primer", False, []),
]


def seed_catalog():
    for litres in (1, 4, 10, 20):
        if not db.session.scalar(select(PackSize).where(PackSize.litres == float(litres))):
            db.session.add(PackSize(litres=float(litres), display_name=pack_label(litres)))
    for i, (name, grouped, content) in enumerate(SEED, start=1):
        c = db.session.scalar(select(Category).where(Category.name == name))
        if not c:
            c = Category(name=name, slug=slugify(name), uses_groups=grouped, color=COLORS[name], sort_order=i)
            db.session.add(c)
            db.session.flush()
        pairs = [(g, ps) for g, ps in content.items()] if grouped else [(None, content)]
        for gname, products in pairs:
            g = None
            if gname:
                g = db.session.scalar(select(ProductGroup).where(ProductGroup.category_id == c.id,
                                                                 ProductGroup.name == gname))
                if not g:
                    g = ProductGroup(category_id=c.id, name=gname, sort_order=len(c.groups) + 1)
                    db.session.add(g)
                    db.session.flush()
            for pname in products:
                q = select(Product).where(Product.category_id == c.id, Product.name == pname)
                q = q.where(Product.group_id == g.id) if g else q.where(Product.group_id.is_(None))
                if not db.session.scalar(q):
                    db.session.add(Product(category_id=c.id, group_id=g.id if g else None, name=pname))
    db.session.commit()


def make_admin(username, password):
    if db.session.scalar(select(Admin).where(Admin.username == username)):
        return False
    a = Admin(username=username, role="admin")
    a.set_password(password)
    db.session.add(a)
    db.session.commit()
    return True


def register_cli(app):
    @app.cli.command("seed")
    def seed():
        """Create standard pack sizes, the starting categories/groups/product names, and the first admin."""
        seed_catalog()
        u, p = os.environ.get("ADMIN_USERNAME"), os.environ.get("ADMIN_PASSWORD")
        if u and p and len(p) >= 8:
            click.echo("Admin created." if make_admin(u, p) else "Admin already exists (password untouched).")
        else:
            click.echo("No ADMIN_USERNAME/ADMIN_PASSWORD (8+ chars) set: run `flask create-admin`.")
        click.echo("Seed complete (names only, no stock).")

    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.password_option()
    def create_admin(username, password):
        if len(password) < 8:
            raise click.ClickException("Password must be at least 8 characters.")
        click.echo("Admin created." if make_admin(username, password) else "That username already exists.")

    @app.cli.command("init-db")
    def init_db():
        """Quick local setup without migrations (tables only). Production uses `flask db upgrade`."""
        db.create_all()
        click.echo("Tables created.")
