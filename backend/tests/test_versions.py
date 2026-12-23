import itertools
import random

import pytest

from grabbelkiste.versions import Item, is_older, judge


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("1.9", "1.10"), ("1.2", "1.2b"), ("1.2b", "1.2.1"), ("1", "2"), ("Rev 1", "Rev 2"),
        ("Rev A", "Rev B"), (None, "Rev 1"), ("v65536", "v131072"), ("1.5.78", "1.5.78.11833"),
        ("4.02", "4.02 hotfix"), ("4.02 hotfix", "4.03"), ("1.0-t10-b3", "1.0-t12-b4"),
        ("2.07-20170101", "2.07-20171123"), ("833", "833a"), ("1.7.1.r70100", "1.7.2.r1"),
    ],
)  # fmt: skip
def test_older(old, new):
    assert is_older(old, new) and not is_older(new, old)


@pytest.mark.parametrize(
    ("a", "b"),
    [("1.0", "1.0.0"), (None, None), (None, "1.2"), ("v65536", "1.2"), ("Rev 1", "1.2"),
     ("final", "1.2"), ("2.00", "2.0")],
)  # fmt: skip
def test_equal_or_not_comparable(a, b):
    assert not is_older(a, b) and not is_older(b, a)


def release(*specs, **options):
    """Build items from short texts: "base 1.0", "patch 1.0>1.1", "update 2 gone"."""
    items = []
    for number, spec in enumerate(specs):
        role, *rest = spec.split()
        version = rest[0] if rest and rest[0] not in ("gone", "keep") else None
        start, _, end = (version or "").rpartition(">")
        items.append(
            Item(number, role, end or None, start or None, present="gone" not in rest,
                 keep="keep" in rest, identity=options.get("identity", ""))
        )  # fmt: skip
    return items


def check(rule, *specs):
    items = release(*specs)
    verdict = judge(items, rule)
    return (
        [specs[i] for i in sorted(verdict.outdated)],
        [specs[i] for i in verdict.order],
        verdict.gaps,
        verdict.current,
    )


def outdated(rule, *specs):
    return check(rule, *specs)[0]


def test_latest_keeps_the_newest_game_and_update():
    assert check("latest", "base 1.0", "base 1.2", "update 1.1", "update 1.3", "update 1.4") == (
        ["base 1.0", "update 1.1", "update 1.3"], [], [], "1.4",
    )  # fmt: skip


def test_latest_without_anything_to_compare():
    assert outdated("latest", "base", "base 1.0", "update", "update 1.1") == []
    assert outdated("latest", "base 1.0", "base 1.0") == []


def test_extras_and_kept_files_are_never_outdated():
    assert outdated("latest", "base 2", "base 1 keep", "extra 1", "extra 2") == []


def test_dlc_only_compete_with_themselves():
    a1, a2 = Item(1, "dlc", "1.0", identity="a"), Item(2, "dlc", "1.1", identity="a")
    b = Item(3, "dlc", "1.0", identity="b")
    assert judge([a1, a2, b], None).outdated == {1}


def test_a_newer_file_without_the_language_is_no_replacement():
    old = Item(1, "base", None, languages=frozenset({"de", "en"}))
    english = Item(2, "base", "Rev 1", languages=frozenset({"en"}))
    both = Item(3, "base", "Rev 2", languages=frozenset({"de", "en", "fr"}))
    assert judge([old, english], None).outdated == set()
    assert judge([old, english, both], None).outdated == {1, 2}


def test_automatic_rule():
    assert judge(release("base 1", "update 2"), None).rule == "latest"
    assert judge(release("base 1", "patch 2"), None).rule == "chain"


def test_chain_in_order():
    assert check(None, "base 1.0", "patch 1.1>1.2", "patch 1.0>1.1") == (
        [], ["patch 1.0>1.1", "patch 1.1>1.2"], [], "1.2",
    )  # fmt: skip


