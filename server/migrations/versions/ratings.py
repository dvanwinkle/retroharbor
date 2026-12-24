from alembic import op

revision = "021"
down_revision = "020"


def upgrade() -> None:
    # Null until a match's age rating has been looked up, empty if it has none.
    op.execute("ALTER TABLE igdb ADD COLUMN rating TEXT")
