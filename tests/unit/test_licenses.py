"""The add-on's license notices keep code, the icons and place data apart.

The code is GPL-2.0-or-later and the place data is CC BY 4.0 (GeoNames), each with its own notice
(user decision 2026-11-16). The album icons ``album_dark.png`` (black) and ``album_white.png`` (the
same drawing in white, which the album list shows) are the Ionicons icon "images-outline" by Ionic
under the MIT License, whose copyright and permission notice must travel with them (user decisions
2026-11-17). The standard album manager's add arrow ``arrow_add.png`` ("arrow-forward") and its
automatic poster ``poster_auto.png`` ("color-wand-outline") are Ionicons icons in white too
(2026-11-19), and so are the lightbulb ``bulb.png`` ("bulb-outline") before the album list's hint
(2026-11-21, T177) and the album list headings' chevrons ``chevron_down.png`` ("chevron-down") and
``chevron_forward.png`` ("chevron-forward", 2026-11-21, T178). The credits for the icons and the
place data live in ``LICENSE.txt`` and ``README.md``; the ``<license>`` line of ``addon.xml`` names
each part, and the add-on description no longer carries them (user decision 2026-12-20, research
R10 addendum). ``LICENSE.txt`` holds the GPL text and
``LICENSE.txt`` also opens with an overview (items 1-3) that says which files each part covers,
before the GPL text (item 4); the separate ``NOTICE.txt`` was merged into it on 2026-11-19 (research
R14 addendum). Two earlier icon credits
are obsolete and must not come back: CC BY-NC-SA 4.0 for icons derived from Arctic Fuse 3 (those
files are gone), and the freeiconspng.com "personal use only" icon (replaced on 2026-11-17).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ICON_DIR = REPO_ROOT / "resources" / "skins" / "Default" / "media"
SKIN_1080I = REPO_ROOT / "resources" / "skins" / "Default" / "1080i"
# A LICENSE.txt heading: "2. Icons: album_dark.png, ..." on one line, dashes under it.
_HEADING = re.compile(r"^(\d)\. .+\n-+$", flags=re.MULTILINE)
# Item 4 of LICENSE.txt: the heading, then the GPL text as published by the FSF.
_GPL_HEADING = "4. GNU General Public License, version 2 (full text)"
_MEDIA_PATH = "resources/skins/Default/media/"
_ICONS = [
    "album_dark.png",
    "album_white.png",
    "arrow_add.png",
    "bulb.png",
    "chevron_down.png",
    "chevron_forward.png",
    "poster_auto.png",
]
_ICON_PATHS = [_MEDIA_PATH + name for name in _ICONS]
# The icons whose colour was changed from black to white, and the Ionicons file of each drawn icon.
_WHITE_ICONS = [
    "album_white.png",
    "arrow_add.png",
    "bulb.png",
    "chevron_down.png",
    "chevron_forward.png",
    "poster_auto.png",
]
_SOURCES = {
    "album_dark.png": "src/svg/images-outline.svg",
    "arrow_add.png": "src/svg/arrow-forward.svg",
    "bulb.png": "src/svg/bulb-outline.svg",
    "chevron_down.png": "src/svg/chevron-down.svg",
    "chevron_forward.png": "src/svg/chevron-forward.svg",
    "poster_auto.png": "src/svg/color-wand-outline.svg",
}
_SHIPPED_TEXTS = [
    REPO_ROOT / "addon.xml",
    REPO_ROOT / "LICENSE.txt",
    ICON_DIR / "LICENSE-icons.txt",
    SKIN_1080I / "script-picturelib-albums.xml",
    SKIN_1080I / "script-picturelib-standard.xml",
    SKIN_1080I / "script-picturelib-poster.xml",
    SKIN_1080I / "script-picturelib-exclusions.xml",
]


def _addon_license() -> str:
    """Read the ``<license>`` text of ``addon.xml`` (inside the metadata extension).

    Returns:
        The text, whitespace-normalised; empty if there is none.
    """
    root = ET.parse(REPO_ROOT / "addon.xml").getroot()
    node = root.find("./extension[@point='xbmc.addon.metadata']/license")
    return " ".join((node.text or "").split()) if node is not None else ""


def _flat(text: str) -> str:
    """Normalise whitespace, so phrases broken across lines can be found.

    Args:
        text: The text.

    Returns:
        The text with each run of whitespace made one space.
    """
    return " ".join(text.split())


def _split_license() -> tuple[str, str]:
    """Split ``LICENSE.txt`` at the heading of item 4.

    Returns:
        The overview above that heading (items 1-3) and the text below it; the second part is
        empty if the heading is missing.
    """
    text = (REPO_ROOT / "LICENSE.txt").read_text(encoding="utf-8")
    heading = f"{_GPL_HEADING}\n{'-' * len(_GPL_HEADING)}\n"
    overview, _, gpl = text.partition(heading)
    return overview, gpl


def _overview() -> str:
    """Read the overview at the top of ``LICENSE.txt`` (items 1-3).

    Returns:
        Its text.
    """
    return _split_license()[0]


def _overview_sections() -> dict[int, str]:
    """Split the overview into its numbered sections.

    Returns:
        Each section's heading and body, whitespace-normalised, by its number.
    """
    text = _overview()
    starts = list(_HEADING.finditer(text))
    ends = [m.start() for m in starts[1:]] + [len(text)]
    return {int(m.group(1)): _flat(text[m.start() : end]) for m, end in zip(starts, ends)}


def _icon_entries() -> dict[str, str]:
    """Split ``LICENSE-icons.txt`` into its entries: an unindented ``*.png`` line, then its text.

    Returns:
        Each entry's whitespace-normalised text by image file name.
    """
    text = (ICON_DIR / "LICENSE-icons.txt").read_text(encoding="utf-8")
    starts = list(re.finditer(r"^(\S+\.png)$", text, flags=re.MULTILINE))
    ends = [m.start() for m in starts[1:]] + [len(text)]
    return {m.group(1): _flat(text[m.end() : end]) for m, end in zip(starts, ends)}


def test_addon_xml_license_states_each_part_and_the_icon_license() -> None:
    """The user-visible ``<license>`` line is exactly the statement the user approved."""
    assert _addon_license() == (
        "GPL-2.0-or-later (code); MIT (icons, Ionicons); CC BY 4.0 (place data). "
        "Details: LICENSE.txt"
    )


@pytest.mark.parametrize("obsolete", ["NC-SA", "personal use"])
def test_addon_xml_license_no_longer_names_an_obsolete_icon_term(obsolete: str) -> None:
    """Neither the CC BY-NC-SA 4.0 icons nor the "personal use only" icon are in ``<license>``.

    Args:
        obsolete: A term of a superseded icon credit.
    """
    assert obsolete not in _addon_license()


def test_license_file_ends_with_item_4_the_gpl_version_2_text() -> None:
    """Item 4 of ``LICENSE.txt`` is the GNU General Public License, version 2, from the FSF."""
    gpl = _split_license()[1]

    assert "GNU GENERAL PUBLIC LICENSE" in gpl
    assert "Version 2, June 1991" in gpl
    assert "TERMS AND CONDITIONS FOR COPYING, DISTRIBUTION AND MODIFICATION" in gpl
    assert gpl.rstrip().endswith("Public License instead of this License.")


def test_notice_file_was_merged_into_license_and_is_gone() -> None:
    """``NOTICE.txt`` is gone; its text lives in ``LICENSE.txt`` (user decision 2026-11-19)."""
    assert not (REPO_ROOT / "NOTICE.txt").exists()


@pytest.mark.parametrize("path", _SHIPPED_TEXTS, ids=[p.name for p in _SHIPPED_TEXTS])
def test_no_shipped_text_refers_to_the_removed_notice_file(path: Path) -> None:
    """No shipped text sends the reader to ``NOTICE.txt``.

    Args:
        path: A shipped text file.
    """
    assert "NOTICE.txt" not in path.read_text(encoding="utf-8")


def test_overview_gives_the_code_license_with_the_or_later_option() -> None:
    """Item 1 offers the code under GPL version 2 or any later version, with the holder."""
    text = _overview_sections()[1]

    assert "Copyright (C) 2026 dks" in text
    assert "either version 2 of the License, or (at your option) any later version" in text
    assert "The full text of version 2 is in item 4 below." in text


def test_overview_has_the_code_the_icons_and_the_place_data_apart() -> None:
    """The overview has three numbered sections: code, the album icons, place data."""
    sections = _overview_sections()

    assert sorted(sections) == [1, 2, 3]
    assert "GPL-2.0-or-later" in sections[1]
    assert "album_dark.png" in sections[2]
    assert "GeoNames" in sections[3]


def test_overview_code_section_covers_white_png_but_not_the_icons() -> None:
    """The GPL covers the add-on's own ``white.png``; it never claims an Ionicons icon."""
    code = _overview_sections()[1]

    assert "resources/skins/Default/media/white.png" in code
    assert [name for name in _ICONS if name in code] == []


