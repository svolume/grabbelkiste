"""Hashes of file contents, to find duplicates"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("unit_files") as batch:
        batch.add_column(sa.Column("sample", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("sha1", sa.String(length=40), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("unit_files") as batch:
        batch.drop_column("sha1")
        batch.drop_column("sample")
