from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    MetaData,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, validates
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator):
    """SQLite drops time zones; store UTC and hand back aware datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(UTC).replace(tzinfo=None) if value else None

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value else None


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    # Named constraints, so later migrations can alter them on SQLite.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class LoginSession(Base):
    __tablename__ = "login_sessions"

    # SHA-256 of the cookie value: a leaked database holds no usable sessions.
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)


class Platform(Base):
    __tablename__ = "platforms"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(16))
    folder_aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    extensions: Mapped[list[str]] = mapped_column(JSON, default=list)
    builtin: Mapped[bool] = mapped_column(default=False)


class RootFolder(Base):
    __tablename__ = "root_folders"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String(4096), unique=True)
    # Set when the whole folder holds one platform; otherwise derived from subfolders.
    platform_id: Mapped[int | None] = mapped_column(ForeignKey("platforms.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    last_scanned_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Where new files arrive, relative to `path` (see inbox.py).
    inbox: Mapped[str | None] = mapped_column(String(1024))
    inbox_sort: Mapped[bool] = mapped_column(default=False)  # sort in right after importing
    # How sorting in works: move, link (hard links) or copy. With the last two the files stay.
    inbox_mode: Mapped[str] = mapped_column(String(8), default="move")


class KeptFile(Base):
    """A file that stays in the inbox although it is sorted in, so it is not offered again."""

    __tablename__ = "kept_files"
    __table_args__ = (UniqueConstraint("root_folder_id", "path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    root_folder_id: Mapped[int] = mapped_column(ForeignKey("root_folders.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(4096))
    # If these change, it is something new.
    size: Mapped[int] = mapped_column(BigInteger)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)


class Game(Base):
    """A game as a work, independent of platforms."""

    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(512))
    # Normalized title, so spelling variants find the same game (see library.title_key).
    title_key: Mapped[str] = mapped_column(String(512), index=True)
    year: Mapped[int | None]
    description: Mapped[str | None] = mapped_column(Text)
    genres: Mapped[list[str]] = mapped_column(JSON, default=list)
    alt_titles: Mapped[list[str]] = mapped_column(JSON, default=list)
    collections: Mapped[list[str]] = mapped_column(JSON, default=list)
    cover: Mapped[str | None] = mapped_column(String(64))  # file name in the covers folder
    # Fields set by hand. Nothing automatic may overwrite them.
    locked_fields: Mapped[list[str]] = mapped_column(JSON, default=list)

    # --- IGDB ---
    # None: not looked up yet. "auto" or "manual": matched by the app or by hand.
    # "unsure": a person has to choose. "none": nothing found. "off": no entry wanted.
    match: Mapped[str | None] = mapped_column(String(16), index=True)
    candidates: Mapped[list[dict]] = mapped_column(JSON, default=list)  # while "unsure"
    igdb_id: Mapped[int | None]
    igdb_name: Mapped[str | None] = mapped_column(String(512))
    igdb_url: Mapped[str | None] = mapped_column(String(512))
    igdb_cover: Mapped[str | None] = mapped_column(String(64))  # the file that came from there

    # --- TheGamesDB, asked for what IGDB leaves open (see thegamesdb.py) ---
    # None: not asked. "auto", "manual": found. "none": nothing certain. "off": none wanted.
    tgdb_match: Mapped[str | None] = mapped_column(String(16))
    tgdb_id: Mapped[int | None]
    tgdb_name: Mapped[str | None] = mapped_column(String(512))
    tgdb_cover: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)

    releases: Mapped[list["Release"]] = relationship(
        back_populates="game", cascade="all, delete-orphan", passive_deletes=True
    )


class Release(Base):
    """A game on one platform, in one regional version and edition."""

    __tablename__ = "releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), index=True)
    platform_id: Mapped[int] = mapped_column(
        ForeignKey("platforms.id", ondelete="RESTRICT"), index=True
    )
    regions: Mapped[list[str]] = mapped_column(JSON, default=list)
    edition: Mapped[str | None] = mapped_column(String(128))
    # On the wishlist. Stays set when files arrive, so undoing the import brings it back.
    wanted: Mapped[bool] = mapped_column(default=False)
    # "latest", "chain", or None to decide by the files (see versions.py).
    version_rule: Mapped[str | None] = mapped_column(String(16))
    # Worked out from the files by library.refresh:
    version: Mapped[str | None] = mapped_column(String(64))  # the newest one available
    gaps: Mapped[list[str]] = mapped_column(JSON, default=list)  # versions no patch leads to
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)

    units: Mapped[list["Unit"]] = relationship(back_populates="release", passive_deletes=True)
    game: Mapped[Game] = relationship(back_populates="releases")


class Unit(Base):
    """Files found on disk that belong together, with what their name says about them."""

    __tablename__ = "units"
    __table_args__ = (UniqueConstraint("root_folder_id", "path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    root_folder_id: Mapped[int] = mapped_column(ForeignKey("root_folders.id", ondelete="CASCADE"))
    # Main file (or folder), relative to the root folder.
    path: Mapped[str] = mapped_column(String(4096))
    kind: Mapped[str] = mapped_column(String(16))
    platform_id: Mapped[int | None] = mapped_column(
        ForeignKey("platforms.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(16))
    # For extras: manual, soundtrack, artbook, wallpaper, video or other.
    extra_kind: Mapped[str | None] = mapped_column(String(16))
    version: Mapped[str | None] = mapped_column(String(64))
    from_version: Mapped[str | None] = mapped_column(String(64))
    year: Mapped[int | None]
    regions: Mapped[list[str]] = mapped_column(JSON, default=list)
    languages: Mapped[list[str]] = mapped_column(JSON, default=list)
    external_id: Mapped[str | None] = mapped_column(String(64))
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    issues: Mapped[list[str]] = mapped_column(JSON, default=list)
    file_count: Mapped[int]
    size: Mapped[int] = mapped_column(BigInteger)

    # --- import ---
    # The game this is filed under. Differs from `title` for a DLC with a name of its own.
    game_title: Mapped[str] = mapped_column(String(512))
    title_key: Mapped[str] = mapped_column(String(512), index=True)
    edition: Mapped[str | None] = mapped_column(String(128))
    # Fields corrected by hand; a rescan leaves them alone.
    overrides: Mapped[dict] = mapped_column(JSON, default=dict)
    # Why a person should look at this before importing.
    review: Mapped[list[str]] = mapped_column(JSON, default=list)
    ignored: Mapped[bool] = mapped_column(default=False)
    # Set once imported.
    release_id: Mapped[int | None] = mapped_column(
        ForeignKey("releases.id", ondelete="SET NULL"), index=True
    )
    # Imported, but no longer on disk.
    missing: Mapped[bool] = mapped_column(default=False)
    outdated: Mapped[bool] = mapped_column(default=False)  # worked out by library.refresh
    keep: Mapped[bool] = mapped_column(default=False)  # never outdated, by the user's choice
    # Order in which to apply the patches of a chain, from 1.
    chain_position: Mapped[int | None]
    # A picture lying next to the files, relative to the root folder.
    cover_path: Mapped[str | None] = mapped_column(String(4096))
    # How the content compares to the DAT files (see verify.py). None: not known yet.
    dump: Mapped[str | None] = mapped_column(String(16))
    dump_names: Mapped[list[str]] = mapped_column(JSON, default=list)  # what it is, per DAT

    release: Mapped[Release | None] = relationship(back_populates="units")
    files: Mapped[list["UnitFile"]] = relationship(
        order_by="UnitFile.path", cascade="all, delete-orphan", passive_deletes=True
    )

    @validates("platform_id")
    def _forget_dump(self, _key: str, value: int | None) -> int | None:
        """Another platform has other DAT files."""
        if value != self.platform_id:
            self.dump, self.dump_names = None, []
        return value


class UnitFile(Base):
    __tablename__ = "unit_files"
    __table_args__ = (UniqueConstraint("root_folder_id", "path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id", ondelete="CASCADE"), index=True)
    root_folder_id: Mapped[int] = mapped_column(ForeignKey("root_folders.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(4096))
    size: Mapped[int] = mapped_column(BigInteger)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    # Filled in by duplicates.py where needed: of a few places, and of the whole content.
    sample: Mapped[str | None] = mapped_column(String(40))
    sha1: Mapped[str | None] = mapped_column(String(40))
    # Filled in by verify.py: what is in it, as a list of files with their hashes.
    contents: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True))


class Dat(Base):
    """A list of known good dumps, as No-Intro and Redump publish them."""

    __tablename__ = "dats"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(512), unique=True)
    version: Mapped[str | None] = mapped_column(String(128))
    platform_id: Mapped[int | None] = mapped_column(ForeignKey("platforms.id", ondelete="SET NULL"))
    imported_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class DatGame(Base):
    """One dump in it: a game in one regional version and revision."""

    __tablename__ = "dat_games"

    id: Mapped[int] = mapped_column(primary_key=True)
    dat_id: Mapped[int] = mapped_column(ForeignKey("dats.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(512))
    title: Mapped[str] = mapped_column(String(512))
    title_key: Mapped[str] = mapped_column(String(512))
    regions: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Prototypes, demos, unlicensed games and the like: nothing to miss in a collection.
    special: Mapped[bool]


class DatRom(Base):
    __tablename__ = "dat_roms"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("dat_games.id", ondelete="CASCADE"), index=True)
    size: Mapped[int] = mapped_column(BigInteger)
    crc: Mapped[str | None] = mapped_column(String(8))
    sha1: Mapped[str | None] = mapped_column(String(40))
    bad: Mapped[bool]  # the only known dump is known to be bad


class Operation(Base):
    """Something done to files on disk. Stays as a record, and to undo it."""

    __tablename__ = "operations"
    # Numbers name folders in the trash, so none may ever come back.
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # organize, trash, restore, undo
    state: Mapped[str] = mapped_column(String(16))  # draft, running, done
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)

    moves: Mapped[list["Move"]] = relationship(
        order_by="Move.id", cascade="all, delete-orphan", passive_deletes=True
    )


class Move(Base):
    """What an operation does with one unit. Paths are relative to the root folder."""

    __tablename__ = "moves"

    id: Mapped[int] = mapped_column(primary_key=True)
    operation_id: Mapped[int] = mapped_column(
        ForeignKey("operations.id", ondelete="CASCADE"), index=True
    )
    root_folder_id: Mapped[int] = mapped_column(ForeignKey("root_folders.id", ondelete="CASCADE"))
    unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("units.id", ondelete="SET NULL"), index=True
    )
    # The earlier move this one takes back.
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("moves.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(512))
    size: Mapped[int] = mapped_column(BigInteger)
    # move, link or copy (see transfer.py). To undo the last two is to remove the second file.
    mode: Mapped[str] = mapped_column(String(8), default="move")
    # Pairs of old and new path, the main file first. For a folder just the folder itself.
    files: Mapped[list[list[str]]] = mapped_column(JSON, default=list)
    # Pictures, savegames and the like that lie next to it and belong to no unit.
    companions: Mapped[list[list[str]]] = mapped_column(JSON, default=list)
    snapshot: Mapped[dict | None] = mapped_column(JSON)  # the unit, while it is in the trash
    # planned, blocked (see problem), skipped, moving, done, failed, undone, purged
    state: Mapped[str] = mapped_column(String(16), default="planned")
    problem: Mapped[str | None] = mapped_column(String(32))


class Option(Base):
    """A setting made in the app."""

    __tablename__ = "options"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class Task(Base):
    """A background job. Kept in the database, so it survives a restart."""

    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    # What it works on, for display: the root folder's path.
    subject: Mapped[str] = mapped_column(String(4096))
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    phase: Mapped[str | None] = mapped_column(String(32))
    progress: Mapped[int] = mapped_column(default=0)
    result: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
