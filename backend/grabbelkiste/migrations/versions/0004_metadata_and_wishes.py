"""Game metadata, covers and wishes"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("games") as batch:
        batch.add_column(sa.Column("description", sa.Text(), nullable=True))
        for name in ("genres", "alt_titles", "locked_fields"):
            batch.add_column(sa.Column(name, sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("cover", sa.String(length=64), nullable=True))
    with op.batch_alter_table("releases") as batch:
        batch.add_column(
            sa.Column("wanted", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    with op.batch_alter_table("units") as batch:
        batch.add_column(sa.Column("cover_path", sa.String(length=4096), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("units") as batch:
        batch.drop_column("cover_path")
    with op.batch_alter_table("releases") as batch:
        batch.drop_column("wanted")
    with op.batch_alter_table("games") as batch:
        for name in ("cover", "locked_fields", "alt_titles", "genres", "description"):
            batch.drop_column(name)
