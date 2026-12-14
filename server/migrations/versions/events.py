from alembic import op

revision = "008"
down_revision = "007"


def upgrade() -> None:
    op.execute(
        "create table events(id integer primary key,kind text,created integer default (unixepoch()))"
    )
    for table, verb, kind, condition in [
        ("jobs", "update", "library.complete", "new.state='complete'"),
        ("jobs", "update", "library.failed", "new.state='failed'"),
        ("fulfillment", "insert", "fulfillment.pending", "1"),
        ("saves", "insert", "save.verified", "1"),
        ("devices", "update", "deployment.applied", "old.applied!=new.applied"),
        (
            "devices",
            "update",
            "deployment.failed",
            "new.report='failed' and old.report!='failed'",
        ),
    ]:
        trigger = kind.replace(".", "_")
        op.execute(
            f"create trigger event_{trigger} after {verb} on {table} when {condition} begin insert into events(kind) values('{kind}'); end"
        )
