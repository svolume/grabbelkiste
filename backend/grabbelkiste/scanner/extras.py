"""What comes along with a game: manuals, soundtracks, artbooks, wallpapers, videos.

Only names and file types are looked at. Which game an extra belongs to is settled in
units.py, by the folder it lies in or the game next to it.
"""

import posixpath
import re
from collections import Counter
from collections.abc import Iterable

KINDS = ("manual", "soundtrack", "artbook", "wallpaper", "video", "other")

_BY_TYPE = {
    "manual": {".pdf", ".epub", ".djvu", ".chm"},
    "soundtrack": {".mp3", ".flac", ".ogg", ".opus", ".wav", ".m4a", ".aac"},
    "artbook": {".cbz", ".cbr"},
    "wallpaper": {".jpg", ".jpeg", ".png", ".webp", ".bmp"},
    "video": {".mp4", ".mkv", ".avi", ".webm", ".mov", ".wmv"},
}
KIND_OF_TYPE = {extension: kind for kind, types in _BY_TYPE.items() for extension in types}
SHOWN = _BY_TYPE["wallpaper"] | _BY_TYPE["video"]

_BY_WORD = [
    ("manual", r"manuals?|handbooks?|handb(?:ue|ü)ch(?:er)?|anleitung|guides?|gameguide"
     r"|compendium|reference card|quick ?start|scans?"),
    ("soundtrack", r"soundtracks?|ost|music|songs?|audio|score"),
    ("artbook", r"artbooks?\d?|artworks?|concept ?art|art|comics?|comix|books?"),
    ("wallpaper", r"wallpapers?|avatars?|posters?|backgrounds?|pictures?"),
    ("video", r"making ?of|videos?|trailers?|behind the scenes|interviews?"),
]  # fmt: skip
_KIND_WORDS = [(kind, re.compile(rf"(?:^|\s)(?:{words})(?=$|\s)")) for kind, words in _BY_WORD]
# A name that says it is an extra, whatever game it belongs to.
NAMED = re.compile(
    r"(?:^|\s)(?:" + "|".join(words for _, words in _BY_WORD) + r"|extras?|bonus|goodies)(?=$|\s)"
)
# Folders that hold nothing but extras.
FOLDER = re.compile(
    r"^(?:extras?|bonus(?:es)?|goodies|manuals?|handbooks?|handb(?:ue|ü)ch(?:er)?|anleitungen"
    r"|ost|soundtracks?|artbooks?|artworks?|wallpapers?|scans|making[\s_-]?of)$",
    re.I,
)
# The kind's own folder below "Extras" when organizing.
FOLDERS = {
    "manual": "Manuals", "soundtrack": "Soundtrack", "artbook": "Artbook",
    "wallpaper": "Wallpapers", "video": "Videos",
}  # fmt: skip


def words(text: str) -> str:
    """ "Moon_Base-Soundtrack (MP3)" -> "moon base soundtrack mp3"."""
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def without_extra_words(label: str) -> str:
    """ "Moon Base - Manual (EN)" -> "Moon Base"; the rest of the name says which game."""
    plain = words(label)
    found = NAMED.search(plain)
    if not found:
        return label
    # Cut the original label before the first extra word, keeping its spelling.
    count = len(plain[: found.start()].split())
    parts = re.findall(r"[^\W_]+|[\W_]+", label)
    kept, seen = [], 0
    for part in parts:
        if re.match(r"[^\W_]", part):
            if seen == count:
                break
            seen += 1
        kept.append(part)
    return "".join(kept).strip(" _-.([")


def kind_of(names: Iterable[str], extensions: Iterable[str]) -> str:
    """What sort of extra it is: by what its names say, else by most of its files."""
    text = " ".join(words(name) for name in names)
    for kind, pattern in _KIND_WORDS:
        if pattern.search(text):
            return kind
    kinds = Counter(KIND_OF_TYPE[e] for e in extensions if e in KIND_OF_TYPE)
    return kinds.most_common(1)[0][0] if kinds else "other"


def file_type(path: str) -> str:
    extension = posixpath.splitext(path)[1].lower()
    return extension if extension in KIND_OF_TYPE else ""
