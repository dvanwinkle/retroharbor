from alembic import op

revision = "002"
down_revision = "001"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE platform_names(source TEXT PRIMARY KEY,label TEXT NOT NULL)"
    )
    op.execute("CREATE INDEX file_game ON files(game,present)")
    op.execute("CREATE TABLE components(root TEXT, path TEXT, PRIMARY KEY(root,path))")
