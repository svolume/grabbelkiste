"""Work out where files belong according to the naming templates.

Only plans, nothing here touches a file. files.py carries the plan out.

The rules that keep it safe:
- Files that belong together keep their names, because they refer to each other by name.
- Nothing is planned onto a path that is taken.
- The plan is played through: if the next scan would put any files together differently
  than now, the moves responsible for that are dropped.
"""

import posixpath
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from grabbelkiste.library import title_key
from grabbelkiste.models import Game, Option, Platform, Release, RootFolder, Unit
from grabbelkiste.scanner import extras
from grabbelkiste.scanner.platforms import PlatformResolver
from grabbelkiste.scanner.units import FileEntry, crack_folder, detect_units

OPTION = "naming"
FIELDS = ("platform", "title", "year", "region", "version", "edition", "role", "name", "dat")
GROUPS = ("pc", "console", "disc", "retro")
# Ready-made folder templates: what comes first, the game or the platform.
ORDERS = {
    "game": dict.fromkeys(GROUPS, "{title}/{platform}/{role}"),
    "platform": dict.fromkeys(GROUPS, "{platform}/{title}/{role}") | {"retro": "{platform}"},
}
DEFAULTS = {group: {"folder": ORDERS["game"][group], "file": "{name}"} for group in GROUPS}
# The scanner knows these names, and keeps what is in them apart from the game.
ROLE_FOLDERS = {"update": "Updates", "patch": "Patches", "dlc": "DLC", "extra": "Extras"}


def role_folder(role: str, extra_kind: str | None = None) -> str:
    """ "Extras/Manuals" for a manual; extras of no particular kind go to "Extras"."""
    folder = ROLE_FOLDERS.get(role, "")
    if role == "extra" and (kind := extras.FOLDERS.get(extra_kind or "")):
        folder += "/" + kind
    return folder


# Arcade emulators find their files by name.
FIXED_NAMES = {"arcade", "neogeo"}
_DISC_EXTENSIONS = {
    ".iso", ".chd", ".cue", ".gdi", ".cdi", ".ccd", ".mds", ".m3u", ".gcm", ".rvz", ".ciso", ".pbp",
}  # fmt: skip

_FIELD = re.compile(r"\{(\w*)\}")
_BRACKETS = re.compile(r"\([^()\[\]]*\)|\[[^()\[\]]*\]")
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|com\d|lpt\d)(?=\.|$)", re.I)
MAX_NAME_BYTES = 255


class BadTemplate(ValueError):
    pass


# --- templates ---


def naming(db: Session) -> dict[str, dict[str, str]]:
    option = db.get(Option, OPTION)
    stored = option.value if option else {}
    return {group: DEFAULTS[group] | stored.get(group, {}) for group in GROUPS}


def check_template(folder: str, file: str) -> None:
    for template in (folder, file):
        if set(_FIELD.findall(template)) - set(FIELDS):
            raise BadTemplate("template_field")
        if re.search(r"[{}]", _FIELD.sub("", template)):
            raise BadTemplate("template_field")
    if "{name}" in folder or "{dat}" in folder or "/" in file or "\\" in folder + file:
        raise BadTemplate("template_path")
    if any(part.strip() in (".", "..") for part in folder.split("/")):
        raise BadTemplate("template_path")
    if "{name}" not in file and "{title}" not in file and "{dat}" not in file:
        raise BadTemplate("template_name")


