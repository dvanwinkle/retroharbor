from alembic import op

revision = "013"
down_revision = "012"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE devices ADD COLUMN collection INTEGER REFERENCES collections"
    )
