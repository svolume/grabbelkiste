"""DAT files with the known dumps of a platform, and how files compare to them"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("version", sa.String(length=128), nullable=True),
        sa.Column("platform_id", sa.Integer(), nullable=True),
        sa.Column("imported_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["platform_id"], ["platforms.id"],
            name=op.f("fk_dats_platform_id_platforms"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dats")),
        sa.UniqueConstraint("name", name=op.f("uq_dats_name")),
    )  # fmt: skip
    op.create_table(
        "dat_games",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dat_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("title_key", sa.String(length=512), nullable=False),
        sa.Column("regions", sa.JSON(), nullable=False),
        sa.Column("special", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["dat_id"], ["dats.id"], name=op.f("fk_dat_games_dat_id_dats"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dat_games")),
    )
    op.create_index(op.f("ix_dat_games_dat_id"), "dat_games", ["dat_id"])
    op.create_table(
        "dat_roms",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("crc", sa.String(length=8), nullable=True),
        sa.Column("sha1", sa.String(length=40), nullable=True),
        sa.Column("bad", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["game_id"], ["dat_games.id"],
            name=op.f("fk_dat_roms_game_id_dat_games"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dat_roms")),
    )  # fmt: skip
    op.create_index(op.f("ix_dat_roms_game_id"), "dat_roms", ["game_id"])
    with op.batch_alter_table("unit_files") as batch:
        batch.add_column(sa.Column("contents", sa.JSON(), nullable=True))
    with op.batch_alter_table("units") as batch:
        batch.add_column(sa.Column("dump", sa.String(length=16), nullable=True))
        batch.add_column(
            sa.Column("dump_names", sa.JSON(), nullable=False, server_default=sa.text("'[]'"))
        )


def downgrade() -> None:
    with op.batch_alter_table("units") as batch:
        batch.drop_column("dump_names")
        batch.drop_column("dump")
    with op.batch_alter_table("unit_files") as batch:
        batch.drop_column("contents")
    op.drop_table("dat_roms")
    op.drop_table("dat_games")
    op.drop_table("dats")
