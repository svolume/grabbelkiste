"""Settings, and which IGDB entry a game belongs to"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "options",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_options")),
    )
    with op.batch_alter_table("games") as batch:
        batch.add_column(sa.Column("match", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("candidates", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("igdb_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("igdb_name", sa.String(length=512), nullable=True))
        batch.add_column(sa.Column("igdb_url", sa.String(length=512), nullable=True))
        batch.add_column(sa.Column("igdb_cover", sa.String(length=64), nullable=True))
        batch.create_index(batch.f("ix_games_match"), ["match"])


def downgrade() -> None:
    with op.batch_alter_table("games") as batch:
        batch.drop_index(batch.f("ix_games_match"))
        for name in ("igdb_cover", "igdb_url", "igdb_name", "igdb_id", "candidates", "match"):
            batch.drop_column(name)
    op.drop_table("options")
