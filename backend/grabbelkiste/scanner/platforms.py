"""Work out which platform a file belongs to from its folders and extension."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

ARCHIVES = frozenset({".zip", ".7z", ".rar"})
# Small text files that list the parts of a disc image or the discs of a game.
SHEETS = frozenset({".cue", ".gdi", ".ccd", ".mds", ".m3u"})


@dataclass(frozen=True)
class PlatformInfo:
    id: int
    slug: str
    category: str
    folder_names: frozenset[str]
    extensions: frozenset[str]
    name: str = ""

    def accepts(self, extension: str) -> bool:
        return extension in self.extensions or extension in ARCHIVES or extension in SHEETS


def _normalize(name: str) -> str:
    return re.sub(r"[\s_-]+", " ", name).strip().lower()


# "NES 1090 ROMS", "PS2 - Games": words that only say that it is a collection.
_COLLECTION = re.compile(
    r"\b(?:roms?|isos?|games|spiele|collection|sammlung|romset|fullset|complete set)\b", re.I
)


# "some_game_1_0_2_48364.sh", "patch_some_game_2.1.sh"
_SHELL_INSTALLER = re.compile(r"^(?:gog|setup|patch|install)_\w|_\d{4,}(?:\.sh)?$", re.I)


class PlatformResolver:
    def __init__(
        self,
        platforms: Iterable[PlatformInfo],
        fixed: int | None = None,
        root_name: str = "",
    ) -> None:
        """`fixed` is the platform set on the root folder, `root_name` its own folder name."""
        self._platforms = list(platforms)
        self._fixed = next((p for p in self._platforms if p.id == fixed), None)
        # The full name counts too, unless another platform uses it as a folder name.
        self._by_folder = {_normalize(p.name): p for p in self._platforms if p.name}
        self._by_folder |= {_normalize(n): p for p in self._platforms for n in p.folder_names}
        self._by_slug = {p.slug: p for p in self._platforms}
        self._root = self.from_folder(root_name)
        self.extensions = (
            frozenset().union(*(p.extensions for p in self._platforms)) | ARCHIVES | SHEETS
        )
        # Longest first, so ".tar.gz" wins over ".gz".
        self._suffixes = sorted(self.extensions, key=len, reverse=True)

    def extension(self, filename: str) -> str:
        """The extension in lower case, or "" if no platform uses it."""
        lower = filename.lower()
        return next((s for s in self._suffixes if lower.endswith(s) and len(lower) > len(s)), "")

    def by_slug(self, slug: str) -> PlatformInfo | None:
        return self._by_slug.get(slug)

    def from_folder(self, name: str) -> PlatformInfo | None:
        """Match "snes", "Game Boy" or "Nintendo - Game Boy Advance (20240101)"."""
        bare = re.sub(r"\s*\([^)]*\)", "", name)
        for part in (name, bare, *reversed(bare.split(" - "))):
            if platform := self._by_folder.get(_normalize(part)):
                return platform
        words = _normalize(_COLLECTION.sub(" ", bare))
        if words != _normalize(bare):
            for part in (words, _normalize(re.sub(r"\b\d+\b", " ", words))):
                if platform := self._by_folder.get(part):
                    return platform
        return None

    def candidates(self, folders: list[str]) -> list[PlatformInfo]:
        """Platforms named by the folders, the closest one first."""
        if self._fixed:
            return [self._fixed]
        found = [p for name in reversed(folders) if (p := self.from_folder(name))]
        return found + ([self._root] if self._root else [])

    def _other_system(
        self, named: list[PlatformInfo], extension: str, name: str
    ) -> PlatformInfo | None:
        """A folder called "PC" or "GOG" may well hold the installer for Linux, too."""
        if self._fixed or any(p.category != "pc" for p in named):
            return None
        if extension == ".sh" and not _SHELL_INSTALLER.search(name):
            return None  # any script
        owners = [p for p in self._platforms if p.category == "pc" and extension in p.extensions]
        return owners[0] if len(owners) == 1 else None

    def resolve(
        self, folders: list[str], extension: str, name: str = ""
    ) -> tuple[bool, PlatformInfo | None]:
        """Return (is this a game file at all, its platform if that is certain)."""
        if not extension:
            return False, None
        if named := self.candidates(folders):
            platform = next((p for p in named if p.accepts(extension)), None)
            platform = platform or self._other_system(named, extension, name)
            return platform is not None, platform
        owners = [p for p in self._platforms if extension in p.extensions]
        if len(owners) == 1:
            return True, owners[0]
        preferred = None
        if extension in (".exe", ".msi"):
            preferred = "windows"
        elif re.search(r"\[01[0-9a-f]{14}\]", name, re.I):
            preferred = "switch"
        platform = self._by_slug.get(preferred) if preferred else None
        return True, platform if platform in owners else None
