from alembic import op

revision = "016"
down_revision = "015"


def upgrade() -> None:
    op.execute(
        """CREATE TABLE wants(
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        year INTEGER,
        cover TEXT,
        system TEXT NOT NULL DEFAULT '',
        systems TEXT NOT NULL,
        folders TEXT NOT NULL,
        collection INTEGER REFERENCES collections,
        sent TEXT REFERENCES games,
        detail TEXT NOT NULL DEFAULT '',
        at INTEGER NOT NULL DEFAULT (unixepoch()))"""
    )
