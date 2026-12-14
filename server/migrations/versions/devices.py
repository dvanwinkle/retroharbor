from alembic import op

revision = "003"
down_revision = "002"


def upgrade() -> None:
    for statement in [
        "CREATE TABLE pairing(code TEXT PRIMARY KEY,expires INTEGER)",
        "CREATE TABLE devices(id TEXT PRIMARY KEY,name TEXT,token TEXT UNIQUE,state TEXT,seen INTEGER,version TEXT,free INTEGER,revision INTEGER DEFAULT 0,applied INTEGER DEFAULT 0,report TEXT DEFAULT '')",
        "CREATE TABLE desired(device TEXT REFERENCES devices,id TEXT,path TEXT,sha TEXT,size INTEGER,game TEXT,PRIMARY KEY(device,id))",
        "CREATE INDEX audit_time ON audit(event,at)",
    ]:
        op.execute(statement)
