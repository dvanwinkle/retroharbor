from alembic import op

revision = "019"
down_revision = "018"


def upgrade() -> None:
    # A write first, so SQLite runs every step below in one transaction.
    op.execute("INSERT INTO audit(event) VALUES('collections upgraded')")

    # Names were unique for everyone. They become unique per owner, which needs
    # a new table. Rows that refer to it are set aside while it is replaced.
    op.execute("CREATE TEMP TABLE old_collections AS SELECT id,name FROM collections")
    op.execute("CREATE TEMP TABLE old_members AS SELECT collection,game FROM members")
    op.execute(
        "CREATE TEMP TABLE old_devices AS SELECT id,collection FROM devices WHERE collection IS NOT NULL"
    )
    op.execute(
        "CREATE TEMP TABLE old_wants AS SELECT id,collection FROM wants WHERE collection IS NOT NULL"
    )
    op.execute("DELETE FROM members")
    op.execute("UPDATE devices SET collection=NULL")
    op.execute("UPDATE wants SET collection=NULL")
    op.execute("DROP TABLE collections")
    op.execute(
        """CREATE TABLE collections(
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL COLLATE NOCASE,
        person INTEGER REFERENCES people,
        device TEXT UNIQUE REFERENCES devices)"""
    )
    op.execute(
        "CREATE UNIQUE INDEX collection_name ON collections(coalesce(person,0),name) WHERE device IS NULL"
    )
    op.execute(
        "CREATE TABLE follows(collection INTEGER REFERENCES collections,source INTEGER REFERENCES collections,PRIMARY KEY(collection,source))"
    )
    op.execute("INSERT INTO collections(id,name) SELECT id,name FROM old_collections")
    op.execute("INSERT INTO members SELECT collection,game FROM old_members")
    op.execute(
        "UPDATE wants SET collection=(SELECT collection FROM old_wants WHERE id=wants.id)"
    )

    # Each handheld gets its own collection, following the one it used.
    op.execute(
        "INSERT INTO collections(name,device) SELECT name,id FROM devices WHERE state='approved'"
    )
    op.execute(
        "UPDATE devices SET collection=(SELECT id FROM collections WHERE device=devices.id)"
    )
    op.execute(
        "INSERT INTO follows SELECT c.id,o.collection FROM collections c JOIN old_devices o ON o.id=c.device"
    )
    # Assigned before collections were tracked: keep exactly what it has.
    op.execute(
        """INSERT INTO members SELECT DISTINCT c.id,d.game FROM desired d
        JOIN collections c ON c.device=d.device JOIN games g ON g.id=d.game
        WHERE d.device NOT IN (SELECT id FROM old_devices)"""
    )
    for table in ("collections", "members", "devices", "wants"):
        op.execute(f"DROP TABLE old_{table}")

    # A sign-in from an app is a token that acts as one account.
    op.execute("ALTER TABLE tokens ADD COLUMN person INTEGER REFERENCES people")
    op.execute("ALTER TABLE tokens ADD COLUMN login INTEGER NOT NULL DEFAULT 0")

    op.execute("ALTER TABLE wants ADD COLUMN person INTEGER REFERENCES people")
    op.execute("ALTER TABLE wants ADD COLUMN sha TEXT NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE wants ADD COLUMN note TEXT NOT NULL DEFAULT ''")
