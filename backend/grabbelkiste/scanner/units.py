"""Group files that only make sense together into units.

Works on a list of files relative to the root folder; the only file contents it looks at
are the small text files that list other files (.cue, .gdi, .m3u), through `read_text`.
"""

import posixpath
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace

from grabbelkiste import archives
from grabbelkiste.scanner import extras
from grabbelkiste.scanner.names import DISC, DISC_SUFFIX, ROLE_WORDS, ParsedName, parse_name
from grabbelkiste.scanner.platforms import ARCHIVES, PlatformInfo, PlatformResolver


@dataclass(frozen=True)
class FileEntry:
    path: str  # relative to the root folder, "/" as separator
    size: int
    mtime_ns: int


@dataclass
class Unit:
    kind: str  # single, disc_image, multi_disc, archive_parts, installer, folder
    path: str  # the main file, or the folder for kind "folder"
    files: list[FileEntry]
    platform: PlatformInfo | None
    name: ParsedName
    issues: list[str] = field(default_factory=list)
    extra: str | None = None  # for extras: manual, soundtrack, ... (see extras.KINDS)


@dataclass
class _Group:
    """A unit in the making."""

    kind: str
    main: str
    members: list[str]
    label: str  # file name without extension, used for the title
    extension: str
    issues: set[str] = field(default_factory=set)
    disc_label: str | None = None  # the label without "(Disc 1)"


ReadText = Callable[[str], str | None]
# Looks into a disc image or a .zip and returns the slug of its platform.
IdentifyDisc = Callable[[str], str | None]

_INSTALLERS = {"setup.exe", "install.exe", "autorun.exe", "setup.msi", "install.sh"}
# Unpacked console games are recognised by the folders they always contain.
_CONSOLE_FOLDERS = [({"ps3_game"}, "ps3"), ({"code", "content", "meta"}, "wiiu")]
_ROLE_FOLDER = re.compile(
    r"^(?:(updates?)|(patch(?:es)?|hotfix(?:es)?)|(dlcs?|addons?|add-ons?)|(extras?))(?=$|[\s_.-])",
    re.I,
)
# "Crack", "NoCD", "Some.Game.Crack.Only-GROUP"; not "Some.Game.Incl.Crack", which has it all,
# nor "Crack the Safe".
_CRACK_FOLDER = re.compile(
    r"^(?:(?:crack|no[\s_-]?(?:cd|dvd))(?:s|[\s_-]?fix)?|keygen)(?:-[a-z0-9]+)?$"
    r"|(?:^|[\s_.-])(?:crack(?:fix)?[\s_.-]only|crackfix)(?=$|[\s_.-])",
    re.I,
)
_GENERIC = re.compile(
    r"^(?:setup|install(?:er)?|autorun|game|rom|image|track|base|(?:disc|disk|cd|dvd)[\s_-]*[\da-d]?)$",
    re.I,
)
_DISC_FOLDER = re.compile(r"^(?:disc|disk|cd|dvd)[\s_-]*[\da-d]{0,2}$", re.I)
_DOCUMENTS = re.compile(r"^(?:readme|changelog|license|licence|contributing)\b", re.I)
_CUE_FILE = re.compile(r'^\s*FILE\s+(?:"([^"]+)"|(\S+))', re.I | re.M)
_GDI_TRACK = re.compile(r'^[ \t]*(?:\d+[ \t]+){4}(?:"([^"]+)"|(\S+))', re.M)
# "Patch 1.3": says what it is, but not for which game.
_ROLE_ONLY = re.compile(r"^(update|patch|hotfix|dlc)[\s._-]*v?(\d[\d.]*)?$", re.I)

