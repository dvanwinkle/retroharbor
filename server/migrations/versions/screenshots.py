from alembic import op

revision = "018"
down_revision = "017"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE screenshots(game TEXT REFERENCES games,image TEXT,position INTEGER,body BLOB,PRIMARY KEY(game,image))"
    )
    # Set once a match's screenshots have been fetched, even if it has none.
    op.execute("ALTER TABLE igdb ADD COLUMN shots INTEGER")
