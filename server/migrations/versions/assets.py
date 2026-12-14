from alembic import op

revision = "005"
down_revision = "004"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE media(game TEXT REFERENCES games,kind TEXT,name TEXT,sha TEXT,body BLOB,PRIMARY KEY(game,kind))"
    )
    op.execute(
        "CREATE TABLE firmware(platform TEXT,name TEXT,sha TEXT,state TEXT,PRIMARY KEY(platform,name))"
    )
    op.execute(
        "CREATE TABLE extras(device TEXT REFERENCES devices,id TEXT,kind TEXT,game TEXT,name TEXT,sha TEXT,PRIMARY KEY(device,id))"
    )
