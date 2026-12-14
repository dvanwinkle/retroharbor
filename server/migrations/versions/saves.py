from alembic import op

revision = "004"
down_revision = "003"


def upgrade() -> None:
    op.execute(
        """CREATE TABLE saves(id TEXT PRIMARY KEY,device TEXT REFERENCES devices,game TEXT REFERENCES games,name TEXT,sha TEXT,body BLOB,created INTEGER DEFAULT (unixepoch()),request TEXT,UNIQUE(device,request))"""
    )
    op.execute(
        """CREATE TABLE restores(id TEXT PRIMARY KEY,device TEXT REFERENCES devices,version TEXT REFERENCES saves,state TEXT DEFAULT 'queued')"""
    )
    op.execute("CREATE INDEX save_device ON saves(device,game,name)")
    op.execute("CREATE INDEX restore_device ON restores(device,state)")