def clean(text: str) -> str:
    """Make a text usable as a file name, on Windows shares too."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"\s*:\s+", " - ", text).replace('"', "'")
    text = re.sub(r"[/\\:<>|]", "-", text)
    text = "".join(c for c in text if c not in "?*" and unicodedata.category(c)[0] != "C")
    text = re.sub(r"\s+", " ", text).strip().rstrip(". ")
    return _RESERVED.sub(lambda match: match[0] + "_", text)


def shorten(text: str, limit: int = MAX_NAME_BYTES) -> str:
    return text.encode()[:limit].decode(errors="ignore").rstrip(". ")


def render(template: str, values: dict[str, str]) -> str:
    """Fill in a template. Brackets with nothing but empty fields disappear."""

    def brackets(match: re.Match) -> str:
        names = _FIELD.findall(match[0])
        if names and not any(values.get(name) for name in names):
            return ""
        return match[0]

    text = _BRACKETS.sub(brackets, template)
    text = _FIELD.sub(lambda match: values.get(match[1]) or "", text)
    text = re.sub(r"\s+", " ", text)
    return clean(re.sub(r"^\s*[_-]+\s+|\s+[_-]+\s*$", "", text) if text.strip() else "")


def render_folder(template: str, values: dict[str, str], home: str) -> str:
    """`home` is the folder that holds the platform, like "Roms/SNES".

    It is empty if the whole root folder is one platform, which then needs no folder.
    """
    parts = []
    # An extra's kind is a folder of its own below the role's: "Extras/Manuals".
    role, _, kind = values.get("role", "").partition("/")
    values = values | {"role": role}
    for index, segment in enumerate(template.split("/")):
        if segment.strip() == "{platform}":
            # Below a game there is no folder yet to go by, so it is the platform's name.
            parts.append(home if index == 0 or not home else values["platform"])
        else:
            parts.append(shorten(render(segment, values)))
            if kind and "{role}" in segment:
                parts.append(kind)
    return "/".join(part for part in parts if part)


def example(group: str, folder: str, file: str) -> str:
    """Show on an invented game what the templates do."""
    samples = {
        "pc": (
            "windows",
            "PC (Windows)",
            "Iron Harbor",
            "setup_iron_harbor_1.2",
            ".exe",
            "",
            "1.2",
        ),
        "console": (
            "switch",
            "Nintendo Switch",
            "Moss Runner",
            "Moss Runner [v1.1]",
            ".nsp",
            "Europe",
            "1.1",
        ),
        "disc": (
            "ps2",
            "PlayStation 2",
            "Glacier Peak",
            "Glacier Peak (Europe)",
            ".iso",
            "Europe",
            "",
        ),
        "retro": (
            "snes",
            "Super Nintendo",
            "Comet Kart",
            "Comet Kart (Europe) (Rev 1)",
            ".sfc",
            "Europe",
            "Rev 1",
        ),
    }
    platform, label, title, name, extension, region, version = samples[group]
    values = {
        "platform": label, "title": title, "year": "1999", "region": region,
        "version": version, "edition": "", "role": "", "name": name, "dat": name,
    }  # fmt: skip
    directory = render_folder(folder, values, platform)
    return posixpath.join(directory, (render(file, values) or name) + extension)


# --- plan ---


@dataclass
class PlannedMove:
    unit_id: int
    title: str
    size: int
    files: list[list[str]]
    folder: bool = False  # the unit is a folder, `files` holds just that
    companions: list[list[str]] = field(default_factory=list)
    problem: str | None = None
    mode: str = "move"


@dataclass
class _Source:
    unit: Unit
    release: Release
    home: str  # the folder all its files are in
    target: str = ""  # the folder they should go to


def plan_folder(
    db: Session,
    folder_id: int,
    listing: list[FileEntry],
    resolver: PlatformResolver,
    read_text: Callable[[str], str | None],
    inbox: str | None = None,
    only_inbox: bool = False,
    inbox_mode: str = "move",
) -> list[PlannedMove]:
    """Plan the moves for all imported units of one root folder, or just those in its inbox.

    `inbox_mode` says how files leave the inbox. Everywhere else they are moved.
    """
    paths = [f.path for f in listing]
    present = set(paths)
    rows = db.scalars(
        select(Unit)
        .where(Unit.root_folder_id == folder_id)
        .options(selectinload(Unit.files), selectinload(Unit.release).selectinload(Release.game))
        .order_by(Unit.path)
    ).all()
    sources = [
        _Source(unit, unit.release, _common_folder(unit))
        for unit in rows
        if unit.release_id is not None
        and not unit.missing
        and unit.files
        and (not only_inbox or _under(unit.path, inbox))
    ]
    planner = _Planner(db, paths, rows, resolver, inbox)
    moves = planner.plan(sources)
    for move in moves:
        unit = planner.units[move.unit_id]
        # What lies in a folder that is linked or copied goes on from its new place.
        if inbox and _under(move.files[0][0], inbox):
            move.mode = inbox_mode
        if not move.problem and any(f.path not in present for f in unit.files):
            move.problem = "changed_on_disk"
    _name_duplicates(moves, listing)
    drop_regrouped(moves, {u.id: [f.path for f in u.files] for u in rows}, listing, resolver,
                   read_text, inbox)  # fmt: skip
    return moves


def misplacement(
    db: Session, folder_id: int, resolver: PlatformResolver, wanted: dict[int, Release]
) -> dict[int, int]:
    """How far units are from where the templates want them (see _Planner.misplaced)."""
    rows = db.scalars(
        select(Unit)
        .where(Unit.root_folder_id == folder_id)
        .options(selectinload(Unit.files), selectinload(Unit.release).selectinload(Release.game))
    ).all()
    planner = _Planner(db, [], rows, resolver, db.get(RootFolder, folder_id).inbox)
    return {
        unit.id: planner.misplaced(unit, wanted[unit.id])
        for unit in rows
        if unit.id in wanted and unit.files
    }


def _name_duplicates(moves: list[PlannedMove], listing: list[FileEntry]) -> None:
    """Say so if what is in the way has the same name and size."""
    sizes = {f.path: f.size for f in listing}
    coming = {new: sizes.get(old) for move in moves if not move.problem for old, new in move.files}
    for move in moves:
        if move.problem == "target_taken" and not move.folder:
            if all(
                sizes.get(old) == coming.get(new, sizes.get(new, -1)) for old, new in move.files
            ):
                move.problem = "same_there"


def _common_folder(unit: Unit) -> str:
    if unit.kind == "folder":
        return posixpath.dirname(unit.path)
    folders = {posixpath.dirname(f.path) for f in unit.files}
    return posixpath.commonpath(folders) if all(folders) else ""


def _under(path: str, folder: str) -> bool:
    return not folder or path.startswith(folder + "/")


# "SomeGameCD_Key.txt", "some game serial.txt"
_KEY_FILE = re.compile(
    r"^(.+?)[\s._-]*(?:(?:cd|dvd|bonus|product|serial)[\s._-]*)?(?:keys?|serials?)"
    r"\.(?:txt|nfo|rtf|docx?|pdf|png|jpe?g)$",
    re.I,
)
_DISC_END = re.compile(r"[\s_-]*(?:d|cd|dvd|disc|disk)[\s_-]*\d$", re.I)


class _Planner:
    def __init__(
        self,
        db: Session,
        paths: list[str],
        rows: Iterable[Unit],
        resolver: PlatformResolver,
        inbox: str | None,
    ) -> None:
        self.inbox = inbox
        self.paths = paths
        self.units = {unit.id: unit for unit in rows}
        self.resolver = resolver
        self.platforms = {p.id: p for p in db.scalars(select(Platform))}
        self.templates = naming(db)
        self.labels = self._platform_labels()
        self.titles = self._folder_titles(db)
        self.below_games: set[str] = set()  # like "Comet Kart/Super Nintendo"
        self.homes = self._platform_homes()
        # Shares do not tell upper from lower case, so neither do we.
        self.occupied = Counter(path.casefold() for path in paths)
        self.folders: Counter[str] = Counter()
        for path in paths:
            while path := posixpath.dirname(path):
                self.folders[path.casefold()] += 1
        for unit in self.units.values():  # missing ones still hold their path
            if unit.missing:
                self.occupied[unit.path.casefold()] += 1

    def _platform_labels(self) -> dict[int, str]:
        """Names for platform folders that the scanner recognises again."""
        labels = {}
        for platform_id, platform in self.platforms.items():
            label = clean(platform.name)
            known = self.resolver.from_folder(label)
            labels[platform_id] = label if known and known.id == platform_id else platform.slug
        return labels

    def _is_game_folder(self, name: str, unit: Unit) -> bool:
        if title_key(name) == title_key(unit.game_title):
            return True
        return bool(unit.release) and name == self.titles[unit.release.game_id]

    def _platform_homes(self) -> dict[int, str]:
        """Where the games of each platform are now, so that existing folders are kept."""
        found: dict[int, Counter[str]] = defaultdict(Counter)
        for unit in self.units.values():
            if unit.platform_id is None or unit.missing:
                continue
            if self.inbox and _under(unit.path, self.inbox):
                continue  # nothing is at home there
            parts = posixpath.dirname(unit.path).split("/")
            for depth in range(len(parts), 0, -1):
                platform = self.resolver.from_folder(parts[depth - 1])
                if platform and platform.id == unit.platform_id:
                    folder = "/".join(parts[:depth])
                    if any(self._is_game_folder(part, unit) for part in parts[: depth - 1]):
                        self.below_games.add(folder)
                    else:
                        found[unit.platform_id][folder] += 1
                    break
        homes = {}
        for platform_id, platform in self.platforms.items():
            named = self.resolver.candidates([])  # by the root folder itself
            if named and named[0].id == platform_id:
                homes[platform_id] = ""
            elif counts := found.get(platform_id):
                homes[platform_id] = min(counts, key=lambda home: (-counts[home], home))
            else:
                homes[platform_id] = platform.slug
        return homes

    def _folder_titles(self, db: Session) -> dict[int, str]:
        """Titles as folder names, with the year where two games share one."""
        games = db.execute(select(Game.id, Game.title, Game.year)).all()
        names = {i: shorten(clean(title), 200) or f"Game {i}" for i, title, _ in games}
        shared = Counter(name.casefold() for name in names.values())
        for game_id, _, year in games:
            if shared[names[game_id].casefold()] > 1 and year:
                names[game_id] += f" ({year})"
        return names

    def _group(self, unit: Unit, release: Release) -> str:
        category = self.platforms[release.platform_id].category
        if category != "retro":
            return category
        extensions = {posixpath.splitext(f.path)[1].lower() for f in unit.files}
        return "disc" if extensions & _DISC_EXTENSIONS else "retro"

    def plan(self, sources: list[_Source]) -> list[PlannedMove]:
        moves = {}
        # Folders first: what lies inside them moves along and then goes on from there.
        order = sorted(sources, key=lambda s: (s.unit.kind != "folder", s.unit.path))
        carried: list[tuple[str, str]] = []
        taken: set[str] = set()
        for source in order:
            move = self._plan_unit(source, carried, taken)
            moves[source.unit.id] = move
            if move.problem:
                continue
            for old, new in move.files:
                if old != new:
                    taken.add(new.casefold())
                    if move.folder:
                        carried.append((old, new))
        self._companions(sources, moves)
        return [
            move for move in moves.values() if move.problem or any(a != b for a, b in move.files)
        ]

    def misplaced(self, unit: Unit, release: Release) -> int:
        """0: where the templates want it, 1: the right folder but another name, 2: elsewhere.

        `release` says what it is, which the unit itself does not know if it is not imported.
        """
        move = self._plan_unit(_Source(unit, release, _common_folder(unit)), [], set())
        if all(old == new for old, new in move.files):
            return 0
        folders = {(posixpath.dirname(old), posixpath.dirname(new)) for old, new in move.files}
        return 1 if not move.folder and all(old == new for old, new in folders) else 2

    def _values(self, unit: Unit, release: Release) -> dict[str, str]:
        game = release.game
        platform = self.platforms[release.platform_id]
        version = unit.version or ""
        if unit.from_version:
            version = f"{unit.from_version} - {version}"
        title = self.titles[game.id]
        year = str(game.year or "")
        return {
            "platform": self.labels[platform.id],
            "title": title,
            "year": "" if year and title.endswith(f"({year})") else year,
            "region": clean(", ".join(unit.regions or release.regions)),
            "version": clean(version),
            "edition": clean(unit.edition or release.edition or ""),
            "role": role_folder(unit.role, unit.extra_kind),
        }

    def _plan_unit(
        self, source: _Source, carried: list[tuple[str, str]], taken: set[str]
    ) -> PlannedMove:
        unit, release = source.unit, source.release
        template = self.templates[self._group(unit, release)]
        values = self._values(unit, release)
        home = self.homes[release.platform_id]
        source.target = render_folder(template["folder"], values, home)
        move = PlannedMove(unit.id, release.game.title, unit.size, [], unit.kind == "folder")

        def current(path: str) -> str:
            for old, new in carried:
                if _under(path, old):
                    path = new + path[len(old) :]
            return path

        if move.folder:
            own = current(unit.path)
            inside = posixpath.join(source.target, posixpath.basename(unit.path))
            # A game unpacked into a folder is the game's folder, if the template has one.
            # Not a platform's folder though: the scanner never takes that for a game.
            options = [inside]
            if (
                unit.role == "base"
                and source.target != home
                and "{title}" in template["folder"]
                and not self.resolver.from_folder(posixpath.basename(source.target))
            ):
                options.insert(0, source.target)
            # A folder called "Soundtrack" or "Extras" becomes the folder for its kind.
            elif unit.role == "extra" and extras.FOLDER.match(posixpath.basename(unit.path)):
                options.insert(0, source.target)
            if own in options:
                move.files = [[own, own]]
                return move
            for target in options:
                move.files = [[own, target]]
                if not _under(target, own) and not self._is_taken(target, own, taken):
                    return move
            move.problem = "target_taken"
            return move

        main_first = sorted((f.path for f in unit.files), key=lambda p: (p != unit.path, p))
        for path in main_first:
            own = current(path)
            rest = path[len(source.home) :].lstrip("/")
            if len(main_first) == 1:
                rest = self._file_name(rest, source, template["file"], values)
            move.files.append([own, posixpath.join(source.target, rest)])
        if any(a != b and self._is_taken(b, a, taken) for a, b in move.files):
            move.problem = "target_taken"
        elif any(b.casefold() in taken for a, b in move.files if a == b):
            move.problem = "target_taken"
        return move

    def _is_taken(self, target: str, own: str, taken: set[str]) -> bool:
        key, own_key = target.casefold(), own.casefold()
        if key == own_key:
            return False  # only upper and lower case change
        if key in taken or key in self.occupied or key in self.folders:
            return True
        # Nor may a planned file or folder lie above or below it.
        above = key
        while above := posixpath.dirname(above):
            if above in self.occupied:
                return True
        return False

    def _file_name(self, name: str, source: _Source, template: str, values: dict[str, str]) -> str:
        unit = source.unit
        if self.platforms[source.release.platform_id].slug in FIXED_NAMES:
            return name
        extension = self.resolver.extension(name) or posixpath.splitext(name)[1]
        extension = name[len(name) - len(extension) :]
        stem = name[: len(name) - len(extension)]
        if double := re.search(r"\.(?:nkit|nsp|xci|iso)$", stem, re.I):
            extension, stem = double[0] + extension, stem[: double.start()]
        if template.strip() == "{name}":
            return name
        # What a checked dump is really called. Anything else keeps the name it has.
        known = unit.dump == "good" and len(unit.dump_names) == 1
        dat = clean(unit.dump_names[0]) if known else stem
        new = render(template, {**values, "name": stem, "dat": dat}) or stem
        return shorten(new, MAX_NAME_BYTES - len(extension.encode())) + extension

    # --- files that belong to no unit ---

    def _companions(self, sources: list[_Source], moves: dict[int, PlannedMove]) -> None:
        """Take along what lies next to a game: covers, savegames, notes."""
        here = [unit for unit in self.units.values() if not unit.missing]
        owned = {f.path for unit in here for f in unit.files}
        others: dict[str, list[str]] = defaultdict(list)
        for path in self.paths:
            if path not in owned:
                others[posixpath.dirname(path)].append(path)
        if not others:
            return
        given: dict[str, tuple[int, str]] = {}  # companion -> (unit, new path)

        # "Game.sfc" comes with "Game.srm", under the same name.
        for source in sources:
            move = moves[source.unit.id]
            if move.folder or move.problem or move.files[0][0] == move.files[0][1]:
                continue
            old, new = move.files[0]
            stem = posixpath.splitext(source.unit.path)[0]
            new_stem = posixpath.splitext(new)[0]
            if old != source.unit.path:
                continue  # inside a folder that moves anyway
            for path in others.get(posixpath.dirname(source.unit.path), ()):
                if path not in given and path.casefold().startswith(stem.casefold() + "."):
                    given[path] = (source.unit.id, new_stem + path[len(stem) :])

        self._keys(here, others, moves, given)

        # What is left in the folder of a game goes along if the whole game does.
        targets: dict[str, set[str | None]] = defaultdict(set)
        first: dict[str, int] = {}
        movable = {source.unit.id for source in sources}
        for source in sources:
            move = moves[source.unit.id]
            stays = move.problem or move.folder or move.files[0][0] == move.files[0][1]
            targets[source.home].add(None if stays else source.target)
            first.setdefault(source.home, source.unit.id)
        for unit in here:
            if unit.id not in movable and unit.files:
                targets[_common_folder(unit)].add(None)
        shelves = set(self.homes.values()) | {"", self.inbox}
        for folder, paths in others.items():
            owner = folder
            while owner and owner not in targets:
                owner = posixpath.dirname(owner)
            shelf = owner in shelves or self.resolver.from_folder(posixpath.basename(owner))
            if shelf and owner not in self.below_games:
                continue
            goals = targets[owner]
            if len(goals) != 1 or None in goals:
                continue
            goal = next(iter(goals))
            for path in paths:
                if path not in given:
                    given[path] = (first[owner], posixpath.join(goal, path[len(owner) + 1 :]))

        # "Release/Game/Game.iso" and "Release/Crack/...": it belongs to the only game there.
        for folder, paths in others.items():
            release = posixpath.dirname(crack_folder(folder + "/x") or "")
            if not release or release in shelves or given.keys() & set(paths):
                continue
            near = {home: found for home, found in targets.items() if _under(home, release)}
            goals = set().union(*near.values())
            if len(goals) == 1 and None not in goals:
                goal, owner_id = next(iter(goals)), first[min(near)]
                for path in paths:
                    given[path] = (owner_id, posixpath.join(goal, path[len(release) + 1 :]))

        planned = {new.casefold() for move in moves.values() for _, new in move.files}
        for path, (unit_id, new) in sorted(given.items()):
            if new == path or (new.casefold() != path.casefold() and self._is_taken(
                new, path, planned
            )):  # fmt: skip
                continue
            planned.add(new.casefold())
            moves[unit_id].companions.append([path, new])

    def _keys(
        self,
        units: list[Unit],
        others: dict[str, list[str]],
        moves: dict[int, PlannedMove],
        given: dict[str, tuple[int, str]],
    ) -> None:
        """Several games in one folder: "SG2CD_Key.txt" belongs to "SG2_D1.iso"."""
        neighbours: dict[str, list[Unit]] = defaultdict(list)
        for unit in units:
            if unit.files and unit.kind != "folder":
                neighbours[posixpath.dirname(unit.path)].append(unit)
        for folder, near in neighbours.items():
            for path in others.get(folder, ()):
                name = posixpath.basename(path)
                if path in given or not (match := _KEY_FILE.match(name)):
                    continue
                owner = _owner_of_key(_compact(match[1]), near)
                move = moves.get(owner.id) if owner else None
                if move is None or move.problem or move.files[0][0] == move.files[0][1]:
                    continue
                given[path] = (owner.id, posixpath.join(posixpath.dirname(move.files[0][1]), name))


def _compact(text: str) -> str:
    return "".join(re.findall(r"[^\W_]", text.casefold()))


def _owner_of_key(key: str, units: list[Unit]) -> Unit | None:
    """By the name of the file, the title or its initials, then by how the file's name starts."""
    if len(key) < 2:
        return None
    best: list[tuple[int, int, str, Unit]] = []
    for unit in units:
        stem = posixpath.splitext(posixpath.basename(unit.path))[0]
        names = {_compact(stem), _compact(_DISC_END.sub("", stem))}
        titles = {unit.game_title, unit.title} | (
            {unit.release.game.title} if unit.release else set()
        )
        initials = {
            "".join(w if w.isdigit() else w[0] for w in re.findall(r"[^\W_]+", t.casefold()))
            for t in titles
        }
        if key in names:
            rank = 0
        elif key in {_compact(t) for t in titles} | initials:
            rank = 1
        elif any(n.startswith(key) and not n[len(key)].isdigit() for n in names):
            rank = 2
        else:
            continue
        best.append((rank, len(stem), unit.path, unit))
    return min(best, key=lambda b: b[:3])[3] if best else None


