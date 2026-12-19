from alembic import op

revision = "015"
down_revision = "014"


def upgrade() -> None:
    op.execute(
        """CREATE TABLE inbox(
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        stamp TEXT NOT NULL,
        size INTEGER NOT NULL,
        sha TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL,
        system TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT '',
        dump TEXT NOT NULL DEFAULT '',
        target TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        choice TEXT NOT NULL DEFAULT '',
        accept INTEGER NOT NULL DEFAULT 0,
        changed INTEGER NOT NULL DEFAULT (unixepoch()))"""
    )