def test_chain_gap():
    assert check(None, "base 1.0", "patch 1.0>1.1", "patch 1.2>1.3", "patch 1.3>1.4") == (
        [], ["patch 1.0>1.1", "patch 1.2>1.3", "patch 1.3>1.4"], ["1.2"], "1.4",
    )  # fmt: skip


def test_patches_without_start_version_all_count():
    assert check(None, "base 1.0", "patch 1.3", "patch 1.1", "patch 1.2") == (
        [], ["patch 1.1", "patch 1.2", "patch 1.3"], [], "1.3",
    )  # fmt: skip


def test_newer_installer_replaces_base_and_contained_patches():
    specs = ("base 1.0", "base 1.2", "patch 1.0>1.1", "patch 1.1>1.2", "patch 1.2>1.3")
    assert check(None, *specs) == (
        ["base 1.0", "patch 1.0>1.1", "patch 1.1>1.2"], ["patch 1.2>1.3"], [], "1.3",
    )  # fmt: skip


def test_old_installer_stays_if_only_it_leads_to_the_newest_version():
    specs = ("base 1.0", "base 1.2", "patch 1.0>1.3")
    assert check(None, *specs) == ([], ["patch 1.0>1.3"], [], "1.3")


def test_shortcut_makes_the_detour_superfluous():
    specs = ("base 1.0", "patch 1.0>1.1", "patch 1.1>1.2", "patch 1.0>1.2")
    assert check(None, *specs) == (
        ["patch 1.0>1.1", "patch 1.1>1.2"], ["patch 1.0>1.2"], [], "1.2",
    )  # fmt: skip
    # The biggest jump first would end in a dead end here.
    specs = ("base 1.0", "patch 1.0>1.3", "patch 1.0>1.1", "patch 1.1>1.4")
    assert check(None, *specs)[1:] == (["patch 1.0>1.1", "patch 1.1>1.4"], [], "1.4")


def test_nothing_is_superfluous_in_a_broken_chain():
    specs = ("base 1.0", "patch 1.0>1.1", "patch 1.1>1.2", "patch 1.0>1.2", "patch 1.3>1.4")
    assert outdated(None, *specs) == []


def test_chain_with_unknown_installer_version():
    assert check(None, "base", "patch 1.1>1.2", "patch 1.2>1.3")[1:] == (
        ["patch 1.1>1.2", "patch 1.2>1.3"], [], "1.3",
    )  # fmt: skip


def test_chain_without_installer():
    assert check(None, "patch 1.0>1.1", "patch 1.1>1.2")[2:] == ([], "1.2")


def test_missing_files_do_not_replace_others_but_can_be_replaced():
    assert outdated("latest", "base 1.0", "base 1.1 gone") == []
    assert outdated("latest", "base 1.0 gone", "base 1.1") == ["base 1.0 gone"]


def test_invariants_on_random_releases():
    """Whatever the files: never discard everything, and never what the chain needs."""
    rng = random.Random(1)
    versions = [None, "1.0", "1.1", "1.2", "1.3", "2.0", "Rev 1", "v65536", "odd"]
    roles = ["base", "base", "update", "patch", "patch", "dlc", "extra"]
    for _ in range(5000):
        items = [
            Item(i, rng.choice(roles), rng.choice(versions), rng.choice(versions),
                 present=rng.random() > 0.2)
            for i in range(rng.randint(0, 7))
        ]  # fmt: skip
        for rule in (None, "latest", "chain"):
            verdict = judge(items, rule)
            assert not verdict.outdated & set(verdict.order)
            for role in ("base", "dlc"):
                present = {i.id for i in items if i.role == role and i.present}
                assert not present or present - verdict.outdated
            assert len(verdict.order) == len(set(verdict.order))


def test_order_of_files_does_not_matter():
    specs = ["base 1.0", "base 1.1", "patch 1.0>1.1", "patch 1.1>1.2", "patch 1.3>1.4"]
    results = set()
    for order in itertools.permutations(specs):
        old, steps, gaps, current = check(None, *order)
        results.add((tuple(sorted(old)), tuple(steps), tuple(gaps), current))
    assert len(results) == 1
