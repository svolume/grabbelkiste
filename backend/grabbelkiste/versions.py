"""Decide which files of a release are superseded, and whether a patch chain has gaps.

Pure logic without a database. When two versions cannot be compared, nothing is marked:
a file wrongly called outdated is worse than one too many.
"""

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

# (scheme, sortable value). Only versions of the same scheme can be compared.
VersionKey = tuple[str, tuple]

_NUMBER = re.compile(r"^v?(\d+(?:\.\d+)*)\s*([a-z]?)(?![a-z])(.*)$", re.I)
# "1.0-t1360-b30", "1.7.1.r70100", "4.02 hotfix 2": what may follow the number.
_SUFFIX = re.compile(r"[a-z]+|\d+", re.I)
_SUFFIX_IGNORED = {"release", "prod", "gog", "build", "r", "t", "b"}
_REVISION = re.compile(r"^rev\s*(?:([a-z])|(\d+(?:\.\d+)*))$", re.I)


def version_key(version: str | None) -> VersionKey | None:
    if version is None:
        return None
    text = version.strip()
    if match := _REVISION.match(text):
        if match[1]:
            return "rev", (ord(match[1].lower()) - 96,)
        return "rev", tuple(int(n) for n in match[2].split("."))
    if match := _NUMBER.match(text):
        numbers = [int(n) for n in match[1].split(".")]
        # Switch counts versions in steps of 65536, which says nothing about "1.2.3".
        if len(numbers) == 1 and numbers[0] >= 65536 and not match[3]:
            return "build", (numbers[0],)
        while len(numbers) > 1 and numbers[-1] == 0:  # 1.0 is 1.0.0
            numbers.pop()
        suffix = []
        for part in _SUFFIX.findall(match[3].lower()):
            if part.isdigit():
                suffix.append(int(part))
            elif part in ("hotfix", "fix"):
                suffix.append(0)  # comes after the plain version
            elif part not in _SUFFIX_IGNORED:
                return None
        return "number", (tuple(numbers), match[2].lower(), tuple(suffix))
    return None


def is_older(version: str | None, than: str | None) -> bool:
    """Whether `version` is certainly older."""
    a, b = version_key(version), version_key(than)
    if version is None:
        # ROMs: the first print has no mark, only later ones are called "Rev 1".
        return b is not None and b[0] == "rev"
    return a is not None and b is not None and a[0] == b[0] and a[1] < b[1]


def _not_newer(version: str | None, than: str | None) -> bool:
    a, b = version_key(version), version_key(than)
    return a is not None and b is not None and a[0] == b[0] and a[1] <= b[1]


@dataclass(frozen=True)
class Item:
    """One unit of a release."""

    id: int
    role: str
    version: str | None = None
    from_version: str | None = None
    # What tells two DLC apart: the ID, or else the name.
    identity: str = ""
    languages: frozenset[str] = frozenset()
    present: bool = True  # still on disk
    keep: bool = False  # the user wants it, whatever its version


@dataclass
class Verdict:
    rule: str  # latest or chain
    outdated: set[int] = field(default_factory=set)
    order: list[int] = field(default_factory=list)  # patches to apply, in this order
    gaps: list[str] = field(default_factory=list)  # versions no patch leads to
    current: str | None = None  # the version you end up with


def default_rule(roles: Iterable[str]) -> str:
    """Patches build on each other; updates usually contain the earlier ones."""
    return "chain" if "patch" in roles else "latest"