# (pattern for a part, which part is the main file, number of the first part)
_PARTS = [
    (re.compile(r"^(?P<stem>.+)\.(?P<ext>7z|zip|rar)\.(?P<n>\d{3})$", re.I), None, 1),
    (re.compile(r"^(?P<stem>.+)\.part(?P<n>\d+)\.(?P<ext>rar)$", re.I), None, 1),
    (re.compile(r"^(?P<stem>.+)\.r(?P<n>\d{2,3})$", re.I), ".rar", 0),
    (re.compile(r"^(?P<stem>.+)\.z(?P<n>\d{2})$", re.I), ".zip", 1),
]
# A self-extracting archive starts with "game.part1.exe", the rest is "game.part2.rar".
_SELF_EXTRACTING = re.compile(r"^(?P<stem>.+)\.part0*1\.exe$", re.I)
_INSTALLER_PART = re.compile(r"^(?P<stem>.+)-(?P<n>\d+)[a-z]?\.bin$", re.I)

# Folders inside an unpacked PC game where its programs lie.
_PROGRAM_FOLDER = re.compile(
    r"^(?:bin(?:aries)?|win(?:32|64)|x(?:86|64)(?:_64)?|system|release)$", re.I
)
_OWN_INSTALLER = re.compile(r"^(?:setup|patch|install)[\s_.-]", re.I)
_IMAGES = frozenset({".iso", ".mds", ".cue", ".ccd"})
# Too many platforms and programs use these to mean anything outside a platform's folder.
_AMBIGUOUS = frozenset({".bin", ".img"})
# Lists of handheld games number them: "0168 - Some Game".
_NUMBERED = {"nds", "gba", "psp", "3ds"}
_EDITION_FOLDER = re.compile(r"^(?:[\w'-]+ ){1,2}(?:edition|collection)$", re.I)

# What comes along with a game, as GOG names it: "some_game_soundtrack_mp3".
_EXTRA = re.compile(
    r"\b(?:soundtracks?|ost|artbook\d?|artworks?|concept art|wallpapers?|making of|avatars?"
    r"|behind the scenes|interviews?|inspired by|gameguide)\b"
    r"|\b(?:manuals?|handbook|guide|book|posters?|comics?|comix|videos?|music|songs?|pictures?"
    r"|compendium)(?: (?:mp3|flac|wav|ogg|pdf|en|eng|de|ger|english|german|hd|rev|new|\d+))*$"
)


def detect_units(
    files: Iterable[FileEntry],
    resolver: PlatformResolver,
    read_text: ReadText,
    identify_disc: IdentifyDisc = lambda path: None,
    inbox: str | None = None,
) -> tuple[list[Unit], int]:
    """Return the units, and how many files belong to none.

    What lies in the inbox is looked at as if that were a root folder of its own: it has
    nothing to do with the files around it, and its name is not a game's.
    """
    if inbox is None:
        return _Detector(files, resolver, read_text, identify_disc).run()
    prefix = inbox + "/"
    inside, outside = [], []
    for entry in files:
        (inside if entry.path.startswith(prefix) else outside).append(entry)
    units, unused = _Detector(outside, resolver, read_text, identify_disc).run()
    arrived, unused_there = _Detector(
        [replace(f, path=f.path[len(prefix) :]) for f in inside],
        resolver,
        lambda path: read_text(prefix + path),
        lambda path: identify_disc(prefix + path),
    ).run()
    for unit in arrived:
        unit.path = prefix + unit.path
        unit.files = [replace(f, path=prefix + f.path) for f in unit.files]
    return sorted(units + arrived, key=lambda u: u.path), unused + unused_there


def crack_folder(path: str) -> str | None:
    """The folder above `path` that holds replacements for a game's files, if there is one.

    What lies in it is no game of its own. That must not depend on what lies next to it, or
    moving the game away would turn the rest into one.
    """
    found = None
    while path := posixpath.dirname(path):
        if _CRACK_FOLDER.search(posixpath.basename(path)):
            found = path
    return found


