from alembic import op

revision = "028"
down_revision = "027"


def upgrade() -> None:
    # Null until an agent that knows about them has reported.
    op.execute("ALTER TABLE devices ADD COLUMN total INTEGER")
    op.execute("ALTER TABLE devices ADD COLUMN removed INTEGER")
    # Requests to delete removed games, and the last one the handheld finished.
    op.execute("ALTER TABLE devices ADD COLUMN cleanup INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE devices ADD COLUMN cleaned INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE devices ADD COLUMN cleanup_error TEXT NOT NULL DEFAULT ''")
