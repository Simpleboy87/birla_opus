"""Initial schema (all tables, constraints and indexes from app.models).

Later changes: edit app/models.py, then run `flask db migrate -m "what changed"` and `flask db upgrade`.
"""
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    from app.extensions import db
    import app.models  # noqa: F401  (registers the tables on db.metadata)
    db.metadata.create_all(bind=op.get_bind())


def downgrade():
    from app.extensions import db
    import app.models  # noqa: F401
    db.metadata.drop_all(bind=op.get_bind())
