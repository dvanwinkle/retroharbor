from alembic import op

revision = "024"
down_revision = "023"


def upgrade() -> None:
    # When to try a file again that could not be read or filed, or 0 for never.
    op.execute("ALTER TABLE inbox ADD COLUMN retry INTEGER NOT NULL DEFAULT 0")
