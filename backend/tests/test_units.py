import pytest

from grabbelkiste.scanner.platforms import PlatformInfo, PlatformResolver
from grabbelkiste.scanner.units import FileEntry, detect_units
from grabbelkiste.seed import load_builtin_platforms

PLATFORMS = [
    PlatformInfo(
        id=i,
        slug=p["slug"],
        category=p["category"],
        folder_names=frozenset({p["slug"], *p["aliases"]}),
        extensions=frozenset(p["extensions"]),
    )
    for i, p in enumerate(load_builtin_platforms(), 1)
]


def detect(*paths, texts=None, fixed=None, root_name="games"):
    texts = texts or {}
    fixed_id = next((p.id for p in PLATFORMS if p.slug == fixed), None)
    entries = [FileEntry(path, 1, 1) for path in [*paths, *texts]]
    return detect_units(entries, PlatformResolver(PLATFORMS, fixed_id, root_name), texts.get)


def one(*paths, **kwargs):
    units, _ = detect(*paths, **kwargs)
    assert len(units) == 1, [u.path for u in units]
    return units[0]


def slug(unit):
    return unit.platform.slug if unit.platform else None


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("snes/Game.sfc", "snes"),
        ("Super Nintendo/A-D/Game.zip", "snes"),
        ("Nintendo - Game Boy Advance (20240101-000000)/Game.zip", "gba"),
        ("Sega - Mega Drive - Genesis/Game.md", "megadrive"),
        ("playstation/ps2/Game.iso", "ps2"),  # the closest folder wins
        ("Nintendo_Switch/Game.nsp", "switch"),
        ("stuff/Game.nes", "nes"),  # only one platform uses it
        ("stuff/Game [0100ABC000128000][v0].nsp", "switch"),
        ("stuff/Game.nsp", None),  # Switch or Switch 2
        ("stuff/Game.zip", None),
        ("stuff/setup_game_1.0.exe", "windows"),
        ("linux/Game_1.2.tar.gz", "linux"),
    ],
)
def test_platform(path, expected):
    assert slug(one(path)) == expected


def test_platform_set_on_or_named_by_the_root_folder():
    assert slug(one("Game.iso", fixed="ps3")) == "ps3"
    assert slug(one("Game.zip", root_name="snes")) == "snes"


def test_other_files_are_ignored():
    units, ignored = detect(
        "snes/cover.jpg", "snes/readme.txt", "windows/Game/README.md", "README.md", "notes.pdf"
    )
    assert (units, ignored) == ([], 5)


def test_cue_with_tracks():
    unit = one(
        "ps1/Game (Track 1).bin",
        "ps1/Game (Track 2).bin",
        texts={"ps1/Game.cue": 'FILE "game (track 1).bin" BINARY\nFILE "Game (Track 2).bin" X'},
    )
    assert (unit.kind, unit.path, len(unit.files), unit.issues) == (
        "disc_image", "ps1/Game.cue", 3, [],
    )  # fmt: skip


def test_cue_with_missing_or_renamed_tracks():
    missing = one(texts={"ps1/Game.cue": 'FILE "Game.bin" BINARY'})
    assert missing.issues == ["missing_files"]
    renamed = one("ps1/New.bin", texts={"ps1/New.cue": 'FILE "Old.bin" BINARY'})
    assert (len(renamed.files), renamed.issues) == (2, [])


def test_cue_cannot_reach_outside_the_root_folder():
    unit = one(texts={"ps1/Game.cue": 'FILE "../../../etc/passwd" BINARY'})
    assert [f.path for f in unit.files] == ["ps1/Game.cue"]


def test_gdi_and_ccd():
    gdi = one(
        "dreamcast/Crazy Tram/track01.bin",
        "dreamcast/Crazy Tram/track02.raw",
        texts={
            "dreamcast/Crazy Tram/disc.gdi": "2\n1 0 4 2352 track01.bin 0\n"
            "2 756 0 2352 track02.raw 0"
        },
    )
    assert (len(gdi.files), gdi.name.title) == (3, "Crazy Tram")
    assert len(one("ps1/G.ccd", "ps1/G.img", "ps1/G.sub").files) == 3


def test_discs_are_grouped_by_name():
    unit = one(
        "ps1/FF7 (Europe) (Disc 1).chd", "ps1/FF7 (Europe) (Disc 2).chd",
        "ps1/FF7 (Europe) (Disc 3).chd",
    )  # fmt: skip
    assert (unit.kind, unit.name.title, unit.name.regions) == ("multi_disc", "FF7", ["Europe"])
    assert (len(unit.files), unit.issues) == (3, [])


