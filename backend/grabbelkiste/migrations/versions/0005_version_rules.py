"""Version rules, outdated files and patch chains"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The app works out the values when it starts.
    with op.batch_alter_table("releases") as batch:
        batch.add_column(sa.Column("version_rule", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("version", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("gaps", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("units") as batch:
        batch.add_column(
            sa.Column("outdated", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("keep", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("chain_position", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("units") as batch:
        for name in ("chain_position", "keep", "outdated"):
            batch.drop_column(name)
    with op.batch_alter_table("releases") as batch:
        for name in ("gaps", "version", "version_rule"):
            batch.drop_column(name)
