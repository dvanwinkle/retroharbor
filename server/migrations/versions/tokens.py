from alembic import op

revision = "017"
down_revision = "016"


def upgrade() -> None:
    op.execute(
        """CREATE TABLE tokens(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        hash TEXT NOT NULL UNIQUE,
        manage INTEGER NOT NULL,
        created INTEGER NOT NULL DEFAULT (unixepoch()),
        used INTEGER)"""
    )