def test_discs_in_their_own_folders():
    unit = one(
        "ps1/G (Disc 1)/G (Disc 1).bin",
        "ps1/G (Disc 2)/G (Disc 2).bin",
        texts={
            "ps1/G (Disc 1)/G (Disc 1).cue": 'FILE "G (Disc 1).bin" BINARY',
            "ps1/G (Disc 2)/G (Disc 2).cue": 'FILE "G (Disc 2).bin" BINARY',
        },
    )
    assert (unit.kind, len(unit.files)) == ("multi_disc", 4)


@pytest.mark.parametrize(
    "paths",
    [
        ["ps1/G (Disc 1).chd", "ps1/G (Disc 3).chd"],
        ["ps1/G (Disc 2).chd"],
        ["amiga/G (Disk 1 of 2).adf"],
    ],
)
def test_missing_discs(paths):
    assert one(*paths).issues == ["missing_discs"]


def test_different_games_stay_apart():
    units, _ = detect("ps1/A (Disc 1).chd", "ps1/B (Disc 1).chd", "ps1/A (USA) (Disc 2).chd")
    assert len(units) == 3


def test_playlist():
    unit = one(
        "ps1/.discs/G (Disc 1).chd",
        "ps1/.discs/G (Disc 2).chd",
        texts={"ps1/G.m3u": "# comment\n.discs/G (Disc 1).chd\n.discs\\G (Disc 2).chd\n"},
    )
    assert (unit.kind, unit.path, len(unit.files), unit.issues) == (
        "multi_disc",
        "ps1/G.m3u",
        3,
        [],
    )
    incomplete = one("ps1/a.chd", texts={"ps1/G.m3u": "a.chd\nb.chd"})
    assert incomplete.issues == ["missing_discs"]


def test_music_playlist_is_ignored():
    assert detect("ps1/a.mp3", texts={"ps1/list.m3u": "a.mp3"}) == ([], 2)


def test_split_archives():
    assert len(one("snes/G.7z.001", "snes/G.7z.002").files) == 2
    assert len(one("pc/G.part1.rar", "pc/G.part2.rar").files) == 2
    rar = one("pc/G.rar", "pc/G.r00", "pc/G.r01")
    assert (rar.path, rar.kind, len(rar.files)) == ("pc/G.rar", "archive_parts", 3)
    assert one("pc/G.part1.rar", "pc/G.part3.rar").issues == ["missing_parts"]
    assert one("snes/G.7z.002").issues == ["missing_parts"]


def test_installer_with_parts():
    unit = one(
        "pc/setup_game_1.0_(123).exe", "pc/setup_game_1.0_(123)-1.bin",
        "pc/setup_game_1.0_(123)-2.bin",
    )  # fmt: skip
    assert (unit.kind, len(unit.files), unit.name.title) == ("installer", 3, "Game")


def test_gog_folder_keeps_patches_and_dlc_apart():
    units, _ = detect(
        "pc/Game/setup_game_1.0.exe",
        "pc/Game/patch_game_1.0_(1)_to_1.1_(2).exe",
        "pc/Game/setup_game_dlc_more_1.0.exe",
    )
    assert sorted(u.name.role for u in units) == ["base", "dlc", "patch"]


def test_folder_with_plain_setup_is_one_unit():
    units, _ = detect(
        "pc/My Game v1.2/setup.exe",
        "pc/My Game v1.2/data/a.cab",
        "pc/My Game v1.2/redist/vcredist.exe",
        "pc/My Game v1.2/Patches/Patch 1.3.exe",
        "pc/Other/CD1/setup.exe",
        "pc/Other/CD2/data.cab",
    )
    found = {u.path: (u.kind, u.name.title, u.name.role, len(u.files)) for u in units}
    assert found == {
        "pc/My Game v1.2": ("folder", "My Game", "base", 3),
        "pc/My Game v1.2/Patches/Patch 1.3.exe": ("single", "My Game", "patch", 1),
        "pc/Other": ("folder", "Other", "base", 2),
    }


def test_stray_setup_does_not_swallow_the_platform_folder():
    units, _ = detect("pc/setup.exe", "pc/Cogworks v1.1.exe", "setup.exe")
    assert {u.kind for u in units} == {"single"} and len(units) == 3


