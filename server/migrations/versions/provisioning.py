from alembic import op

revision = "011"
down_revision = "010"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE provisioning(id TEXT PRIMARY KEY,address TEXT,name TEXT,state TEXT,steps TEXT DEFAULT '[]',host_key TEXT,device TEXT,created INTEGER DEFAULT (unixepoch()))"
    )