# --- playing it through ---


def drop_regrouped(
    moves: list[PlannedMove],
    unit_files: dict[int, list[str]],
    listing: list[FileEntry],
    resolver: PlatformResolver,
    read_text: Callable[[str], str | None],
    inbox: str | None = None,
) -> None:
    """Mark moves after which a scan would put files together differently."""
    texts: dict[str, str | None] = {}

    def read(path: str) -> str | None:
        if path not in texts:
            texts[path] = read_text(path)
        return texts[path]

    now, _ = detect_units(listing, resolver, read, inbox=inbox)
    found_now = {f.path: frozenset(g.path for g in unit.files) for unit in now for f in unit.files}
    for move in moves:
        files = unit_files[move.unit_id]
        if not move.problem and any(found_now.get(path) != frozenset(files) for path in files):
            move.problem = "changed_on_disk"
    groups = set(found_now.values())

    while active := _drop_stranded(moves, unit_files):
        relocated = _relocate([f.path for f in listing], active)
        back = {new: old for old, new in relocated.items()}
        if len(back) != len(listing):  # something has turned up there since
            wanted = Counter(relocated.values())
            for move in active:
                if any(wanted[new] > 1 for _, new in move.files + move.companions) or move.folder:
                    move.problem = "target_taken"
            continue
        later, _ = detect_units(
            [FileEntry(relocated[f.path], f.size, f.mtime_ns) for f in listing],
            resolver,
            lambda path, back=back: read(back[path]),
            inbox=inbox,
        )
        found_later = {frozenset(back[f.path] for f in unit.files) for unit in later}
        broken = groups - found_later
        added = found_later - groups
        if not broken and not added:
            return
        affected = set().union(*broken, *added)
        owners = {path: move for move in active for path in unit_files[move.unit_id]}
        owners |= {old: move for move in active for old, _ in move.companions}
        culprits = {id(move): move for path in affected if (move := owners.get(path))}
        if not culprits:
            # Files that stay are affected, so it is something that arrives or leaves there.
            near = {posixpath.dirname(path) for path in affected}
            culprits = {
                id(move): move
                for move in active
                if any(posixpath.dirname(path) in near for pair in move.files for path in pair)
            } or {id(move): move for move in active}
        for move in culprits.values():
            move.problem = "regrouped"


