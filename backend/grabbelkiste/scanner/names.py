"""Read title, version, region and so on from a file or folder name.

Pure text work. Understands the No-Intro/Redump/TOSEC style of bracketed tags, Switch
title IDs, GOG installers, and falls back to general rules for everything else.
"""

import re
import unicodedata
from dataclasses import dataclass, field


@dataclass
class ParsedName:
    title: str
    role: str = "base"  # base, update, patch, dlc
    version: str | None = None
    # Set for patches that only apply to one earlier version (GOG: 1.2 -> 1.3).
    from_version: str | None = None
    year: int | None = None
    regions: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    # ID from the platform's store, e.g. a Switch title ID or a PlayStation serial.
    external_id: str | None = None
    tags: list[str] = field(default_factory=list)  # anything in brackets not understood


REGIONS = {
    name.lower(): name
    for name in (
        "World Europe USA Japan Asia Australia Austria Belgium Brazil Canada China Denmark "
        "Finland France Germany Greece Ireland Italy Korea Mexico Netherlands Norway Poland "
        "Portugal Russia Scandinavia Spain Sweden Switzerland Taiwan Turkey"
    ).split()
} | {
    "hong kong": "Hong Kong",
    "latin america": "Latin America",
    "new zealand": "New Zealand",
    "south africa": "South Africa",
    "uk": "UK",
    "united kingdom": "UK",
    "eur": "Europe",
    "jpn": "Japan",
}
# Upper-case short codes: GoodTools "(U)" and TOSEC "(DE)".
REGION_CODES = {
    "U": ["USA"], "E": ["Europe"], "J": ["Japan"], "G": ["Germany"], "F": ["France"],
    "S": ["Spain"], "I": ["Italy"], "K": ["Korea"], "W": ["World"], "UE": ["USA", "Europe"],
    "JU": ["Japan", "USA"], "JUE": ["Japan", "USA", "Europe"], "US": ["USA"], "EU": ["Europe"],
    "JP": ["Japan"], "DE": ["Germany"], "FR": ["France"], "GB": ["UK"], "ES": ["Spain"],
    "IT": ["Italy"], "NL": ["Netherlands"], "SE": ["Sweden"], "AU": ["Australia"],
}  # fmt: skip
LANGUAGES = set(
    "en de fr es it pt nl sv no da fi pl ru cs hu tr el ja zh ko ar he ca hr ro sk sl uk th".split()
)
ROLE_WORDS = {
    "base": "base", "update": "update", "upd": "update", "patch": "patch", "hotfix": "patch",
    "dlc": "dlc", "addon": "dlc", "add-on": "dlc",
}  # fmt: skip

DISC = re.compile(
    r"[\s_.-]*[(\[](?:disc|disk|cd|dvd)[\s_]*(\d{1,2}|[a-z])(?:[\s_]*of[\s_]*(\d{1,2}))?[)\]]", re.I
)
# Disc images are often called "SomeGame_D1", "some_game_cd2" or "SomeGameD1".
# "ABCD2" is a title.
DISC_SUFFIX = re.compile(
    r"(?:[\s_.-]+(?:disc|disk|dvd|cd|d)[\s_]?|(?-i:(?:(?<=[a-z]{2})|(?<=[a-z][A-Z]{2}))D))(\d)()$",
    re.I,
)
_TAG = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]|\{([^{}]*)\}")
_SWITCH_ID = re.compile(r"^0[0-9A-F]{15}$", re.I)
_SERIAL = re.compile(r"^[A-Z]{4}[-_ ]?\d{5}$")
_TAG_VERSION = re.compile(r"^(?:v|version |ver )\.?\s*(\d[\w.]*)$", re.I)
_REVISION = re.compile(r"^rev[ .]?([0-9a-z][\w.]*)$", re.I)
_YEAR = re.compile(r"^((?:19|20)\d\d)(?:-\d\d(?:-\d\d)?)?$")
_ARTICLE = re.compile(r"^(.+?), (The|A|An|Der|Die|Das|Le|La|Les|L'|El|Los|Las|Il|Lo)(?=$| - )(.*)$")
# "v1", "v1.2b", "1.2.3"; a bare "2.5" may belong to the title and does not count.
_VERSION = re.compile(
    r"(?:^|[\s._-])(?:v(?:er(?:sion)?)?[\s.]?(\d+(?:\.\d+)*[a-z]?)|(\d+(?:\.\d+){2,}[a-z]?))(?=$|[\s._-])",
    re.I,
)
_END_ROLE = re.compile(
    r"(?:^|[\s._-])(update|patch|hotfix|dlc)(?:[\s._-]+(\d+(?:\.\d+)*[a-z]?))?$", re.I
)
_START_ROLE = re.compile(r"^(update|patch|hotfix|dlc)[\s._-]+(?=\S)", re.I)

