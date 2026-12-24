from alembic import op

revision = "022"
down_revision = "021"


def upgrade() -> None:
    # The names a handheld may know each game's files by. A row outlives the
    # game's place in the collection until the handheld confirms removing it.
    op.execute(
        "CREATE TABLE sent(device TEXT NOT NULL REFERENCES devices,path TEXT NOT NULL,sha TEXT NOT NULL,size INTEGER NOT NULL,game TEXT NOT NULL,PRIMARY KEY(device,game,path))"
    )
    op.execute("INSERT INTO sent SELECT device,path,sha,size,game FROM desired")
