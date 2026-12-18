from alembic import op

revision = "012"
down_revision = "011"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE igdb(game TEXT PRIMARY KEY REFERENCES games,state TEXT NOT NULL,match INTEGER,candidates TEXT NOT NULL DEFAULT '[]',checked INTEGER DEFAULT (unixepoch()))"
    )