def test_every_overview_heading_is_underlined_to_its_length() -> None:
    """Each numbered heading has a dash line exactly as long as the heading under it."""
    found = [m.group(0).split("\n") for m in _HEADING.finditer(_overview())]

    assert [(heading, len(dashes) == len(heading)) for heading, dashes in found] == [
        (heading, True) for heading, _ in found
    ]
    assert len(found) == 3


def test_overview_icon_heading_names_every_icon() -> None:
    """Item 2's heading names the seven icons and their MIT license."""
    heading = _overview_sections()[2].split(" -")[0]

    assert heading == (
        "2. Icons: album_dark.png, album_white.png, arrow_add.png, bulb.png, chevron_down.png, "
        "chevron_forward.png and poster_auto.png (MIT License, Ionicons)"
    )


def test_overview_intro_no_longer_says_a_part_has_no_license() -> None:
    """The text above item 1 says every part has a license, with no exception for the icon."""
    text = _overview()
    first = _HEADING.search(text)
    assert first is not None
    intro = _flat(text[: first.start()])

    assert "has its own license" in intro
    assert [w for w in ("except", "has none") if w in intro] == []


def test_overview_icon_section_names_the_files_their_source_and_the_mit_license() -> None:
    """The icon section names every icon, Ionicons as their source, MIT and the terms file."""
    icon = _overview_sections()[2]

    assert [path for path in _ICON_PATHS if path not in icon] == []
    assert "resources/skins/Default/media/LICENSE-icons.txt" in icon
    assert "ionic-team/ionicons" in icon
    assert "Ionicons is licensed under the MIT License" in icon