def judge(items: Sequence[Item], rule: str | None) -> Verdict:
    """Apply a version rule. Without one, the files decide."""
    if rule is None:
        rule = default_rule(i.role for i in items)
    verdict = Verdict(rule)
    present = [i for i in items if i.present]
    bases = [i for i in present if i.role == "base"]
    fixes = [i for i in present if i.role in ("update", "patch")]

    if rule == "chain":
        base, walk = _best_chain(bases, fixes)
        verdict.order = [i.id for i in walk.steps]
        verdict.gaps = walk.gaps
        verdict.current = walk.version
        needed = {i.id for i in walk.steps}
    else:
        base = _newest(bases)
        fix = _newest([f for f in fixes if not (base and _not_newer(f.version, base.version))])
        verdict.current = (fix and fix.version) or (base and base.version)
        needed = set()

    for item in items:
        if item.keep or item.id in needed:
            continue
        if item.role == "base":
            old = any(is_older(item.version, b.version) and _replaces(b, item) for b in bases) and (
                # In a chain, a newer installer only counts if it leads as far.
                rule == "latest" or (base is not None and is_older(item.version, base.version))
            )
        elif item.role in ("update", "patch"):
            # Already contained in the installer?
            old = base is not None and _not_newer(item.version, base.version)
            if rule == "latest":
                old = old or any(is_older(item.version, f.version) for f in fixes)
            elif verdict.order and not verdict.gaps:
                old = old or _not_newer(item.version, verdict.current)
        elif item.role == "dlc":
            old = any(
                other.role == "dlc"
                and other.identity == item.identity
                and is_older(item.version, other.version)
                and _replaces(other, item)
                for other in present
            )
        else:
            old = False  # extras have no versions that matter
        if old:
            verdict.outdated.add(item.id)
    return verdict


def _replaces(newer: Item, older: Item) -> bool:
    """A newer file that lacks a language is no replacement."""
    return not newer.languages or older.languages <= newer.languages


def _newest(items: Sequence[Item]) -> Item | None:
    best = None
    for item in items:
        if best is None or is_older(best.version, item.version):
            best = item
    return best


@dataclass
class _Walk:
    steps: list[Item]
    gaps: list[str]
    version: str | None


def _best_chain(bases: list[Item], fixes: list[Item]) -> tuple[Item | None, _Walk]:
    """Choose the installer that gets furthest without gaps, the newest one if in doubt."""
    best: tuple[Item, _Walk] | None = None
    for base in sorted(bases, key=lambda b: b.id):
        walk = _walk(base.version, fixes)
        if best is None:
            best = base, walk
            continue
        old_base, old_walk = best
        if len(walk.gaps) != len(old_walk.gaps):
            better = len(walk.gaps) < len(old_walk.gaps)
        elif is_older(old_walk.version, walk.version) or is_older(walk.version, old_walk.version):
            better = is_older(old_walk.version, walk.version)
        else:
            better = is_older(old_base.version, base.version)
        if better:
            best = base, walk
    return best if best else (None, _walk(None, fixes))


def _walk(start: str | None, fixes: list[Item]) -> _Walk:
    """Find the patches that lead from `start` to the newest version, in order."""
    keys = {f.id: version_key(f.version) for f in fixes}
    schemes = Counter(key[0] for key in keys.values() if key)
    start_key = version_key(start)
    if not schemes:
        return _Walk([], [], start)
    scheme = start_key[0] if start_key else schemes.most_common(1)[0][0]
    patches = [f for f in fixes if (k := keys[f.id]) and k[0] == scheme]
    patches.sort(key=lambda f: (keys[f.id][1], f.id))

    def after(current: VersionKey | None) -> list[Item]:
        return [p for p in patches if current is None or keys[p.id][1] > current[1]]

    memo: dict[VersionKey | None, list[Item]] = {}

    def furthest(current: VersionKey | None) -> list[Item]:
        """The steps that get furthest from here; the fewest if there are several ways."""
        if current in memo:
            return memo[current]
        options: list[list[Item]] = [[]]
        later = after(current)
        exact = [p for p in later if p.from_version and version_key(p.from_version) == current]
        # Without a "from", a patch is taken to follow the one before, so none is skipped.
        loose = next((p for p in later if not p.from_version), None)
        for patch in [*exact, *([loose] if loose else [])]:
            options.append([patch, *furthest(keys[patch.id])])
        memo[current] = max(
            options, key=lambda steps: (keys[steps[-1].id][1] if steps else (), -len(steps))
        )
        return memo[current]

    # An unknown start is whatever the first patch needs.
    current = start_key
    if current is None and patches:
        first = version_key(patches[0].from_version)
        current = first if first and first[0] == scheme else None
    steps: list[Item] = []
    gaps: list[str] = []
    version = start
    while True:
        found = furthest(current)
        steps += found
        if found:
            current, version = keys[found[-1].id], found[-1].version
        rest = [p for p in after(current) if p not in steps]
        if not rest:
            return _Walk(steps, gaps, version)
        # Nothing leads on from here. Name what is missing and go on behind it.
        following = rest[0]
        gaps.append(following.from_version or "")
        steps.append(following)
        current, version = keys[following.id], following.version