_GOG = re.compile(r"^(setup|patch|gog)_", re.I)
# "1.4.2", "1.65b", "1.7.1.r70100", "1.0-t1360-b30"
_GOG_VERSION = re.compile(r"^v?\d+(?:\.[a-z]?\d+)+[a-z]?(?:-[\w.]+)*$", re.I)
_GOG_UPDATE = re.compile(r"^update(\d+[a-z]?)$", re.I)
_GOG_PATCH = re.compile(r"_?\(\d+\)_to_|_to_(?=v?\d+\.\d)", re.I)
_GOG_NOISE = {"-", "prod", "release", "gog", "shipping"}
_GOG_UNIX = re.compile(
    r"^(?:gog_)?([a-z0-9]+(?:_[a-z0-9]+)*?)_(\d{1,3}(?:_\d{1,4})+[a-z]?)(?:_gog)?(?:_\d{4,})+$"
)
# Add-ons sometimes have two build numbers and no version: "some_game_more_songs_249143_32867"
_GOG_BUILDS = re.compile(r"^(?:gog_)?([a-z][a-z0-9]*(?:_[a-z0-9]+)+?)_\d{5,6}_\d{5}$")
# mac: "some_game_enUS_1_84_2_57883"
_GOG_MAC = re.compile(r"^(\w+?)_+[a-z]{2}[A-Z]{2}_(\d{1,4}(?:_\d{1,4})+)(?:_gog)?(?:_\d{4,})*_?$")
_DATE = re.compile(r"^20\d{6}$")

# "Some.Game.MULTi5-GROUP": dumps add languages and who made them.
_DUMP_LANGUAGES = re.compile(r"[._ ]MULTi\d+.*$")
_DUMP_GROUP = re.compile(
    r"-(?:[A-Z]{3,}|[A-Za-z]+\d\w*|[A-Z][a-z]+[A-Z]\w*)(?:[._]Repack)?$|[._]Repack$"
)
_TIMESTAMP = re.compile(r"_1\d{9}$")


def parse_name(name: str) -> ParsedName:
    """Parse a name without its file extension."""
    name = unicodedata.normalize("NFC", name).strip()
    result = _parse_gog(name) or _parse_tagged(name)
    result.title = result.title or name
    return result


def _parse_gog(name: str) -> ParsedName | None:
    if match := _GOG_UNIX.match(name) or _GOG_MAC.match(name):
        return _finish_gog(match[1].split("_"), version=match[2].replace("_", "."))
    if match := _GOG_BUILDS.match(name):
        return _finish_gog(match[1].split("_"), version=None)
    prefix = _GOG.match(name)
    if not prefix:
        return None
    body = name[prefix.end() :]
    if prefix[1].lower() != "patch":
        return _finish_gog(*_split_gog(body))
    if step := _GOG_PATCH.search(body):
        title, start = _split_gog(body[: step.start()], certain=True)
        _, version = _split_gog("_" + body[step.end() :], certain=True)
        result = _finish_gog(title, version)
        result.from_version = start
    else:
        result = _finish_gog(*_split_gog(body))
    result.role = "patch"
    return result


def _split_gog(text: str, certain: bool = False) -> tuple[list[str], str | None]:
    """Split "some_game_1.2_hotfix_(64bit)_(12345)" into title and version.

    `certain` says that there is a version, so that a lone number has to be it.
    """
    text = re.sub(r"(?<=\d)\(([a-z])\)", r"\1", text)  # 1.41(a)
    text = re.sub(r"(?<=\d)_?\((20\d{6})\)", r"-\1", text)  # 2.07(20190131)
    # Other parentheses hold build numbers and "(64bit)".
    words = re.sub(r"\([^)]*\)", "", text).split("_")
    words = [w for w in words if w and not re.fullmatch(r"gog-\d+", w, re.I)]
    for index, word in enumerate(words):
        if _GOG_VERSION.match(word):
            version = word.lstrip("vV").lower()
            rest = " ".join(words[index + 1 :]).lower()
            if fix := re.search(r"\b(hotfix|fix)\s?(\d*)\b", rest):
                version = f"{version} {fix[1]} {fix[2]}".strip()
            title = words[:index]
            if len(title) > 1 and _DATE.match(title[-1]):
                title.pop()
            return title, version
    title = list(words)
    while title and title[-1].lower() in _GOG_NOISE:
        title.pop()
    if title and (match := _GOG_UPDATE.match(title[-1])):
        return title[:-1], match[1].lower()
    # Some games only count builds. "Some Game 2077" is more likely a title.
    if (len(title) > 1 or certain) and re.fullmatch(r"\d{3,}[a-z]?", title[-1] if title else ""):
        number = int(title[-1].rstrip("abcdefghijklmnopqrstuvwxyz"))
        if certain or not 1400 <= number <= 2200:
            return title[:-1], title[-1]
    return words, None


def _finish_gog(words: list[str], version: str | None) -> ParsedName:
    role = "dlc" if "dlc" in (w.lower() for w in words) else "base"
    title = _capitalize(" ".join(w for w in words if w))
    title = re.sub(r"(?<=\w\w) [Ss](?= |$)", "'s", title)  # duck_s_gate
    title = re.sub(r"(?<=[a-z]{3})tm(?= |$)", "", title)  # the trademark sign
    return ParsedName(title=title, version=version, role=role)