def _icon_paragraph(name: str) -> str:
    """Find the paragraph of the overview that describes an icon.

    Args:
        name: The icon file.

    Returns:
        The paragraph that starts with the icon's path, whitespace-normalised; empty if none.
    """
    paragraphs = [_flat(p) for p in _overview().split("\n\n")]
    return next((p for p in paragraphs if p.startswith(_MEDIA_PATH + name)), "")


@pytest.mark.parametrize("name", _WHITE_ICONS)
def test_overview_icon_section_says_a_white_icon_only_has_its_colour_changed(name: str) -> None:
    """Each white icon's paragraph says its colour was changed to white, its drawing not.

    Args:
        name: The icon file.
    """
    paragraph = _icon_paragraph(name)

    assert "colour changed from black to white" in paragraph
    assert "the drawing is not changed" in paragraph


@pytest.mark.parametrize(("name", "source"), sorted(_SOURCES.items()))
def test_overview_icon_section_names_each_icons_ionicons_file(name: str, source: str) -> None:
    """Each drawn icon's paragraph names the Ionicons file it comes from.

    Args:
        name: The icon file.
        source: Its file in the Ionicons repository.
    """
    assert source in _icon_paragraph(name)


def test_overview_icon_section_limits_the_mit_license_to_these_icons() -> None:
    """The closing sentence keeps the MIT License to both icons, apart from the code."""
    icon = _overview_sections()[2]

    assert "The MIT License covers these icons only, not the code in item 1." in icon


