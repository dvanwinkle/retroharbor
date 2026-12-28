from alembic import op

revision = "025"
down_revision = "024"


def upgrade() -> None:
    # What a scan left out, as {"total": n, "files": [{"path", "reason"}]}.
    op.execute("ALTER TABLE jobs ADD COLUMN skipped TEXT NOT NULL DEFAULT ''")
