"""Sort in by hard link or copy, and remember what stays in the inbox

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    with op.batch_alter_table("root_folders") as batch:
        batch.add_column(
            sa.Column("inbox_mode", sa.String(8), nullable=False, server_default="move")
        )
    with op.batch_alter_table("moves") as batch:
        batch.add_column(sa.Column("mode", sa.String(8), nullable=False, server_default="move"))
    op.create_table(
        "kept_files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("root_folder_id", sa.Integer(), nullable=False),
        sa.Column("path", sa.String(4096), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("mtime_ns", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["root_folder_id"],
            ["root_folders.id"],
            name=op.f("fk_kept_files_root_folder_id_root_folders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kept_files")),
        sa.UniqueConstraint("root_folder_id", "path", name=op.f("uq_kept_files_root_folder_id")),
    )


def downgrade() -> None:
    op.drop_table("kept_files")
    with op.batch_alter_table("moves") as batch:
        batch.drop_column("mode")
    with op.batch_alter_table("root_folders") as batch:
        batch.drop_column("inbox_mode")