def test_overview_icon_section_carries_the_mit_copyright_and_permission_notice() -> None:
    """MIT requires its copyright line and permission notice with every copy: both are there."""
    icon = _overview_sections()[2]

    assert "Copyright (c) 2015-present Ionic" in icon
    assert "Permission is hereby granted, free of charge" in icon
    assert (
        "The above copyright notice and this permission notice shall be included in all copies "
        "or substantial portions of the Software."
    ) in icon
    assert 'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND' in icon


def test_overview_place_data_section_credits_geonames_under_cc_by() -> None:
    """The place data section gives CC BY 4.0, the GeoNames credit and the data file."""
    place = _overview_sections()[3]

    assert "CC BY 4.0" in place
    assert "https://www.geonames.org/" in place
    assert "resources/data/geonames-cities15000.tsv.gz" in place


def test_every_path_the_overview_names_exists() -> None:
    """The files and folders the overview points at, inline or on their own line, are there."""
    named = re.findall(r"resources/[\w/.\-]*[\w/]", _overview())

    assert [path for path in _ICON_PATHS if path not in named] == []
    missing = [path for path in named if not (REPO_ROOT / path).exists()]
    assert missing == []


def test_icon_license_file_lists_exactly_the_images_of_its_folder() -> None:
    """``LICENSE-icons.txt`` has an entry for every image beside it, and for no other file."""
    images = sorted(p.name for p in ICON_DIR.iterdir() if p.suffix == ".png")

    assert sorted(_icon_entries()) == images == [*_ICONS, "white.png"]


def test_icon_license_file_gives_album_dark_png_the_mit_license_of_ionic() -> None:
    """The ``album_dark.png`` entry gives Ionicons by Ionic as its source and the MIT License."""
    entry = _icon_entries()["album_dark.png"]

    assert "Ionic" in entry
    assert "https://github.com/ionic-team/ionicons" in entry
    assert "License: MIT License" in entry


@pytest.mark.parametrize("name", _WHITE_ICONS)
def test_icon_license_file_gives_a_white_icon_its_ionicons_source_and_license(name: str) -> None:
    """A white icon's entry: an Ionicons icon by Ionic, made white, under the MIT License.

    Args:
        name: The icon file.
    """
    entry = _icon_entries().get(name, "")

    assert "Ionic" in entry
    assert "https://github.com/ionic-team/ionicons" in entry
    assert "colour changed from black to white" in entry
    assert "License: MIT License" in entry


@pytest.mark.parametrize(("name", "source"), sorted(_SOURCES.items()))
def test_icon_license_file_names_each_icons_ionicons_file_and_version(
    name: str, source: str
) -> None:
    """Each drawn icon's entry names the Ionicons file and version it was made from.

    Args:
        name: The icon file.
        source: Its file in the Ionicons repository.
    """
    entry = _icon_entries().get(name, "")

    assert source in entry
    assert "version 8.0.13" in entry


# Words of superseded icon credits: the CC BY-NC-SA 4.0 icons derived from Arctic Fuse 3, and the
# freeiconspng.com icon that was "personal use only" (both replaced on 2026-11-17).
_OBSOLETE_CREDITS = (
    "Arctic Fuse",
    "jurialmunkey",
    "CC BY-NC-SA",
    "freeiconspng",
    "personal use only",
    "NOT freely licensed",
    "no redistribution",
    "Redistribution is NOT permitted",
)


@pytest.mark.parametrize("path", _SHIPPED_TEXTS, ids=[p.name for p in _SHIPPED_TEXTS])
def test_no_shipped_file_keeps_an_obsolete_icon_credit(path: Path) -> None:
    """No shipped text still carries the Arctic Fuse or the freeiconspng.com icon credit.

    Args:
        path: A shipped text file.
    """
    text = _flat(path.read_text(encoding="utf-8"))

    assert [w for w in _OBSOLETE_CREDITS if w in text] == []
