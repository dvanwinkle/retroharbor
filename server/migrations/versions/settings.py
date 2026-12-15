from alembic import op

revision = "009"
down_revision = "008"


def upgrade() -> None:
    op.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