def test_unpacked_console_game():
    unit = one("stuff/Game/PS3_GAME/USRDIR/EBOOT.BIN", "stuff/Game/PS3_DISC.SFB")
    assert (unit.kind, slug(unit), unit.path) == ("folder", "ps3", "stuff/Game")


def test_role_from_folder():
    assert one("switch/Game/Updates/Game.nsp").name.role == "update"
    assert one("switch/Game/DLC/Pack.nsp").name.role == "dlc"


def test_every_file_is_in_at_most_one_unit():
    units, ignored = detect(
        "ps1/a.bin",
        texts={
            "ps1/1.cue": 'FILE "a.bin" BINARY',
            "ps1/2.cue": 'FILE "a.bin" BINARY',
            "ps1/1.m3u": "1.cue",
            "ps1/2.m3u": "1.cue\n2.cue",
        },
    )
    paths = [f.path for u in units for f in u.files]
    assert len(paths) == len(set(paths))
    assert len(paths) + ignored == 5


# --- collections as people really keep them (all names invented) ---


def found(*paths, **kwargs):
    units, _ = detect(*paths, **kwargs)
    return {u.path: (u.name.title, u.name.role) for u in units}


@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        ("NES 500 ROMS", "nes"),
        ("PS2 - Games", "ps2"),
        ("Some Games", None),
        ("500 ROMs", None),
    ],
)
def test_platform_folder_with_extra_words(folder, expected):
    assert slug(one(f"{folder}/Game.zip")) == expected


def test_iso_is_identified_by_its_content_only_without_a_platform_folder():
    asked = []

    def identify(path):
        asked.append(path)
        return "psp"

    entries = [FileEntry(p, 1, 1) for p in ("stuff/Game.iso", "ps2/Other Game.iso")]
    units, _ = detect_units(entries, PlatformResolver(PLATFORMS, None, "games"), {}.get, identify)
    assert {u.path: slug(u) for u in units} == {
        "stuff/Game.iso": "psp",
        "ps2/Other Game.iso": "ps2",
    }
    assert asked == ["stuff/Game.iso"]


def test_unpacked_game_is_one_unit():
    unit = one(
        "stuff/Night Walk/NightWalk-Launcher.exe",
        "stuff/Night Walk/Binaries/Win32/NW.exe",
        "stuff/Night Walk/Binaries/Win32/engine.dll",
        "stuff/Night Walk/Binaries/Win64/NW.exe",
        "stuff/Night Walk/Binaries/Win64/engine.dll",
        "stuff/Night Walk/Engine/Shaders/Common.bin",
    )
    assert (unit.kind, unit.path, unit.name.title) == ("folder", "stuff/Night Walk", "Night Walk")
    assert slug(unit) == "windows"


def test_folder_of_downloads_is_not_an_unpacked_game():
    units, _ = detect("pc/a.dll", "pc/Tool.exe", "pc/setup_moon_base_1.0.exe", "pc/Star Farm.zip")
    assert len(units) == 3


def test_short_disc_names_take_the_title_of_their_folder():
    paths = (
        "Images/Moon Base 2/MB2_D1.iso",
        "Images/Moon Base 2/MB2_D2.iso",
        "Images/Moon Base 2/MB2_Eclipse.iso",
        "Images/Star Farm - Harvest/SFH.iso",
        "Images/Iron Duck/Deluxe Edition/ID.iso",
        "Images/Iron Duck/ID.iso",
    )
    assert found(*paths, fixed="windows") == {
        "Images/Moon Base 2/MB2_D1.iso": ("Moon Base 2", "base"),
        "Images/Moon Base 2/MB2_Eclipse.iso": ("Moon Base 2 - Eclipse", "base"),
        "Images/Star Farm - Harvest/SFH.iso": ("Star Farm - Harvest", "base"),
        "Images/Iron Duck/ID.iso": ("Iron Duck", "base"),
        "Images/Iron Duck/Deluxe Edition/ID.iso": ("Iron Duck - Deluxe Edition", "base"),
    }


def test_disc_number_glued_to_the_name():
    unit = one("Moon Base/MoonBaseGED1.iso", "Moon Base/MoonBaseGED2.iso", fixed="windows")
    assert (unit.kind, len(unit.files)) == ("multi_disc", 2)
    unit = one("Call of Ducks 2/COD2.iso", fixed="windows")
    assert (unit.name.title, unit.issues) == ("Call of Ducks 2", [])