class _Detector:
    def __init__(
        self,
        files: Iterable[FileEntry],
        resolver: PlatformResolver,
        read_text: ReadText,
        identify_disc: IdentifyDisc,
    ) -> None:
        self.files = {f.path: f for f in sorted(files, key=lambda f: f.path)}
        self.resolver = resolver
        self.read_text = read_text
        self.identify_disc = identify_disc
        # Sheets written on Windows often differ from the files in upper and lower case.
        self.by_lower = {path.lower(): path for path in self.files}
        self.claimed: set[str] = set()
        self.groups: dict[str, _Group] = {}

    def run(self) -> tuple[list[Unit], int]:
        units = self._folder_units()
        self.claimed.update(path for path in self.files if crack_folder(path))
        self._archive_parts()
        self._installers()
        self._disc_images()
        self._singles()
        self._playlists()
        self._multi_disc()
        self._count_images()
        for group in self.groups.values():
            if unit := self._finish(group):
                units.append(unit)
        units += self._loose_extras(units)
        _relate_neighbours(units)
        for unit in units:
            if unit.name.role == "extra" and unit.extra is None:
                unit.extra = _extra_kind(unit)
        used = {f.path for unit in units for f in unit.files}
        return sorted(units, key=lambda u: u.path), len(self.files) - len(used)

    def _free(self) -> list[str]:
        return [path for path in self.files if path not in self.claimed]

    def _add(self, group: _Group) -> None:
        self.groups[group.main] = group
        self.claimed.update(group.members)

    def _find(self, path: str) -> str | None:
        return path if path in self.files else self.by_lower.get(path.lower())

    # --- unpacked games ---

    def _folder_units(self) -> list[Unit]:
        found: dict[str, str | None] = {}  # folder -> platform slug, if the content tells
        children: dict[str, set[str]] = defaultdict(set)
        for path in self.files:
            parts = path.split("/")
            for depth in range(1, len(parts) - 1):
                children["/".join(parts[:depth])].add(parts[depth].lower())
            folder, name = posixpath.split(path)
            if name.lower() in _INSTALLERS:
                while _DISC_FOLDER.match(posixpath.basename(folder)):
                    folder = posixpath.dirname(folder)
                extension = self.resolver.extension(name)
                accepted, platform = self.resolver.resolve(_folders(folder), extension)
                if accepted and (platform is None or platform.category == "pc"):
                    found[folder] = None
        for folder, names in children.items():
            for marker, slug in _CONSOLE_FOLDERS:
                if marker <= names:
                    found[folder] = slug

        for folder in self._unpacked_games():
            found.setdefault(folder, None)

        # Never swallow a whole platform folder because of a stray setup.exe.
        tops: dict[str, str | None] = {}
        for folder in sorted(found):
            if not folder or self.resolver.from_folder(posixpath.basename(folder)):
                continue
            if crack_folder(folder + "/x"):
                continue
            if self._unit_folder(folder + "/x", tops) is None:
                tops[folder] = found[folder]

        members = defaultdict(list)
        for path, entry in self.files.items():
            if (top := self._unit_folder(path, tops)) is not None:
                members[top].append(entry)
                self.claimed.add(path)
        units = []
        for folder, entries in members.items():
            platform = self._folder_platform(folder, tops[folder], entries)
            name = parse_name(self._meaningful_name(posixpath.basename(folder), folder))
            self._role_from_folder(name, posixpath.dirname(folder))
            units.append(Unit("folder", folder, entries, platform, name))
        return units

    def _unpacked_games(self) -> Iterable[str]:
        """Folders of PC games that were installed or unpacked: a program with its libraries."""
        contents: dict[str, set[str]] = defaultdict(set)
        for path in self.files:
            folder, name = posixpath.split(path)
            extension = posixpath.splitext(name)[1].lower()
            if extension == ".exe" and _OWN_INSTALLER.match(name):
                extension = "installer"
            contents[folder].add(extension)
        # Other games lying next to it: rather a folder of downloads.
        foreign = ARCHIVES | _IMAGES | {"installer"}
        for folder, extensions in contents.items():
            if not {".exe", ".dll"} <= extensions or extensions & foreign:
                continue
            while _PROGRAM_FOLDER.match(posixpath.basename(folder)):
                folder = posixpath.dirname(folder)
            platforms = self.resolver.candidates(_folders(folder))
            if contents[folder] & foreign or any(p.category != "pc" for p in platforms):
                continue
            yield folder

    @staticmethod
    def _unit_folder(path: str, tops: dict[str, str | None]) -> str | None:
        parts = path.split("/")
        for depth in range(1, len(parts)):
            folder = "/".join(parts[:depth])
            if folder in tops:
                # "Game/Patches/..." next to the installer holds units of its own.
                nested = depth < len(parts) - 1 and (
                    _ROLE_FOLDER.match(parts[depth]) or extras.FOLDER.match(parts[depth])
                )
                return None if nested else folder
        return None

    def _folder_platform(
        self, folder: str, slug: str | None, entries: list[FileEntry]
    ) -> PlatformInfo | None:
        if slug:
            platforms = self.resolver.candidates(_folders(folder))
            return next((p for p in platforms if p.slug == slug), self.resolver.by_slug(slug))
        installers = (e.path for e in entries if posixpath.basename(e.path).lower() in _INSTALLERS)
        extension = self.resolver.extension(next(installers, "game.exe"))
        return self.resolver.resolve(_folders(folder), extension)[1]

    # --- files that belong together ---

    def _archive_parts(self) -> None:
        sets: dict[tuple, dict[int, str]] = defaultdict(dict)
        for path in self._free():
            folder, name = posixpath.split(path)
            for index, (pattern, _, _) in enumerate(_PARTS):
                if match := pattern.match(name):
                    extension = match.groupdict().get("ext")
                    key = (index, folder, match["stem"], extension and extension.lower())
                    sets[key][int(match["n"])] = path
                    break
            if match := _SELF_EXTRACTING.match(name):
                sets[1, folder, match["stem"], "rar"][1] = path
        for (index, folder, stem, extension), parts in sets.items():
            if len(parts) == 1 and parts.get(1, "").lower().endswith(".exe"):
                continue
            _, main_suffix, first = _PARTS[index]
            members = [parts[n] for n in sorted(parts)]
            complete = sorted(parts) == list(range(first, first + len(parts)))
            main = members[0]
            if main_suffix:
                head = self._find(posixpath.join(folder, stem + main_suffix))
                if head is None and not complete:
                    continue  # ".r05" alone is more likely something else
                complete = complete and head is not None
                main = head or main
                members = ([head] if head else []) + members
                extension = main_suffix[1:]
            group = _Group("archive_parts", main, members, stem, f".{extension}")
            if not complete:
                group.issues.add("missing_parts")
            self._add(group)

    def _installers(self) -> None:
        """setup_game.exe with setup_game-1.bin, setup_game-2.bin ..."""
        sets: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
        for path in self._free():
            folder, name = posixpath.split(path)
            if match := _INSTALLER_PART.match(name):
                sets[posixpath.join(folder, match["stem"])][int(match["n"])].append(path)
        for stem, parts in sets.items():
            main = self._find(stem + ".exe")
            if main is None or main in self.claimed:
                continue
            members = [main, *(path for n in sorted(parts) for path in parts[n])]
            group = _Group("installer", main, members, posixpath.basename(stem), ".exe")
            if sorted(parts) != list(range(1, len(parts) + 1)):
                group.issues.add("missing_parts")
            self._add(group)

    def _disc_images(self) -> None:
        for path in self._free():
            if path in self.claimed:
                continue
            stem, extension = posixpath.splitext(path)
            extension = extension.lower()
            if extension in (".cue", ".gdi"):
                tracks, missing = self._sheet_tracks(path, stem, extension)
            elif extension in (".ccd", ".mds"):
                wanted = (".img", ".sub") if extension == ".ccd" else (".mdf",)
                tracks = [t for suffix in wanted if (t := self._find(stem + suffix))]
                missing = self._find(stem + wanted[0]) is None
            else:
                continue
            tracks = [t for t in dict.fromkeys(tracks) if t not in self.claimed]
            group = _Group("disc_image", path, [path, *tracks], posixpath.basename(stem), extension)
            if missing:
                group.issues.add("missing_files")
            self._add(group)

    def _sheet_tracks(self, path: str, stem: str, extension: str) -> tuple[list[str], bool]:
        pattern = _CUE_FILE if extension == ".cue" else _GDI_TRACK
        names = [a or b for a, b in pattern.findall(self.read_text(path) or "")]
        references = [self._reference(path, name) for name in names]
        if references and all(references):
            return [r for r in references if r], False
        # Renamed by hand without updating the sheet: fall back to matching names.
        similar = re.compile(re.escape(stem) + r"(?:\s*\(track \d+\))?\.(?:bin|img|raw|wav)", re.I)
        fallback = [p for p in self._siblings(path) if similar.fullmatch(p)]
        return [r for r in references if r] + fallback, len(fallback) < max(len(names), 1)

    def _siblings(self, path: str) -> list[str]:
        if not hasattr(self, "_by_folder"):
            self._by_folder: dict[str, list[str]] = defaultdict(list)
            for other in self.files:
                self._by_folder[posixpath.dirname(other)].append(other)
        return self._by_folder[posixpath.dirname(path)]

    def _reference(self, sheet: str, name: str) -> str | None:
        target = posixpath.join(posixpath.dirname(sheet), name.strip().replace("\\", "/"))
        return self._find(posixpath.normpath(target))

    def _singles(self) -> None:
        for path in self._free():
            name = posixpath.basename(path)
            extension = self.resolver.extension(name)
            if not extension or extension == ".m3u" or _DOCUMENTS.match(name):
                continue
            folders = _folders(posixpath.dirname(path))
            if extension in _AMBIGUOUS and not self.resolver.candidates(folders):
                continue
            if self.resolver.resolve(folders, extension, name)[0]:
                self._add(_Group("single", path, [path], name[: -len(extension)], extension))

    # --- what comes along with a game ---

    def _loose_extras(self, units: list[Unit]) -> list[Unit]:
        """Manuals, music, pictures and videos that are no game themselves.

        They count where it is clear which game they belong to: in a folder of extras
        below the game, or next to it. A file that says what it is, like "Comet Kart
        Manual.pdf", needs no game next to it. Other pictures and videos are left alone,
        as many collections keep box art and previews next to their games.
        """
        beside: dict[str, list[Unit]] = defaultdict(list)
        for unit in units:
            if unit.name.role == "base":
                beside[posixpath.dirname(unit.path)].append(unit)
        own_folder = {unit.path: unit for unit in units if unit.kind == "folder"}
        found: list[Unit] = []
        by_folder: dict[str, list[str]] = defaultdict(list)
        for path in self._free():
            folder, name = posixpath.split(path)
            if self.resolver.extension(name) or _DOCUMENTS.match(name):
                continue
            if (top := self._extras_folder(folder)) is not None:
                by_folder[top].append(path)
                continue
            extension = extras.file_type(name)
            label = posixpath.splitext(name)[0]
            said = extras.NAMED.search(extras.words(label))
            # Pictures and videos named like the game are mostly box art and previews.
            if not extension or extension in extras.SHOWN and not said:
                continue
            if said or beside[folder]:
                found += self._extra(path, [path], label, beside[folder], said is not None)

        for top, paths in by_folder.items():
            # "Game/Extras/Soundtrack" after organizing: the game is above both.
            parent = posixpath.dirname(top)
            while extras.FOLDER.match(posixpath.basename(parent)):
                parent = posixpath.dirname(parent)
            game = own_folder.get(parent)
            others = [game] if game else beside[parent]
            named = bool(parent) and not self.resolver.from_folder(posixpath.basename(parent))
            # "Game/PC/Soundtrack": below a platform's folder that holds one game only.
            alone = {unit.name.title for unit in others}
            game_first = len(alone) == 1 and _shares_a_word(
                posixpath.basename(posixpath.dirname(parent)), next(iter(alone))
            )
            if game or named or game_first:
                # Everything in it goes along, under the game's name.
                if game or not named:
                    label = (game or others[0]).name.title
                else:
                    label = posixpath.basename(parent)
                kind = extras.kind_of([posixpath.basename(top)], map(extras.file_type, paths))
                found += self._extra(top, paths, label, others, True, kind, single=False)
                continue
            # "snes/Manuals/Comet Kart (Europe).pdf": each one names its game.
            for path in paths:
                label = posixpath.splitext(posixpath.basename(path))[0]
                if extras.file_type(path):
                    kind = extras.kind_of(
                        [posixpath.basename(top), label], [extras.file_type(path)]
                    )
                    found += self._extra(path, [path], label, beside[parent], True, kind)
        return found

    def _extras_folder(self, folder: str) -> str | None:
        """The folder of extras that `folder` is or lies in, but not above a platform's."""
        parts = _folders(folder)
        for depth in range(len(parts), 0, -1):
            name = parts[depth - 1]
            if extras.FOLDER.match(name):
                return "/".join(parts[:depth])
            if self.resolver.from_folder(name):
                return None
        return None

    def _extra(
        self,
        path: str,
        members: list[str],
        label: str,
        games: list[Unit],
        sure: bool,
        kind: str | None = None,
        single: bool = True,
    ) -> list[Unit]:
        bare = extras.without_extra_words(label) or label
        name = parse_name(self._meaningful_name(bare, posixpath.dirname(path)))
        titles = [game.name.title for game in games]
        if len(titles) == 1 and not sure:
            name.title = titles[0]  # the only game there, and the file says nothing else
        elif (
            titles and (title := _closest(name.title, titles)) and _shares_a_word(title, name.title)
        ):
            name.title = title
        elif not sure or not name.title.strip() or _GENERIC.match(name.title):
            return []
        name.role, name.version = "extra", None
        platform = next((g.platform for g in games if g.name.title == name.title), None)
        if platform is None:
            candidates = self.resolver.candidates(_folders(posixpath.dirname(path)))
            platform = candidates[0] if candidates else None
        if kind is None:
            kind = extras.kind_of([label], [extras.file_type(path)])
        self.claimed.update(members)
        files = [self.files[member] for member in members]
        return [Unit("single" if single else "folder", path, files, platform, name, [], kind)]

    # --- several discs ---

    def _playlists(self) -> None:
        owner = {member: main for main, group in self.groups.items() for member in group.members}
        for path in self.files:
            if path in self.claimed or not path.lower().endswith(".m3u"):
                continue
            lines = (line.strip() for line in (self.read_text(path) or "").splitlines())
            names = [line for line in lines if line and not line.startswith("#")]
            references = [self._reference(path, name) for name in names]
            discs = list(dict.fromkeys(owner[r] for r in references if r in owner))
            if not discs or any(d not in self.groups for d in discs):
                continue  # a music playlist, or discs another playlist already took
            label = posixpath.basename(path)[: -len(".m3u")]
            group = self._merge(path, [path], discs, label)
            if not all(references):
                group.issues.add("missing_discs")

    def _multi_disc(self) -> None:
        """Discs without a playlist: same name apart from "(Disc 1)", "(Disc 2)" ..."""
        sets: dict[tuple[str, str], dict[int, str]] = defaultdict(dict)
        totals: dict[tuple[str, str], int] = defaultdict(int)
        for main, group in self.groups.items():
            pattern = DISC
            match = DISC.search(group.label)
            if not match and group.extension in _IMAGES:
                pattern = DISC_SUFFIX
                match = DISC_SUFFIX.search(group.label)
            if group.kind == "multi_disc" or not match:
                continue
            number = int(match[1]) if match[1].isdigit() else ord(match[1].lower()) - 96
            # Strip the disc from folders too: "Game (Disc 1)/Game (Disc 1).cue"
            folder = DISC.sub("", posixpath.dirname(main))
            bare = pattern.sub("", group.label)
            group.disc_label = bare
            key = (posixpath.join(folder, bare).lower(), group.extension)
            sets[key][number] = main
            totals[key] = max(totals[key], int(match[2] or 0))
        for key, discs in sets.items():
            numbers = sorted(discs)
            missing = numbers != list(range(1, max(numbers[-1], totals[key]) + 1))
            first = discs[numbers[0]]
            if len(discs) == 1:
                group = self.groups[first]
                group.label = group.disc_label or group.label
            else:
                label = self.groups[first].disc_label or self.groups[first].label
                group = self._merge(first, [], [discs[n] for n in numbers], label)
            if missing:
                group.issues.add("missing_discs")

    def _merge(self, main: str, extra: list[str], discs: list[str], label: str) -> _Group:
        parts = [self.groups.pop(disc) for disc in discs]
        members = extra + [member for part in parts for member in part.members]
        issues = set().union(*(part.issues for part in parts))
        group = _Group("multi_disc", main, members, label, parts[0].extension, issues)
        self._add(group)
        return group

    # --- platform and name ---

    def _finish(self, group: _Group) -> Unit | None:
        folder = posixpath.dirname(group.main)
        accepted, platform = self.resolver.resolve(_folders(folder), group.extension, group.label)
        if not accepted:
            return None
        if platform is None and group.extension == ".iso":
            first = next(m for m in group.members if m.lower().endswith(".iso"))
            if slug := self.identify_disc(first):
                platform = self.resolver.by_slug(slug)
        # Only a folder decides over the contents: a .rar is not for Windows if a ROM is in it.
        named = bool(self.resolver.candidates(_folders(folder)))
        if not named and group.extension in archives.READABLE and group.kind == "single":
            if slug := self.identify_disc(group.main):
                platform = self.resolver.by_slug(slug)
        label = re.sub(r"(?:\s*\.(?:nkit|nsp|xci|iso))+$", "", group.label, flags=re.I)
        if platform and platform.slug in _NUMBERED:
            label = re.sub(r"^\d{4} - (?=\S)", "", label)
        if platform and platform.category == "pc":
            label = self._title_from_folder(label, group, folder) or label
        if role_only := _ROLE_ONLY.match(label):
            name = parse_name(self._meaningful_name("setup", folder))
            name.role, name.version = ROLE_WORDS[role_only[1].lower()], role_only[2]
        else:
            name = parse_name(self._meaningful_name(label, folder))
            self._role_from_folder(name, folder)
        files = [self.files[path] for path in dict.fromkeys(group.members)]
        return Unit(group.kind, group.main, files, platform, name, sorted(group.issues))

    def _count_images(self) -> None:
        """Note which disc images lie together, and which folders hold one folder per game."""
        self.images: dict[str, set[str]] = defaultdict(set)
        shelves: dict[str, set[str]] = defaultdict(set)
        for main, group in self.groups.items():
            folder = posixpath.dirname(main)
            if group.extension in _IMAGES:
                self.images[folder].add(group.label)
                if posixpath.dirname(folder) and not self.resolver.candidates(_folders(folder)):
                    shelves[posixpath.dirname(folder)].add(folder)
        self.shelves = {shelf for shelf, folders in shelves.items() if len(folders) >= 3}

    def _title_from_folder(self, label: str, group: _Group, folder: str) -> str | None:
        """Use the folder's name where the file only has a short one: "Some Game 2/SG2.iso"."""
        if " " in label or group.kind == "installer" or _OWN_INSTALLER.match(label):
            return None
        own = posixpath.basename(folder)
        if not own or _GENERIC.match(own) or _ROLE_FOLDER.match(own):
            return None
        if self.resolver.from_folder(own):
            return None
        names = [own]
        shelf = posixpath.dirname(folder)
        if _EDITION_FOLDER.match(own) and posixpath.dirname(shelf):
            names = [f"{posixpath.basename(shelf)} - {own}", own]
            shelf = posixpath.dirname(shelf)
        short = re.sub(r"_v\d+$", "", label, flags=re.I)
        for name in names:
            if _abbreviates(short, name):
                return name
        if group.extension not in _IMAGES:
            return None
        # One folder per game, even if the file's name does not look like it.
        shelved = shelf in self.shelves
        together = self.images[folder]
        first = min(together, key=len)
        if not all(other.lower().startswith(first.lower()) for other in together):
            first, shelved = "", False
        if shelved and label == first:
            return names[0]
        # "Some Game 2/SG2.iso" and "SG2_Addon.iso"
        for other in [first] if shelved else sorted(together - {label}, key=len):
            if label.lower().startswith(other.lower()) and (shelved or _abbreviates(other, own)):
                return f"{own} - {label[len(other) :].strip(' _-').replace('_', ' ')}"
        return None

    def _meaningful_name(self, label: str, folder: str) -> str:
        """Name the unit after its folder if the file is just called "setup" or "disc1"."""
        if not _GENERIC.match(label):
            return label
        for name in reversed(_folders(folder)):
            if self.resolver.from_folder(name):
                break
            if not _GENERIC.match(name) and not _ROLE_FOLDER.match(name):
                return name
        return label

    @staticmethod
    def _role_from_folder(name: ParsedName, folder: str) -> None:
        if name.role != "base" or name.external_id and name.external_id.endswith("000"):
            return
        for part in reversed(_folders(folder)):
            if match := _ROLE_FOLDER.match(part):
                name.role = ("update", "patch", "dlc", "extra")[match.lastindex - 1]
                name.version = name.version or parse_name(part).version
                return


