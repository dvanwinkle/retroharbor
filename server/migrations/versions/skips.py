from alembic import op

revision = "026"
down_revision = "025"


def upgrade() -> None:
    # Games a handheld left alone at its last sync, and why. One that is no
    # longer in its collection could not be removed and is still on it.
    op.execute(
        "CREATE TABLE skips(device TEXT NOT NULL REFERENCES devices,game TEXT NOT NULL,reason TEXT NOT NULL,PRIMARY KEY(device,game))"
    )
