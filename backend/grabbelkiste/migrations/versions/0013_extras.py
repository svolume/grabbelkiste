"""What sort of extra a unit is.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    with op.batch_alter_table("units") as batch:
        batch.add_column(sa.Column("extra_kind", sa.String(16)))


def downgrade() -> None:
    with op.batch_alter_table("units") as batch:
        batch.drop_column("extra_kind")
