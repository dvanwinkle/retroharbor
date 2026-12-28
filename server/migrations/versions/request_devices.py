from alembic import op

revision = "027"
down_revision = "026"


def upgrade() -> None:
    # The handheld an approved title goes to once it has a file.
    op.execute("ALTER TABLE requests ADD COLUMN device TEXT REFERENCES devices")