def _capitalize(title: str) -> str:
    """Turn "heroes of might and magic iii" into a title; leave mixed case alone."""
    if title != title.lower():
        return title
    title = re.sub(r"(^|\s)([a-z])", lambda m: m[1] + m[2].upper(), title)
    title = re.sub(r"(?:\b[A-Za-z]\.){3,}", lambda m: m[0].upper(), title)  # m.o.o.n.b.a.s.e.
    title = re.sub(
        r"(?<=[^\s-] )(Of|The|And|A|An|In|On|To|For)(?= )", lambda m: m[1].lower(), title
    )
    return re.sub(r"\b[Ii][IiVvXx]+\b", lambda m: m[0].upper(), title)


def _parse_tagged(name: str) -> ParsedName:
    result = ParsedName(title="")
    compact = " " not in name  # "Some.Game.v1.2-GROUP", "some_game"
    if compact:
        name = _TIMESTAMP.sub("", name)
        if len(re.findall(r"[._]", name)) >= 2:
            name = _DUMP_GROUP.sub("", name)
    for match in _TAG.finditer(name):
        if not DISC.fullmatch(match[0]):
            _read_tag(next(g for g in match.groups() if g is not None).strip(), result)

    rest = _TAG.sub(" ", name).strip()
    if compact:
        rest = _DUMP_LANGUAGES.sub("", rest)
    if match := _VERSION.search(rest):
        before, after = rest[: match.start()].strip(" ._-"), rest[match.end() :]
        if before:  # "v1.2 something" has no title in front of the version
            result.version = result.version or match[1] or match[2]
            rest = before
            if role := _END_ROLE.match(" " + after.strip(" ._-").split(" ")[0]):
                result.role = ROLE_WORDS[role[1].lower()]
    if (match := _END_ROLE.search(rest)) and match.start() > 0:
        result.role = ROLE_WORDS[match[1].lower()]
        result.version = result.version or match[2]
        rest = rest[: match.start()]
    elif (match := _START_ROLE.match(rest)) and result.role == "base":
        result.role = ROLE_WORDS[match[1].lower()]
        rest = rest[match.end() :]
    result.title = _clean_title(rest, compact or " " not in rest)
    return result


def _read_tag(tag: str, result: ParsedName) -> None:
    if not tag:
        return
    lower = tag.lower()
    parts = [p.strip() for p in re.split(r"[,+]", tag)]
    if _SWITCH_ID.match(tag):
        result.external_id = tag.upper()
        # The last three digits tell what it is: 000 the game, 800 its update.
        kind = {"000": "base", "800": "update"}.get(tag[-3:], "dlc")
        result.role = kind
    elif _SERIAL.match(tag):
        result.external_id = re.sub(r"[-_ ]", "", tag)
    elif lower in ROLE_WORDS:
        if result.external_id is None or ROLE_WORDS[lower] != "base":
            result.role = ROLE_WORDS[lower]
    elif match := _TAG_VERSION.match(tag):
        # Switch names carry a running number (v65536) and sometimes the real version too.
        number = match[1]
        internal = number.isdigit() and (number == "0" or int(number) >= 65536)
        if not internal:
            result.version = number
        elif result.version is None and number != "0":
            result.version = f"v{number}"
    elif re.fullmatch(r"\d+(\.\d+)+", tag):
        result.version = tag
    elif match := _REVISION.match(tag):
        result.version = result.version or f"Rev {match[1].upper()}"
    elif match := _YEAR.match(tag):
        result.year = int(match[1])
    elif all(p.lower() in REGIONS for p in parts):
        result.regions += [REGIONS[p.lower()] for p in parts]
    elif tag in REGION_CODES:
        result.regions += REGION_CODES[tag]
    elif all(p[:2].lower() in LANGUAGES and re.fullmatch(r"[A-Za-z]{2}(-\w+)?", p) for p in parts):
        result.languages += [p[:2].lower() + p[2:] for p in parts]
    else:
        result.tags.append(tag)


def _clean_title(text: str, compact: bool) -> str:
    if compact:
        text = re.sub(r"(?:(?<=\s)|^)[\s._+-]+", "", text)  # around removed tags
        if not re.search(r"(?:\b[A-Za-z]\.){2}$", text):  # keep the end of "A.B.C."
            text = text.rstrip(" ._+-")
    if "_" in text and compact:
        text = text.replace("_.", ".").replace("._", ".")
        text = _capitalize(text.replace("_", " "))
    if compact:
        # Dots as spaces, but keep the ones in initials: S.T.A.L.K.E.R
        text = re.sub(r"(?<=[^\W_]{2})\.|\.(?=[^\W_]{2})", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" _-")
    if match := _ARTICLE.match(text):
        space = "" if match[2].endswith("'") else " "
        text = f"{match[2]}{space}{match[1]}{match[3]}"
    return text
