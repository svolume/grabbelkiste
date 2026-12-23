"""Inbox: a folder where new files arrive"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("root_folders") as batch:
        batch.add_column(sa.Column("inbox", sa.String(length=1024), nullable=True))
        batch.add_column(
            sa.Column("inbox_sort", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("root_folders") as batch:
        batch.drop_column("inbox_sort")
        batch.drop_column("inbox")
