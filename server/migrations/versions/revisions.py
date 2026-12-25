from alembic import op

revision = "023"
down_revision = "022"


def upgrade() -> None:
    # A handheld refuses rules with a lower revision than the last ones it got,
    # even when those were another player's. Lifting every revision above all
    # earlier ones lets a handheld that is already stuck accept its rules.
    op.execute(
        "UPDATE policies SET revision=revision+(SELECT max(revision) FROM policies)"
    )
