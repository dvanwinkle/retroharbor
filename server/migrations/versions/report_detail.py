from alembic import op

revision = "014"
down_revision = "013"


def upgrade() -> None:
    op.execute("ALTER TABLE devices ADD COLUMN report_detail TEXT DEFAULT ''")
