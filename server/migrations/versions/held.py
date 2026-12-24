from alembic import op

revision = "020"
down_revision = "019"


def upgrade() -> None:
    # Set once the handheld confirms it has the file, and kept across syncs.
    op.execute("ALTER TABLE desired ADD COLUMN held INTEGER NOT NULL DEFAULT 0")
    op.execute(
        "UPDATE desired SET held=1 WHERE device IN (SELECT id FROM devices WHERE revision>0 AND applied=revision)"
    )