def test_another_part_of_a_series_keeps_its_own_name():
    assert found("pc/Moon Base/MoonBase3.iso", "pc/Moon Base/MoonBase1.iso") == {
        "pc/Moon Base/MoonBase3.iso": ("MoonBase3", "base"),
        "pc/Moon Base/MoonBase1.iso": ("MoonBase1", "base"),
    }


def test_extras_and_addons_next_to_an_installer():
    folder = "gog/Moon Base"
    result = found(
        f"{folder}/setup_moon_base_1.5_(64bit)_(100).exe",
        f"{folder}/setup_moon_base_-_more_craters_1.5_(64bit)_(100).exe",
        f"{folder}/moon_base_soundtrack_mp3.zip",
        f"{folder}/mb_manual.zip",
        "gog/The Book/setup_the_book_1.0_(1).exe",
    )
    assert result == {
        f"{folder}/setup_moon_base_1.5_(64bit)_(100).exe": ("Moon Base", "base"),
        f"{folder}/setup_moon_base_-_more_craters_1.5_(64bit)_(100).exe": (
            "Moon Base - More Craters",
            "dlc",
        ),
        f"{folder}/moon_base_soundtrack_mp3.zip": ("Moon Base", "extra"),
        f"{folder}/mb_manual.zip": ("Moon Base", "extra"),
        "gog/The Book/setup_the_book_1.0_(1).exe": ("The Book", "base"),
    }


def test_extra_words_alone_do_not_make_an_extra():
    assert found("pc/Comic Book.zip") == {"pc/Comic Book.zip": ("Comic Book", "base")}


def test_self_extracting_archive():
    unit = one("pc/Moon_Base.part1.exe", "pc/Moon_Base.part2.rar", "pc/Moon_Base.part3.rar")
    assert (unit.name.title, len(unit.files), unit.issues) == ("Moon Base", 3, [])


@pytest.mark.parametrize(
    ("path", "title"),
    [
        ("nds/0168 - Moon Kart (USA).nds", "Moon Kart"),
        ("nes/1943 - Sky Battle (USA).zip", "1943 - Sky Battle"),
        ("gamecube/Moon Kart (USA).nkit.iso", "Moon Kart"),
        ("nes/Moon.Kart (U) [!].zip", "Moon Kart"),
    ],
)
def test_title_without_collection_leftovers(path, title):
    assert one(path).name.title == title


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("pc/Iron Harbor/iron_harbor_1_0_2_48364.sh", "linux"),
        ("GOG/Iron Harbor/patch_iron_harbor_1.2.sh", "linux"),
        ("pc/Iron Harbor/Iron Harbor.dmg", "macos"),
    ],
)
def test_other_systems_in_a_pc_folder(path, expected):
    assert slug(one(path)) == expected


def test_not_every_script_is_an_installer():
    assert detect("pc/Iron Harbor/start.sh", "snes/iron_harbor_1_0_2_48364.sh")[0] == []
    assert detect("iron_harbor_1_0_2_48364.sh", fixed="windows")[0] == []


def test_linux_addons_with_build_numbers():
    unit = one("pc/Iron Harbor/iron_harbor_more_songs_249143_32867.sh")
    assert (unit.name.title, unit.name.version) == ("Iron Harbor More Songs", None)


@pytest.mark.parametrize(
    "folder",
    ["Crack", "NoCD", "Crack-GROUP", "Iron.Harbor.Crack.Only-GROUP", "Iron.Harbor.Crackfix-GROUP"],
)
def test_crack_is_no_game(folder):
    found = one(
        "new/Iron.Harbor-GROUP/Iron Harbor.iso",
        f"new/Iron.Harbor-GROUP/{folder}/GROUP/game.exe",
        f"new/Iron.Harbor-GROUP/{folder}/GROUP/engine.dll",
        f"new/Iron.Harbor-GROUP/{folder}/setup.exe",
    )
    assert found.path == "new/Iron.Harbor-GROUP/Iron Harbor.iso"


@pytest.mark.parametrize(
    "folder", ["Iron.Harbor.Incl.Crack-GROUP", "Crackling Harbor", "Crack the Safe"]
)
def test_game_with_crack_in_its_name_stays_one(folder):
    units, _ = detect(f"new/{folder}/setup.exe", "new/Moss Runner.iso")
    assert f"new/{folder}" in [u.path for u in units]


def test_crack_inside_an_unpacked_game_belongs_to_it():
    unit = one("pc/Iron Harbor/setup.exe", "pc/Iron Harbor/Crack/game.exe")
    assert (unit.path, len(unit.files)) == ("pc/Iron Harbor", 2)


