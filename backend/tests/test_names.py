import pytest

from grabbelkiste.scanner.names import parse_name

CASES = [
    # No-Intro
    ("Super Moss World (Europe) (Rev 1)",
     dict(title="Super Moss World", regions=["Europe"], version="Rev 1")),
    ("Legend of Moss, The - A Lamp to the Past (USA)",
     dict(title="The Legend of Moss - A Lamp to the Past", regions=["USA"])),
    ("Pebble - Kristall-Edition (Germany) (SGB Enhanced)",
     dict(title="Pebble - Kristall-Edition", regions=["Germany"], tags=["SGB Enhanced"])),
    ("Advance Ducks (Europe) (En,Fr,De,Es)",
     dict(title="Advance Ducks", languages=["en", "fr", "de", "es"])),
    ("K-Zero (USA, Europe)", dict(title="K-Zero", regions=["USA", "Europe"])),
    ("Blocks (World) (Rev A) (Beta)", dict(title="Blocks", version="Rev A", tags=["Beta"])),
    ("Dr. Moss (Japan, USA) (En)", dict(title="Dr. Moss", languages=["en"])),
    ("Speedy (USA) (Pt-BR)", dict(title="Speedy", languages=["pt-BR"])),
    ("1953 (Japan)", dict(title="1953", version=None)),
    # Redump
    ("Final Harbor VII (Europe) (Disc 2)",
     dict(title="Final Harbor VII", regions=["Europe"], tags=[])),
    ("Grand Tourer 4 (Europe, Australia) (En,Fr,De,Es,It) (v2.00)",
     dict(title="Grand Tourer 4", version="2.00")),
    # GoodTools and TOSEC
    ("Clock Trigger (U) [!]", dict(title="Clock Trigger", regions=["USA"], tags=["!"])),
    ("Torrent II (1991)(Rainbow Ducks)(DE)(Disk 1 of 2)",
     dict(title="Torrent II", year=1991, regions=["Germany"], tags=["Rainbow Ducks"])),
    # Switch
    ("Hollow Duck [0100ABC000128000][v0]",
     dict(title="Hollow Duck", role="base", external_id="0100ABC000128000", version=None)),
    ("Hollow Duck [0100ABC000128800][v327680]",
     dict(title="Hollow Duck", role="update", version="v327680")),
    ("Hollow Duck [1.4.3.2][0100ABC000128800][v327680][UPD]",
     dict(title="Hollow Duck", role="update", version="1.4.3.2")),
    ("Some Game - Extra Pack [0100ABC00034F001][v0][DLC]",
     dict(title="Some Game - Extra Pack", role="dlc")),
    ("Some Game [0100ABC00034E000][v0][Base]", dict(title="Some Game", role="base")),
    # PlayStation
    ("Moonborne [CUSA99999] [v1.09] [Update]",
     dict(title="Moonborne", external_id="CUSA99999", version="1.09", role="update")),
    # GOG
    ("setup_hollow_duck_1.5.78.11833_(51242)",
     dict(title="Hollow Duck", version="1.5.78.11833", role="base")),
    ("setup_the_tinker_3_wild_goose_goty_1.32_(a)_(64bit)_(12345)",
     dict(title="The Tinker 3 Wild Goose Goty", version="1.32")),
    ("setup_knights_of_moss_and_amber_iii_2.1.0.31",
     dict(title="Knights of Moss and Amber III", version="2.1.0.31")),
    ("patch_stardust_meadow_1.5.4_(44377)_to_1.5.6_(53040)",
     dict(title="Stardust Meadow", role="patch", from_version="1.5.4", version="1.5.6")),
    ("stardust_meadow_1_5_6_1988831614_53040", dict(title="Stardust Meadow", version="1.5.6")),
    ("gog_mossaria_2.8.0.10", dict(title="Mossaria", version="2.8.0.10")),
    ("setup_moon_dlc_craters_children_1.0", dict(role="dlc", version="1.0")),
    # Everything else
    ("Cogworks v1.1.107", dict(title="Cogworks", version="1.1.107")),
    ("Disco.Walrus.v1.2b-GROUP", dict(title="Disco Walrus", version="1.2b")),
    ("D.U.C.K.L.I.N.G.Shadow.of.Harbor",
     dict(title="D.U.C.K.L.I.N.G Shadow of Harbor", version=None)),
    ("Baroque II Patch 2.6", dict(title="Baroque II", role="patch", version="2.6")),
    ("Town 1800 Update v18.2", dict(title="Town 1800", role="update", version="18.2")),
    ("Town 1800 v18.2 Update", dict(title="Town 1800", role="update", version="18.2")),
    ("Patch Harborwind 1.6.1820", dict(title="Harborwind", role="patch", version="1.6.1820")),
    ("Duck Man 2.5", dict(title="Duck Man 2.5", version=None)),
    ("Duck's Gate 3", dict(title="Duck's Gate 3", version=None)),
    ("half_moon_2", dict(title="Half Moon 2")),
    ("(Europe)", dict(title="(Europe)")),
]  # fmt: skip


@pytest.mark.parametrize(("name", "expected"), CASES, ids=[c[0] for c in CASES])
def test_parse_name(name, expected):
    parsed = parse_name(name)
    assert {key: getattr(parsed, key) for key in expected} == expected


@pytest.mark.parametrize(
    ("name", "title", "from_version", "version"),
    [
        ("setup_moon_base_4711_(64bit)_(41504)", "Moon Base", None, "4711"),
        ("setup_moon_base_2077_(123)", "Moon Base 2077", None, None),
        ("patch_moon_base_833_(28317)_to_833(a)_(62775)", "Moon Base", "833", "833a"),
        ("setup_moon_base_2879_-_prod_(76106)", "Moon Base", None, "2879"),
        ("patch_moon_1.0-T10-B3_(1)_to_1.0-T12-B4_(2)", "Moon", "1.0-t10-b3", "1.0-t12-b4"),
        ("patch_moo_2.0(20170101)_(1)_to_2.0(20171123)_(2)", "Moo", "2.0-20170101", "2.0-20171123"),
        ("patch_moon_base_4.02_(1)_to_4.02_Hotfix_(2)", "Moon Base", "4.02", "4.02 hotfix"),
        ("patch_moon_base_update5_(1)_to_update5A_(2)", "Moon Base", "5", "5a"),
        ("moon_s_base__big_edition_enUS_2_6_6_0_46870", "Moon's Base Big Edition", None, "2.6.6.0"),
        ("moon_base_2_1_5_gog_40905", "Moon Base", None, "2.1.5"),
        ("Moon_Base_1366581313", "Moon Base", None, None),
        ("Moon.Base.Complete.MULTi2-ABC", "Moon Base Complete", None, None),
        ("M.O.O.N.", "M.O.O.N.", None, None),
        ("The.Moon-Man", "The Moon-Man", None, None),
    ],
)  # fmt: skip
def test_names_seen_in_the_wild(name, title, from_version, version):
    parsed = parse_name(name)
    assert (parsed.title, parsed.from_version, parsed.version) == (title, from_version, version)
