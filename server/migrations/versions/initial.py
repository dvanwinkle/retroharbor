from alembic import op

revision = "001"
down_revision = None


def upgrade() -> None:
    for ddl in [
        "CREATE TABLE admin(id INTEGER PRIMARY KEY CHECK(id=1), name TEXT UNIQUE, password TEXT)",
        "CREATE TABLE sessions(token TEXT PRIMARY KEY, expires INTEGER)",
        "CREATE TABLE audit(at INTEGER DEFAULT (unixepoch()), event TEXT)",
        "CREATE TABLE jobs(id INTEGER PRIMARY KEY, state TEXT, attempts INTEGER DEFAULT 0, message TEXT DEFAULT '', started INTEGER DEFAULT (unixepoch()))",
        "CREATE UNIQUE INDEX active ON jobs((1)) WHERE state IN ('queued','running')",
        "CREATE TABLE games(id TEXT PRIMARY KEY, title TEXT, platform TEXT)",
        "CREATE TABLE files(path TEXT PRIMARY KEY, game TEXT REFERENCES games, size INTEGER, stamp TEXT, sha TEXT, present INTEGER)",
        "CREATE TABLE collections(id INTEGER PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE)",
        "CREATE TABLE members(collection INTEGER REFERENCES collections, game TEXT REFERENCES games, PRIMARY KEY(collection,game))",
    ]:
        op.execute(ddl)