def test_crack_is_no_game_without_its_game_either():
    """Or moving the game would turn what is left into one."""
    assert detect("new/Iron.Harbor.Crack.Only-GROUP/setup.exe")[0] == []


# --- extras by file type and folder ---


def extras_of(*paths):
    units, unused = detect(*paths)
    return {
        u.path: (u.name.title, u.extra, slug(u), len(u.files))
        for u in units
        if u.name.role == "extra"
    }, unused


def test_kinds_of_gog_extras():
    folder = "gog/Moon Base"
    found, _ = extras_of(
        f"{folder}/setup_moon_base_1.5_(64bit)_(100).exe",
        f"{folder}/moon_base_soundtrack_mp3.zip",
        f"{folder}/mb_manual.zip",
        f"{folder}/moon_base_wallpapers.zip",
        f"{folder}/moon_base_making_of.zip",
        f"{folder}/moon_base_avatars.zip",
    )
    assert {path.rsplit("/", 1)[1]: kind for path, (_, kind, _, _) in found.items()} == {
        "moon_base_soundtrack_mp3.zip": "soundtrack",
        "mb_manual.zip": "manual",
        "moon_base_wallpapers.zip": "wallpaper",
        "moon_base_making_of.zip": "video",
        "moon_base_avatars.zip": "wallpaper",
    }


def test_loose_files_next_to_a_game():
    found, unused = extras_of(
        "pc/Moon Base/setup_moon_base_1.5.exe",
        "pc/Moon Base Manual.pdf",
        "snes/Comet Kart (Europe).sfc",
        "snes/Comet Kart (Europe).pdf",  # a manual, named like the game
        "snes/Comet Kart (Europe).png",  # box art: left alone
        "snes/Comet Kart (Europe).mp4",  # a preview: left alone
    )
    assert found == {
        "pc/Moon Base Manual.pdf": ("Moon Base", "manual", "windows", 1),
        "snes/Comet Kart (Europe).pdf": ("Comet Kart", "manual", "snes", 1),
    }
    assert unused == 2


def test_folder_of_extras_below_a_game():
    found, unused = extras_of(
        "pc/Iron Harbor/setup.exe",
        "pc/Iron Harbor/data1.cab",
        "pc/Iron Harbor/Soundtrack/01 Harbour Theme.flac",
        "pc/Iron Harbor/Soundtrack/02 Winter.flac",
        "pc/Iron Harbor/Soundtrack/cover.jpg",
        "pc/Glacier Peak/Glacier Peak.iso",
        "pc/Glacier Peak/Extras/Glacier Peak Artbook.pdf",
        "pc/Glacier Peak/Extras/Map.png",
    )
    assert found == {
        "pc/Iron Harbor/Soundtrack": ("Iron Harbor", "soundtrack", "windows", 3),
        "pc/Glacier Peak/Extras": ("Glacier Peak", "manual", "windows", 2),
    }
    assert unused == 0


def test_folder_of_extras_below_the_platform_of_a_game():
    found, _ = extras_of(
        "Glacier Peak/PC (Windows)/setup_glacier_peak_1.0.exe",
        "Glacier Peak/PC (Windows)/Soundtrack/01 Track01.wav",
        "Glacier Peak/PC (Windows)/Soundtrack/02 Track02.wav",
    )
    assert found == {
        "Glacier Peak/PC (Windows)/Soundtrack": ("Glacier Peak", "soundtrack", "windows", 2),
    }


def test_folder_of_manuals_for_many_games():
    found, _ = extras_of(
        "snes/Comet Kart (Europe).sfc",
        "snes/Manuals/Comet Kart (Europe).pdf",
        "snes/Manuals/Moss Runner (USA).pdf",
        "snes/Manuals/index.txt",
    )
    assert found == {
        "snes/Manuals/Comet Kart (Europe).pdf": ("Comet Kart", "manual", "snes", 1),
        "snes/Manuals/Moss Runner (USA).pdf": ("Moss Runner", "manual", "snes", 1),
    }


def test_no_extras_without_a_game():
    found, unused = extras_of("stuff/notes.pdf", "stuff/holiday.jpg", "pc/Moon Base/readme.pdf")
    assert found == {} and unused == 3


def test_files_inside_an_unpacked_game_stay_with_it():
    found, _ = extras_of(
        "pc/Moon Base/MoonBase.exe",
        "pc/Moon Base/engine.dll",
        "pc/Moon Base/Manual.pdf",
        "pc/Moon Base/music/theme.ogg",
    )
    assert found == {}
