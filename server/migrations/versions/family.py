from alembic import op

revision = "006"
down_revision = "005"


def upgrade() -> None:
    for ddl in [
        "CREATE TABLE people(id INTEGER PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE,password TEXT,role TEXT,active INTEGER DEFAULT 1)",
        "ALTER TABLE sessions ADD COLUMN person INTEGER REFERENCES people",
        "ALTER TABLE devices ADD COLUMN person INTEGER REFERENCES people",
        "CREATE TABLE offers(id INTEGER PRIMARY KEY,title TEXT,game TEXT REFERENCES games)",
        "CREATE TABLE eligible(person INTEGER REFERENCES people,offer INTEGER REFERENCES offers,PRIMARY KEY(person,offer))",
        "CREATE TABLE requests(person INTEGER REFERENCES people,offer INTEGER REFERENCES offers,status TEXT,PRIMARY KEY(person,offer))",
        "CREATE TABLE fulfillment(offer INTEGER PRIMARY KEY REFERENCES offers,created INTEGER DEFAULT (unixepoch()))",
        "CREATE TABLE favorites(person INTEGER REFERENCES people,label TEXT,offer INTEGER REFERENCES offers,PRIMARY KEY(person,label,offer))",
        "CREATE TABLE notices(id INTEGER PRIMARY KEY,person INTEGER REFERENCES people,message TEXT,created INTEGER DEFAULT (unixepoch()))",
    ]:
        op.execute(ddl)