def _drop_stranded(moves: list[PlannedMove], unit_files: dict[int, list[str]]) -> list[PlannedMove]:
    """Return the moves without a problem, after marking those whose folder stays after all."""
    active = [move for move in moves if not move.problem]
    carriers = [move.files[0][1] for move in active if move.folder]
    for move in active:
        old = move.files[0][0]
        original = any(path == old or _under(path, old) for path in unit_files[move.unit_id])
        if not original and not any(_under(old, carrier) for carrier in carriers):
            move.problem = "regrouped"
    return [move for move in active if not move.problem]


def _relocate(paths: list[str], moves: Iterable[PlannedMove]) -> dict[str, str]:
    """Map each path to where it is after the moves, carried out in this order."""
    moves = list(moves)
    folders = [tuple(move.files[0]) for move in moves if move.folder]
    single = {
        old: new for move in moves if not move.folder for old, new in move.files + move.companions
    }
    result = {}
    for path in paths:
        new = path
        for old, target in folders:
            if _under(new, old):
                new = target + new[len(old) :]
        result[path] = single.get(new, new)
    return result


def as_columns(move: PlannedMove) -> dict[str, Any]:
    return {
        "unit_id": move.unit_id,
        "title": move.title,
        "size": move.size,
        "files": move.files,
        "companions": move.companions,
        "mode": move.mode,
        "state": "blocked" if move.problem else "planned",
        "problem": move.problem,
    }