def _shares_a_word(one: str, other: str) -> bool:
    return bool(set(_letters_words(one)) & set(_letters_words(other)))


def _letters_words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def _extra_kind(unit: Unit) -> str:
    """Extras found by their folder or GOG name: what their names and files say."""
    names = [posixpath.basename(unit.path), *_folders(posixpath.dirname(unit.path))[-2:]]
    return extras.kind_of(names, (extras.file_type(f.path) for f in unit.files))


def _letters(text: str) -> str:
    return "".join(re.findall(r"[^\W_]", text.lower()))


def _abbreviates(short: str, name: str) -> bool:
    """Whether "MBE2" can stand for "Moon Base - Eclipse 2"."""
    wanted = _letters(short)
    letters = _letters(re.sub(r"^(?:the|der|die|das) ", "", name, flags=re.I))
    if len(wanted) < 2 or wanted[0] != letters[:1]:
        return False
    number = re.search(r"\d+$", wanted)
    if number and number[0] not in re.findall(r"\d+", name):
        return False  # part 2 is not part 3
    remaining = iter(letters)
    return all(letter in remaining for letter in wanted)


def _relate_neighbours(units: list[Unit]) -> None:
    """Recognise extras and add-ons by the game that lies in the same folder."""
    by_folder: dict[str, list[Unit]] = defaultdict(list)
    for unit in units:
        if unit.platform and unit.platform.category == "pc" and unit.kind != "folder":
            by_folder[posixpath.dirname(unit.path)].append(unit)
    for neighbours in by_folder.values():
        extras, bases = [], []
        for unit in neighbours:
            if unit.name.role != "base":
                continue
            words = " ".join(re.findall(r"[^\W_]+", unit.name.title.lower()))
            archive = posixpath.splitext(unit.path)[1].lower() in ARCHIVES
            (extras if archive and _EXTRA.search(words) else bases).append(unit)
        # Same version, longer name: "Some Game - More Levels" belongs to "Some Game".
        for unit in bases:
            title = unit.name.title.lower()
            if unit.name.version and any(
                other.name.version == unit.name.version
                and title.startswith(other.name.title.lower() + " ")
                for other in bases
            ):
                unit.name.role = "dlc"
        bases = [unit for unit in bases if unit.name.role == "base"]
        installers = [u for u in bases if u.path.lower().endswith((".exe", ".msi", ".sh", ".pkg"))]
        games = [unit.name.title for unit in installers or bases]
        for extra in extras if games else []:
            extra.name.role = "extra"
            if title := _closest(extra.name.title, games):
                extra.name.title = title


def _closest(title: str, games: list[str]) -> str | None:
    """The game that shares the most words at the start, if one does or there is only one."""
    if len(set(games)) == 1:
        return games[0]

    def shared(game: str) -> int:
        pairs = zip(title.lower().split(), game.lower().split(), strict=False)
        return next((n for n, (a, b) in enumerate(pairs) if a != b), len(title.split()))

    best = max(sorted(games, key=len), key=shared)
    return best if shared(best) else None


def _folders(folder: str) -> list[str]:
    return [part for part in folder.split("/") if part]
