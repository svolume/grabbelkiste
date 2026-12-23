"""Games, releases and the import state of units"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "games",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("title_key", sa.String(length=512), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_games"),
    )
    op.create_index("ix_games_title_key", "games", ["title_key"])
    op.create_table(
        "releases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("platform_id", sa.Integer(), nullable=False),
        sa.Column("regions", sa.JSON(), nullable=False),
        sa.Column("edition", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_releases"),
        sa.ForeignKeyConstraint(
            ["game_id"], ["games.id"], name="fk_releases_game_id_games", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["platform_id"],
            ["platforms.id"],
            name="fk_releases_platform_id_platforms",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_releases_game_id", "releases", ["game_id"])
    op.create_index("ix_releases_platform_id", "releases", ["platform_id"])

    with op.batch_alter_table("units") as batch:
        # The app fills in the real proposals when it starts.
        batch.add_column(
            sa.Column("game_title", sa.String(length=512), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("title_key", sa.String(length=512), nullable=False, server_default="")
        )
        batch.add_column(sa.Column("edition", sa.String(length=128), nullable=True))
        batch.add_column(sa.Column("overrides", sa.JSON(), nullable=False, server_default="{}"))
        batch.add_column(sa.Column("review", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(
            sa.Column("ignored", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("release_id", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column("missing", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.create_index("ix_units_title_key", ["title_key"])
        batch.create_index("ix_units_release_id", ["release_id"])
        batch.create_foreign_key(
            "fk_units_release_id_releases", "releases", ["release_id"], ["id"], ondelete="SET NULL"
        )


def downgrade() -> None:
    with op.batch_alter_table("units") as batch:
        batch.drop_constraint("fk_units_release_id_releases", type_="foreignkey")
        batch.drop_index("ix_units_release_id")
        batch.drop_index("ix_units_title_key")
        for column in (
            "missing", "release_id", "ignored", "review",
            "overrides", "edition", "title_key", "game_title",
        ):  # fmt: skip
            batch.drop_column(column)
    op.drop_table("releases")
    op.drop_table("games")
