from alembic import op

revision = "007"
down_revision = "006"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE policies(person INTEGER PRIMARY KEY REFERENCES people, rules TEXT,revision INTEGER,extension INTEGER DEFAULT 0)"
    )
    op.execute("ALTER TABLE devices ADD COLUMN policy_received INTEGER DEFAULT 0")
    op.execute(
        "CREATE TABLE usage(device TEXT REFERENCES devices,day TEXT,seconds INTEGER,PRIMARY KEY(device,day))"
    )
