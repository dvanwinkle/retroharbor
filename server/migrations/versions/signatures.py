from alembic import op

revision = "010"
down_revision = "009"


def upgrade() -> None:
    for statement in [
        "ALTER TABLE devices ADD COLUMN key TEXT",
        "CREATE UNIQUE INDEX devices_key ON devices(key)",
        "CREATE TABLE nonces(device TEXT REFERENCES devices,nonce TEXT,expires INTEGER,PRIMARY KEY(device,nonce))",
    ]:
        op.execute(statement)
