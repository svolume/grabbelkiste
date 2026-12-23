"""TheGamesDB as a second source of covers and details"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("games") as batch:
        batch.add_column(sa.Column("tgdb_match", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("tgdb_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("tgdb_name", sa.String(length=512), nullable=True))
        batch.add_column(sa.Column("tgdb_cover", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("games") as batch:
        batch.drop_column("tgdb_cover")
        batch.drop_column("tgdb_name")
        batch.drop_column("tgdb_id")
        batch.drop_column("tgdb_match")
