"""Tests for the addon manifest ``addon.xml`` and the album window XML files.

Tasks T002, entry points T042, "PictureLib..." T062, album list window T089, standard album
manager T090.

Kodi reads the manifest to decide how the addon is installed and run. A wrong ``xbmc.python``
version keeps it from installing on Kodi 20, a missing extension point drops the script, plugin,
service, or context menu, and a ``library`` pointing at the wrong file runs the wrong entry point.
The first extension point is the add-on's main type, which decides whether the information dialog's
"Run" button is on (Tier 2, 2026-12-20).

The window XML cannot run here: its controls must have the IDs and types ``ui/album_list.py`` and
``ui/standard_manager.py`` use (``ui/common.py`` constants), or Kodi raises "Non-Existent Control"
at run time. Their look is checked where it can break silently: a texture the add-on does not ship
(the user's skin may lack it, and Kodi then draws nothing), and the frame of a settings-like
dialog: a dimmed screen behind it and an opaque panel under every control.
"""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Mapping, NamedTuple, Tuple, cast

import pytest
import xbmcaddon
from picturelib.library import scan
from picturelib.ui import common

REPO_ROOT = Path(__file__).resolve().parents[2]


def _addon() -> ET.Element:
    """Parse the repository's ``addon.xml``.

    Returns:
        The root ``<addon>`` element.
    """
    return ET.parse(REPO_ROOT / "addon.xml").getroot()


def _extensions(point: str) -> list[ET.Element]:
    """Find the ``<extension>`` elements for an extension point.

    Args:
        point: The extension point name, such as ``xbmc.service``.

    Returns:
        The matching elements, in document order.
    """
    return [e for e in _addon().findall("extension") if e.get("point") == point]


def _main_type() -> str:
    """Name the extension point Kodi takes as the add-on's main type.

    Kodi builds the add-on's types from its extension points in document order and takes the first
    one as the main type; the metadata is read separately and is not a type (Kodi 21.3,
    ``CAddonInfoBuilder``). The information dialog's buttons and Kodi's add-on lists follow it.

    Returns:
        The ``point`` attribute of that extension element.
    """
    metadata = ("xbmc.addon.metadata", "kodi.addon.metadata")
    return next(
        e.get("point") or ""
        for e in _addon().findall("extension")
        if e.get("point") not in metadata
    )


def _metadata_texts(tag: str) -> dict[str, str]:
    """Collect a metadata element's text by language.

    Args:
        tag: ``summary`` or ``description``.

    Returns:
        A mapping from lower-cased ``lang`` attribute to the element's text.
    """
    (metadata,) = _extensions("xbmc.addon.metadata")
    return {(e.get("lang") or "").lower(): e.text or "" for e in metadata.findall(tag)}


def test_addon_id_and_version() -> None:
    """The manifest declares the addon ID and the release version."""
    addon = _addon()

    # The expected version must equal the ``version`` attribute of addon.xml:
    # change both in the same commit at every release bump (0.2.0 now), so a
    # release is never cut with a stale manifest or a stale expectation.
    assert (addon.get("id"), addon.get("version")) == ("script.picturelib", "0.3.0")


def test_requires_python_abi_of_kodi_20() -> None:
    """``xbmc.python`` 3.0.1 is what Kodi 20 Nexus provides (research R20)."""
    versions = [
        i.get("version")
        for i in _addon().findall("requires/import")
        if i.get("addon") == "xbmc.python"
    ]

    assert versions == ["3.0.1"]


@pytest.mark.parametrize(
    ("point", "library"),
    [
        ("xbmc.python.script", "default.py"),
        ("xbmc.python.pluginsource", "default.py"),
        ("xbmc.service", "service.py"),
    ],
)
def test_extension_point_runs_its_entry_point(point: str, library: str) -> None:
    """Each runnable extension point is declared once and runs its entry-point file.

    Args:
        point: The extension point name.
        library: The entry-point file Kodi must run for it.
    """
    assert [e.get("library") for e in _extensions(point)] == [library]


def test_context_menu_extension_point_is_declared() -> None:
    """The context menu extension exists; its items arrive with tasks T062 and T109."""
    assert len(_extensions("kodi.context.item")) == 1


class _Item(NamedTuple):
    """The item a context menu condition is evaluated for (``CContextMenuItem::IsVisible``).

    Attributes:
        window: The active window's name, as ``Window.IsActive`` takes it.
        is_folder: ``ListItem.IsFolder``.
        is_parent: ``ListItem.IsParentFolder`` (the ``..`` item).
        extension: ``ListItem.FileExtension``: the extension without the dot, as listed.
    """

    window: str
    is_folder: bool
    is_parent: bool
    extension: str


_TOKEN = re.compile(r"\s*(\[|\]|\+|\||!|[A-Za-z]+(?:\.[A-Za-z]+)*(?:\((?:[^()]|\([^()]*\))*\))?)")
_IS_EQUAL_EXTENSION = re.compile(r"String\.IsEqual\(ListItem\.FileExtension,([^,()]+)\)$")


def _infobool(atom: str, item: _Item) -> bool:
    """Evaluate one infobool; only those research R20 confirmed are known.

    ``String.IsEqual`` lower-cases both sides (``CGUIInfoManager::GetMultiInfoBool``).

    Args:
        atom: The infobool, such as ``ListItem.IsFolder``.
        item: The item.

    Returns:
        Its value.

    Raises:
        AssertionError: For an infobool this evaluator (and research R20) does not cover.
    """
    known = {
        "Window.IsActive(pictures)": item.window == "pictures",
        "ListItem.IsFolder": item.is_folder,
        "ListItem.IsParentFolder": item.is_parent,
    }
    if atom in known:
        return known[atom]
    equal = _IS_EQUAL_EXTENSION.match(atom)
    if equal is None:
        raise AssertionError(f"infobool not covered by research R20: {atom}")
    return item.extension.lower() == equal.group(1).lower()


def _evaluate(condition: str, item: _Item | Mapping[str, bool]) -> bool:
    """Evaluate a Kodi boolean expression: ``!`` binds tighter than ``+`` (and), then ``|`` (or).

    Args:
        condition: The ``visible`` text.
        item: The context menu item; or the value of each infobool, which must name them all.

    Returns:
        Whether the menu item (or the control) shows.
    """
    tokens: list[str] = _TOKEN.findall(condition)
    assert "".join(tokens) == re.sub(r"\s", "", condition), f"cannot read {condition!r}"
    position = 0

    def take() -> str:
        """Consume the next token.

        Returns:
            The token.
        """
        nonlocal position
        position += 1
        return tokens[position - 1]

    def peek() -> str:
        """Look at the next token.

        Returns:
            The token, or an empty string at the end.
        """
        return tokens[position] if position < len(tokens) else ""

    def factor() -> bool:
        """Read ``!factor``, ``[expression]`` or an infobool.

        Returns:
            Its value.
        """
        token = take()
        if token == "!":
            return not factor()
        if token == "[":
            value = expression()
            assert take() == "]"
            return value
        return _infobool(token, item) if isinstance(item, _Item) else item[token]

    def term() -> bool:
        """Read factors joined by ``+``.

        Returns:
            Their conjunction.
        """
        values = [factor()]
        while peek() == "+":
            take()
            values.append(factor())
        return all(values)

    def expression() -> bool:
        """Read terms joined by ``|``.

        Returns:
            Their disjunction.
        """
        values = [term()]
        while peek() == "|":
            take()
            values.append(term())
        return any(values)

    value = expression()
    assert position == len(tokens), f"unread tokens in {condition!r}"
    return value


def _library_menu_item() -> ET.Element:
    """Find the "PictureLib..." context menu item.

    Returns:
        The ``<item>`` whose ``library`` is ``context_library.py``.
    """
    (extension,) = _extensions("kodi.context.item")
    (item,) = [i for i in extension.iter("item") if i.get("library") == "context_library.py"]
    return item


def test_library_menu_item_is_in_kodis_main_context_menu() -> None:
    """The item sits in ``kodi.core.main``, so it shows directly in the item's context menu."""
    (extension,) = _extensions("kodi.context.item")
    menus = [
        m
        for m in extension.iter("menu")
        if any(i.get("library") == "context_library.py" for i in m.findall("item"))
    ]

    assert [m.get("id") for m in menus] == ["kodi.core.main"]


def test_library_menu_label_is_an_addon_string_id() -> None:
    """Kodi localizes a numeric label; the ID exists in ``strings.po`` (the fake raises if not)."""
    label = _library_menu_item().findtext("label") or ""

    assert label.isdigit()
    assert xbmcaddon.Addon().getLocalizedString(int(label)).startswith("PictureLib")


_PICTURES_FOLDER = _Item("pictures", True, False, "")


@pytest.mark.parametrize(
    ("item", "shown"),
    [
        (_PICTURES_FOLDER, True),
        (_Item("pictures", True, False, "2024"), True),
        (_Item("pictures", False, False, "JPG"), True),
        (_Item("pictures", False, False, "jpeg"), True),
        (_Item("pictures", False, False, "txt"), False),
        (_Item("pictures", False, False, ""), False),
        (_Item("pictures", True, True, ""), False),
        (_Item("videos", True, False, ""), False),
        (_Item("videos", False, False, "jpg"), False),
    ],
    ids=[
        "folder",
        "folder-with-dot",
        "upper-case-jpg",
        "jpeg",
        "other-file",
        "no-extension",
        "parent-folder",
        "folder-in-videos",
        "picture-in-videos",
    ],
)
def test_library_menu_shows_for_folders_and_pictures_in_the_pictures_window(
    item: _Item, shown: bool
) -> None:
    """``visible``: a folder or a picture file, in the Pictures window, never ``..`` (R20).

    Args:
        item: The item the menu is opened on.
        shown: Whether the item must show.
    """
    condition = _library_menu_item().findtext("visible") or ""

    assert _evaluate(condition, item) is shown


@pytest.mark.parametrize("extension", sorted(scan.IMAGE_EXTENSIONS | scan.VIDEO_EXTENSIONS))
def test_library_menu_shows_for_every_extension_the_scan_registers(extension: str) -> None:
    """Every file a scan would register can be added or removed from the menu.

    Args:
        extension: A picture extension of the scan, with the dot.
    """
    condition = _library_menu_item().findtext("visible") or ""

    assert _evaluate(condition, _Item("pictures", False, False, extension[1:].upper()))


def test_evaluator_binds_and_tighter_than_or() -> None:
    """``a + b | c`` is ``(a + b) | c`` in Kodi, so a missing bracket fails the tests above."""
    condition = "Window.IsActive(pictures) + ListItem.IsParentFolder | ListItem.IsFolder"

    assert _evaluate(condition, _Item("videos", True, False, "")) is True
    assert _evaluate(f"!{condition}", _Item("pictures", True, True, "")) is True


def test_evaluator_reads_an_infobool_with_an_infolabel_inside() -> None:
    """``String.IsEmpty(ListItem.Property(header))`` is one infobool, brackets and all."""
    empty = "String.IsEmpty(ListItem.Property(header))"
    system = "String.IsEqual(ListItem.Property(album_type),system)"

    assert _evaluate(f"{empty} + !{system}", {empty: True, system: False}) is True
    assert _evaluate(f"{empty} + !{system}", {empty: True, system: True}) is False


def test_script_provides_image_content() -> None:
    """The script is listed under Kodi's Picture add-ons; it opens the album list."""
    (extension,) = _extensions("xbmc.python.script")

    assert "image" in (extension.findtext("provides") or "").split()


def test_plugin_source_declares_no_content_so_picture_add_ons_lists_one_entry() -> None:
    """The plugin source has no ``provides``, so Kodi does not list a second PictureLib.

    With ``image`` on both extension points, Kodi's Picture add-ons showed two entries, the plugin
    (opening the settings) next to the script (opening the album list; Tier 2, 2026-11-16). The
    plugin stays usable by its ``plugin://`` paths for skins and other add-ons.
    """
    (extension,) = _extensions("xbmc.python.pluginsource")

    assert extension.find("provides") is None


def test_run_button_is_off_while_the_plugin_source_declares_no_content() -> None:
    """Kodi's "Run" button must not be on when it cannot start anything (Tier 2, 2026-12-20).

    The information dialog's "Run" runs ``RunAddon``, which prefers the plugin source over the
    script. A plugin source without ``provides`` ends in ``RunPlugin(<add-on id>)``, which Kodi
    cannot resolve, so the dialog closed and nothing started. Kodi turns "Run" on only for a script
    or a plugin source as the main type, so the main type has to be something else (the service)
    for as long as the plugin source declares no content. Content on the plugin source would make
    "Run" work, but lists PictureLib twice under Picture add-ons (the test above).
    """
    (extension,) = _extensions("xbmc.python.pluginsource")
    run_starts_nothing = extension.find("provides") is None
    run_is_on = _main_type() in ("xbmc.python.script", "xbmc.python.pluginsource")

    assert not (run_starts_nothing and run_is_on), f"main type {_main_type()} turns on a dead Run"


@pytest.mark.parametrize("lang", ["en_gb", "ko_kr"])
def test_metadata_has_summary_in_language(lang: str) -> None:
    """The add-on browser has a summary in each supported language.

    Args:
        lang: Lower-cased Kodi language code.
    """
    assert _metadata_texts("summary").get(lang, "").strip()


ENTRY_POINTS = (
    "xbmc.python.script",
    "xbmc.python.pluginsource",
    "xbmc.service",
    "kodi.context.item",
)


def _missing_entry_points(manifest: Path) -> list[str]:
    """List entry-point files an ``addon.xml`` declares that do not exist next to it.

    Args:
        manifest: The ``addon.xml`` file.

    Returns:
        ``"<point>: <library>"`` per missing file, sorted.
    """
    missing = set()
    for extension in ET.parse(manifest).getroot().findall("extension"):
        point = extension.get("point")
        if point not in ENTRY_POINTS:
            continue
        for element in extension.iter():
            library = element.get("library")
            if library is not None and not (manifest.parent / library).is_file():
                missing.add(f"{point}: {library}")
    return sorted(missing)


def test_every_declared_entry_point_file_exists() -> None:
    """Each entry-point file the four extension points name is in the repository (tasks T042)."""
    assert _missing_entry_points(REPO_ROOT / "addon.xml") == []


def test_missing_entry_point_files_are_reported(tmp_path: Path) -> None:
    """A missing extension or context menu item ``library`` is reported; present ones are not.

    Args:
        tmp_path: pytest's per-test directory, holding a planted addon.
    """
    (tmp_path / "default.py").write_text("", encoding="utf-8")
    (tmp_path / "addon.xml").write_text(
        '<addon id="x">'
        '<extension point="xbmc.python.script" library="default.py"/>'
        '<extension point="xbmc.service" library="missing.py"/>'
        '<extension point="kodi.context.item"><menu id="kodi.core.main">'
        '<item library="default.py"/><item library="context_x.py"/>'
        "</menu></extension>"
        '<extension point="xbmc.addon.metadata"/>'
        "</addon>",
        encoding="utf-8",
    )

    assert _missing_entry_points(tmp_path / "addon.xml") == [
        "kodi.context.item: context_x.py",
        "xbmc.service: missing.py",
    ]


# --- the album list window (T089, album-manager-ui.md §2) ----------------------------------------

SKIN_1080I = REPO_ROOT / "resources" / "skins" / "Default" / "1080i"
ALBUMS_XML = SKIN_1080I / "script-picturelib-albums.xml"
_ADDON_LABEL = re.compile(r"^\$ADDON\[script\.picturelib (\d+)\]$")


def _albums_window() -> ET.Element:
    """Parse the album list window XML.

    Returns:
        The root ``<window>`` element.
    """
    return ET.parse(ALBUMS_XML).getroot()


def _controls_with_id(control_id: int) -> list[ET.Element]:
    """Find the album list window's controls with an ID.

    Args:
        control_id: The control ID.

    Returns:
        The ``<control>`` elements with that ID, in document order.
    """
    return [c for c in _albums_window().iter("control") if c.get("id") == str(control_id)]


def _shown_label(control: ET.Element) -> str:
    """Give the text a control's ``$ADDON[]`` label shows in the GUI language (``en_gb`` here).

    Args:
        control: The control.

    Returns:
        The localized label.
    """
    match = _ADDON_LABEL.match(control.findtext("label", default=""))
    assert match is not None, f"control {control.get('id')} has no $ADDON[] label"
    return xbmcaddon.Addon().getLocalizedString(int(match.group(1)))


@pytest.mark.parametrize(
    ("control_id", "kind"),
    [
        (common.ALBUMS_LIST, "list"),
        (common.ALBUMS_NEW, "button"),
        (common.ALBUMS_EDIT, "button"),
        (common.ALBUMS_DELETE, "button"),
        (common.ALBUMS_CLOSE, "button"),
    ],
    ids=["list", "new", "edit", "delete", "close"],
)
def test_album_list_window_has_each_control_once_with_its_type(control_id: int, kind: str) -> None:
    """Every control ID ``ui/album_list.py`` uses is in the XML once, as the right control type.

    Args:
        control_id: The ``ui/common.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _controls_with_id(control_id)] == [kind]


def test_album_list_window_starts_with_the_focus_on_the_list() -> None:
    """``<defaultcontrol>`` is the album list."""
    assert _albums_window().findtext("defaultcontrol") == str(common.ALBUMS_LIST)


@pytest.mark.parametrize(
    ("control_id", "shown"),
    [
        (common.ALBUMS_NEW, "New"),
        (common.ALBUMS_EDIT, "Edit"),
        (common.ALBUMS_DELETE, "Delete"),
        (common.ALBUMS_CLOSE, "Close"),
    ],
    ids=["new", "edit", "delete", "close"],
)
def test_album_list_buttons_show_their_localized_labels(control_id: int, shown: str) -> None:
    """Each button's label is an addon string (constitution VII) with the expected text.

    Args:
        control_id: The button.
        shown: Its English label.
    """
    (button,) = _controls_with_id(control_id)

    assert _shown_label(button) == shown


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_album_list_items_show_name_count_type_and_selection(layout: str) -> None:
    """Both item layouts show what the Python puts on each item, and a mark on selected items.

    Args:
        layout: The list's item layout element.
    """
    (album_list,) = _controls_with_id(common.ALBUMS_LIST)
    (element,) = album_list.findall(layout)
    texts = " ".join(t.text or "" for t in element.iter() if t.tag in ("texture", "label"))
    visible = " ".join(v.text or "" for v in element.iter("visible"))

    for info in ("ListItem.Label", "ListItem.Label2", "ListItem.Art(icon)"):
        assert f"$INFO[{info}]" in texts, info
    assert "ListItem.IsSelected" in visible


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_album_list_items_have_no_poster_column(layout: str) -> None:
    """No item layout shows a poster (user decision 2026-11-17): no ``thumb`` art, no fallback.

    Args:
        layout: The list's item layout element.
    """
    (album_list,) = _controls_with_id(common.ALBUMS_LIST)
    (element,) = album_list.findall(layout)
    textures = [t for t in element.iter() if t.tag.startswith("texture")]

    assert [t.text for t in textures if "thumb" in (t.text or "") or t.get("fallback")] == []


# Sizes about those of Estuary 21.3 (the user asked for about that size, Tier 2 2026-11-18): its
# list rows (``list_item_height`` 75) and its settings buttons (``DefaultSettingButton`` height 70).
ROW_HEIGHT = 75
BAR_HEIGHT = 70
ROW_WIDTH = 1180
_BUTTONS = [common.ALBUMS_NEW, common.ALBUMS_EDIT, common.ALBUMS_DELETE, common.ALBUMS_CLOSE]


def _layout(name: str) -> ET.Element:
    """Give one item layout of the album list.

    Args:
        name: ``itemlayout`` or ``focusedlayout``.

    Returns:
        The layout element.
    """
    (album_list,) = _controls_with_id(common.ALBUMS_LIST)
    (element,) = album_list.findall(name)
    return element


# The kinds of rows of the album list (T176): a user album, a system album (``album_type`` is
# ``system``) and a heading (the ``header`` property set, no ``album_type``). A heading over albums
# has the ``foldable`` property, and ``collapsed`` too while they are folded (T178): "heading" is
# such a heading unfolded, "heading-folded" folded, "heading-empty" one without albums.
_KINDS = ("user", "system", "heading", "heading-folded", "heading-empty")
_HEADINGS = ("heading", "heading-folded", "heading-empty")


def _row_infobools(kind: str, focused: bool = True, selected: bool = False) -> dict[str, bool]:
    """Give the infobools an album list row is drawn with.

    Args:
        kind: A row kind of :data:`_KINDS`.
        focused: Whether the list has the focus.
        selected: Whether the item is selected.

    Returns:
        Each infobool the album list's layouts use, with its value for such a row.
    """
    return {
        f"Control.HasFocus({common.ALBUMS_LIST})": focused,
        "ListItem.IsSelected": selected,
        "String.IsEmpty(ListItem.Property(header))": kind not in _HEADINGS,
        "String.IsEqual(ListItem.Property(album_type),system)": kind == "system",
        "String.IsEmpty(ListItem.Property(foldable))": kind not in ("heading", "heading-folded"),
        "String.IsEmpty(ListItem.Property(collapsed))": kind != "heading-folded",
    }


def _shown(layout: ET.Element, infobools: Mapping[str, bool]) -> list[ET.Element]:
    """Give the controls of a row its ``visible`` conditions let Kodi draw.

    Args:
        layout: The item layout.
        infobools: The value of every infobool the conditions use.

    Returns:
        The controls, in document order.
    """
    return [
        c
        for c in layout.iter("control")
        if c.findtext("visible") is None or _evaluate(c.findtext("visible", ""), infobools)
    ]


def _album_row(layout: ET.Element, kind: str = "user") -> list[ET.Element]:
    """Give the controls an album list row of one kind can show.

    Args:
        layout: An item layout of the album list.
        kind: A row kind of :data:`_KINDS`.

    Returns:
        The controls shown with the list focused or not, the item selected or not.
    """
    states = [_row_infobools(kind, f, s) for f in (True, False) for s in (True, False)]
    return [c for c in layout.iter("control") if any(c in _shown(layout, i) for i in states)]


def _row_label(layout: ET.Element, info: str) -> ET.Element:
    """Find the label control of a row that shows one ``ListItem`` value.

    Args:
        layout: The item layout.
        info: ``ListItem.Label`` or ``ListItem.Label2``.

    Returns:
        The one label control showing ``$INFO[<info>]``.
    """
    (label,) = [c for c in layout.iter("control") if c.findtext("label") == f"$INFO[{info}]"]
    return label


def _album_label(layout: ET.Element, info: str, kind: str = "user") -> ET.Element:
    """Find the label control of an album list row that shows one ``ListItem`` value.

    Args:
        layout: An item layout of the album list.
        info: ``ListItem.Label`` or ``ListItem.Label2``.
        kind: A row kind of :data:`_KINDS`.

    Returns:
        The one label control showing ``$INFO[<info>]`` on such a row.
    """
    (label,) = [c for c in _album_row(layout, kind) if c.findtext("label") == f"$INFO[{info}]"]
    return label


def _bars(layout: ET.Element) -> list[ET.Element]:
    """Give the bars of a row: its images of the add-on's ``white.png`` (focus, selection).

    Args:
        layout: The item layout.

    Returns:
        The image controls, in document order.
    """
    return [c for c in layout.iter("control") if c.findtext("texture") == "white.png"]


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_album_list_rows_are_as_tall_as_estuary_list_rows(layout: str) -> None:
    """Each row is 75 high, as Estuary's list rows, and as wide as the list.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)

    assert (element.get("height"), element.get("width")) == (str(ROW_HEIGHT), str(ROW_WIDTH))


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_album_list_bars_are_as_tall_as_estuary_settings_buttons(layout: str) -> None:
    """Every bar is 70 high from the row's top-left; all but the cursor's edge strip span the row.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    bars = [_rect(bar) for bar in _bars(element) if bar in _album_row(element)]

    assert {(bar.left, bar.top, bar.height) for bar in bars} == {(0, 0, BAR_HEIGHT)}
    narrow = [bar for bar in bars if bar.width != ROW_WIDTH]
    assert len(narrow) == {"itemlayout": 0, "focusedlayout": 1}[layout]


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
@pytest.mark.parametrize("info", ["ListItem.Label", "ListItem.Label2"])
def test_album_list_labels_span_the_bar_so_their_text_is_centred_on_it(
    layout: str, info: str
) -> None:
    """The name and the count are as tall as the bar, from its top, centred vertically.

    Args:
        layout: The list's item layout element.
        info: The value the label shows.
    """
    label = _album_label(_layout(layout), info)
    rect = _rect(label)

    assert (rect.top, rect.height, label.findtext("aligny")) == (0, BAR_HEIGHT, "center")


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_album_list_icon_is_centred_on_the_bar(layout: str) -> None:
    """The album icon sits as far from the bar's top as from its bottom.

    Args:
        layout: The list's item layout element.
    """
    (icon,) = [
        _rect(c)
        for c in _layout(layout).iter("control")
        if c.findtext("texture") == "$INFO[ListItem.Art(icon)]"
    ]

    assert icon.top * 2 + icon.height == BAR_HEIGHT


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_no_control_of_an_album_row_extends_beyond_the_row(layout: str) -> None:
    """Every control of a row lies inside it, so rows never draw over each other.

    Args:
        layout: The list's item layout element.
    """
    row = _Rect(0, 0, ROW_WIDTH, ROW_HEIGHT)
    controls = list(_layout(layout).iter("control"))

    assert len(controls) == {"itemlayout": 9, "focusedlayout": 11}[layout]
    assert [_rect(c) for c in controls if not row.holds(_rect(c))] == []


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_album_list_icon_name_and_count_sit_side_by_side_inside_the_row(layout: str) -> None:
    """Icon, name and count follow each other left to right without overlapping, in the row.

    The count is long since it carries its unit (``9,500 items``): the name must stop before it.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    (icon,) = [
        _rect(c)
        for c in element.iter("control")
        if c.findtext("texture") == "$INFO[ListItem.Art(icon)]"
    ]
    name = _rect(_album_label(element, "ListItem.Label"))
    count = _rect(_album_label(element, "ListItem.Label2"))

    assert icon.left >= 0
    assert icon.left + icon.width <= name.left
    assert name.left + name.width <= count.left
    assert count.left + count.width <= ROW_WIDTH


@pytest.mark.parametrize("control_id", _BUTTONS, ids=["new", "edit", "delete", "close"])
def test_album_list_buttons_are_as_tall_as_estuary_settings_buttons(control_id: int) -> None:
    """``New``, ``Edit``, ``Delete`` and ``Close`` are 70 high, as Estuary's settings buttons.

    Args:
        control_id: The button.
    """
    (button,) = _controls_with_id(control_id)

    assert _rect(button).height == BAR_HEIGHT


# What a row shows, composited from its bars as Kodi draws them (in document order, each tinted
# white.png blended by its alpha over what is under it). The cursor is the item the list's cursor
# is on: Kodi draws it with the focused layout whether or not the list has the focus, so it is
# what ``Edit`` and ``Delete`` act on after the focus moved to the buttons (Tier 2, 2026-11-19).
# The standard manager's two lists show it the same way, for ``→`` and ``Delete`` (T175).
_Colour = Tuple[int, int, int]
# Least difference, in the channel that differs most, for two row looks to count as different at
# a glance: about 8 % of the 0-255 range.
_CONTRAST = 20
# A pixel at the row's left edge.
_EDGE = 2
# A pixel row inside every list's bars (66 or 70 high from the row's top).
_BAR_Y = 30
# The lists whose rows are composited: a window of WINDOW_XML and the list's control ID.
_LISTS = {
    "albums": ("albums", common.ALBUMS_LIST),
    "standard-members": ("standard", common.STANDARD_MEMBERS),
    "standard-source": ("standard", common.STANDARD_SOURCE),
}


def _list_layout(listed: str, name: str) -> ET.Element:
    """Give one item layout of a list of :data:`_LISTS`.

    Args:
        listed: A key of :data:`_LISTS`.
        name: ``itemlayout`` or ``focusedlayout``.

    Returns:
        The layout element.
    """
    window, list_id = _LISTS[listed]
    root = ET.parse(WINDOW_XML[window]).getroot()
    (control,) = [c for c in root.iter("control") if c.get("id") == str(list_id)]
    (element,) = control.findall(name)
    return element


def _middle(listed: str) -> int:
    """Give the distance of a pixel in the middle of a list's row from its left edge.

    Args:
        listed: A key of :data:`_LISTS`.

    Returns:
        Half the row's width.
    """
    return int(_list_layout(listed, "itemlayout").get("width", "0")) // 2


class _RowState(NamedTuple):
    """How a row of a list is drawn.

    Attributes:
        layout: ``itemlayout`` for a row without the cursor, else ``focusedlayout``.
        focused: Whether the list has the focus (``Control.HasFocus(<list ID>)``).
        selected: Whether the item is selected (``ListItem.IsSelected``).
    """

    layout: str
    focused: bool
    selected: bool


_ROW_STATES = {
    "row": _RowState("itemlayout", True, False),
    "row-selected": _RowState("itemlayout", True, True),
    "focus": _RowState("focusedlayout", True, False),
    "focus-selected": _RowState("focusedlayout", True, True),
    "cursor": _RowState("focusedlayout", False, False),
    "cursor-selected": _RowState("focusedlayout", False, True),
}


def _argb(text: str) -> tuple[float, _Colour]:
    """Split a ``colordiffuse`` value.

    Args:
        text: ``AARRGGBB`` in hexadecimal.

    Returns:
        The alpha (0-1) and the colour.
    """
    value = int(text, 16)
    return (value >> 24) / 255, ((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF)


def _diffuse(image: ET.Element) -> tuple[float, _Colour]:
    """Give the alpha and colour an image control tints ``white.png`` with.

    Args:
        image: The image control.

    Returns:
        The alpha (0-1) and the colour; opaque white without ``colordiffuse``.
    """
    texture = image.find("texture")
    assert texture is not None
    return _argb(texture.get("colordiffuse", "FFFFFFFF"))


def _under_list(listed: str) -> _Colour:
    """Give the colour under a list: the last opaque image of its window holding the list.

    Args:
        listed: A key of :data:`_LISTS`.

    Returns:
        The colour.
    """
    window, list_id = _LISTS[listed]
    controls = _top_level(window)
    (shown,) = [c for c in controls if c.get("id") == str(list_id)]
    images = [
        c
        for c in controls
        if c.get("type") == "image" and _alpha(c) == 255 and _rect(c).holds(_rect(shown))
    ]
    return _diffuse(images[-1])[1]


def _row_pixel(listed: str, state: str, x: int, kind: str = "user", y: int = _BAR_Y) -> _Colour:
    """Composite the bars of a list's row at one pixel.

    Args:
        listed: A key of :data:`_LISTS`.
        state: A key of :data:`_ROW_STATES`.
        x: The pixel's distance from the row's left edge.
        kind: A row kind of :data:`_KINDS` (album list only; other lists ignore it).
        y: The pixel's distance from the row's top.

    Returns:
        The colour shown there.
    """
    layout, focused, selected = _ROW_STATES[state]
    infobools = {
        **_row_infobools(kind, focused, selected),
        f"Control.HasFocus({_LISTS[listed][1]})": focused,
    }
    shown = _under_list(listed)
    for bar in _bars(_list_layout(listed, layout)):
        rect, condition = _rect(bar), bar.findtext("visible")
        if condition is not None and not _evaluate(condition, infobools):
            continue
        if rect.left <= x < rect.left + rect.width and rect.top <= y < rect.top + rect.height:
            alpha, colour = _diffuse(bar)
            blended = (round(c * alpha + s * (1 - alpha)) for c, s in zip(colour, shown))
            shown = cast(_Colour, tuple(blended))
    return shown


def _difference(first: _Colour, second: _Colour) -> int:
    """Measure how far apart two colours are.

    Args:
        first: A colour.
        second: Another colour.

    Returns:
        The difference in the channel that differs most.
    """
    return max(abs(a - b) for a, b in zip(first, second))


def test_row_pixel_composites_a_translucent_bar_over_what_is_under_it() -> None:
    """A selected row shows the 31 % accent tint over the list background (hand-computed)."""
    middle = ROW_WIDTH // 2

    assert _row_pixel("albums", "row", middle) == (0x23, 0x28, 0x30)
    assert _row_pixel("albums", "row-selected", middle) == (30, 83, 105)


@pytest.mark.parametrize("listed", list(_LISTS))
@pytest.mark.parametrize(
    ("state", "other"),
    [
        ("cursor", "row"),
        ("cursor", "row-selected"),
        ("cursor", "focus"),
        ("cursor-selected", "row-selected"),
        ("cursor-selected", "cursor"),
        ("cursor-selected", "focus-selected"),
    ],
)
def test_list_cursor_without_focus_is_told_apart_from_other_rows(
    state: str, other: str, listed: str
) -> None:
    """With the focus elsewhere, the cursor's row differs from every other kind of row.

    It differs from an unselected and a selected row, and from the focused row; a selected cursor
    row still shows that it is selected. So it is in the album list (focus on its buttons) and in
    both lists of the standard manager (focus on ``→`` or ``Delete``, T175).

    Args:
        state: The cursor row's state.
        other: The state it must differ from.
        listed: The list.
    """
    middle = _middle(listed)
    difference = _difference(_row_pixel(listed, state, middle), _row_pixel(listed, other, middle))

    assert difference >= _CONTRAST


@pytest.mark.parametrize("listed", list(_LISTS))
@pytest.mark.parametrize("state", ["cursor", "cursor-selected"])
def test_list_cursor_without_focus_has_a_strip_at_its_left_edge(state: str, listed: str) -> None:
    """The cursor's row has a strip at its left edge, drawn over the selection tint too.

    Args:
        state: The cursor row's state.
        listed: The list.
    """
    edge, middle = _row_pixel(listed, state, _EDGE), _row_pixel(listed, state, _middle(listed))

    assert _difference(edge, middle) >= _CONTRAST


# --- the album list's group headings, system album titles and hint (T176) -------------------
# What a row's controls draw, for comparing rows: each element's tag, text and attributes.
_Drawn = Tuple[Tuple[str, str, Tuple[Tuple[str, str], ...]], ...]


def _drawn(control: ET.Element) -> _Drawn:
    """Describe what a control draws, whitespace between elements left out.

    Args:
        control: The control.

    Returns:
        Its elements' tags, texts and attributes, in document order.
    """
    return tuple(
        (e.tag, (e.text or "").strip(), tuple(sorted(e.attrib.items()))) for e in control.iter()
    )


def _heading_row(state: str, kind: str = "heading") -> list[ET.Element]:
    """Give the controls a heading row shows.

    Args:
        state: A key of :data:`_ROW_STATES`.
        kind: A heading kind of :data:`_HEADINGS`.

    Returns:
        The controls, in document order.
    """
    layout, focused, selected = _ROW_STATES[state]
    return _shown(_layout(layout), _row_infobools(kind, focused, selected))


def _heading_label(state: str, kind: str = "heading") -> ET.Element:
    """Find the label a heading row shows its text in.

    Args:
        state: A key of :data:`_ROW_STATES`.
        kind: A heading kind of :data:`_HEADINGS`.

    Returns:
        The one label control of the row.
    """
    (label,) = [c for c in _heading_row(state, kind) if c.get("type") == "label"]
    return label


@pytest.mark.parametrize("kind", _HEADINGS)
@pytest.mark.parametrize("state", list(_ROW_STATES))
def test_heading_row_shows_its_label_and_a_separator_under_it_but_no_icon_or_count(
    state: str, kind: str
) -> None:
    """A heading shows its text and a 2-pixel line across the row below it: no icon, no count.

    Args:
        state: How the row is drawn.
        kind: The heading's kind.
    """
    shown = _heading_row(state, kind)
    label = _heading_label(state, kind)
    (line,) = [c for c in shown if c.get("type") == "image" and _rect(c).height == 2]
    infos = [e.text or "" for c in shown for e in c.iter() if e.tag in ("label", "texture")]

    assert label.findtext("label") == "$INFO[ListItem.Label]"
    assert [i for i in infos if "Label2" in i or "ListItem.Art" in i] == []
    assert (_rect(line).left, _rect(line).width) == (0, ROW_WIDTH)
    assert _rect(line).top >= _rect(label).top + _rect(label).height


@pytest.mark.parametrize("state", ["focus", "cursor"])
@pytest.mark.parametrize("x", [_EDGE, ROW_WIDTH // 2], ids=["edge", "middle"])
def test_heading_row_under_the_cursor_looks_like_an_album_row_under_it(state: str, x: int) -> None:
    """The cursor on a heading shows the focus bar, or the lighter row and strip (T178).

    The cursor rests on headings since they fold their group, so it shows there as on an album.

    Args:
        state: How the row is drawn: the list focused or not.
        x: The pixel's distance from the row's left edge.
    """
    assert _row_pixel("albums", state, x, "heading") == _row_pixel("albums", state, x, "user")


def test_heading_row_under_the_focused_cursor_shows_the_accent_bar() -> None:
    """The focus bar on a heading is the accent colour (hand-written), not the list background."""
    assert _row_pixel("albums", "focus", ROW_WIDTH // 2, "heading") == (0x12, 0xB2, 0xE7)


@pytest.mark.parametrize(
    ("state", "unselected"),
    [("row-selected", "row"), ("focus-selected", "focus"), ("cursor-selected", "cursor")],
)
@pytest.mark.parametrize("x", [_EDGE, ROW_WIDTH // 2], ids=["edge", "middle"])
def test_heading_row_never_shows_the_selection_tint(state: str, unselected: str, x: int) -> None:
    """A heading is never selected; were it, it would look unselected.

    Args:
        state: A selected row state.
        unselected: The same state unselected.
        x: The pixel's distance from the row's left edge.
    """
    heading = _row_pixel("albums", state, x, "heading")

    assert heading == _row_pixel("albums", unselected, x, "heading")


@pytest.mark.parametrize("x", [_EDGE, ROW_WIDTH // 2], ids=["edge", "middle"])
def test_heading_row_without_the_cursor_shows_no_bar(x: int) -> None:
    """Off the cursor, the list background shows through a heading.

    Args:
        x: The pixel's distance from the row's left edge.
    """
    assert _row_pixel("albums", "row", x, "heading") == (0x23, 0x28, 0x30)


def test_heading_separator_and_text_stand_out_from_the_list_background() -> None:
    """The line and the text each differ from the background by at least :data:`_CONTRAST`."""
    label = _heading_label("row")
    (line,) = [c for c in _heading_row("row") if c.get("type") == "image" and _rect(c).height == 2]
    under = _under_list("albums")
    drawn_line = _row_pixel("albums", "row", ROW_WIDTH // 2, "heading", _rect(line).top)

    assert _difference(drawn_line, under) >= _CONTRAST
    assert _difference(_argb(label.findtext("textcolor", ""))[1], under) >= _CONTRAST


@pytest.mark.parametrize("state", ["focus", "cursor"])
def test_heading_text_on_the_cursor_keeps_half_the_contrast_of_a_user_album_name(
    state: str,
) -> None:
    """On the focus bar or the lighter cursor row, a heading's text stays readable (T178).

    Its lightness differs from the bar's by at least half as much as a user album's name does.

    Args:
        state: How the row is drawn.
    """
    label = _heading_label(state)
    bar = _luminance(_row_pixel("albums", state, _rect(label).left + 10, "heading"))
    heading = _luminance(_argb(label.findtext("textcolor", ""))[1])
    user = _luminance(_title_colour(state, "user"))

    assert abs(heading - bar) * 2 >= abs(user - bar)


def _chevrons(state: str, kind: str) -> list[ET.Element]:
    """Give the chevron images a row shows (textures ``chevron_*.png``).

    Args:
        state: A key of :data:`_ROW_STATES`.
        kind: A row kind of :data:`_KINDS`.

    Returns:
        The image controls, in document order.
    """
    layout, focused, selected = _ROW_STATES[state]
    shown = _shown(_layout(layout), _row_infobools(kind, focused, selected))
    return [c for c in shown if c.findtext("texture", "").startswith("chevron_")]


@pytest.mark.parametrize("state", list(_ROW_STATES))
@pytest.mark.parametrize(
    ("kind", "textures"),
    [
        ("heading", ["chevron_down.png"]),
        ("heading-folded", ["chevron_forward.png"]),
        ("heading-empty", []),
        ("user", []),
        ("system", []),
    ],
)
def test_a_heading_over_albums_shows_a_chevron_down_unfolded_and_forward_folded(
    state: str, kind: str, textures: list[str]
) -> None:
    """One chevron on a foldable heading, by ``collapsed``; none without albums or on an album.

    Args:
        state: How the row is drawn.
        kind: The row's kind.
        textures: The chevron images expected.
    """
    assert [c.findtext("texture") for c in _chevrons(state, kind)] == textures


@pytest.mark.parametrize("state", ["row", "focus", "cursor"])
@pytest.mark.parametrize("kind", ["heading", "heading-folded"])
def test_chevron_is_tinted_the_heading_text_colour(state: str, kind: str) -> None:
    """Grey like the heading's text off the cursor, white like it on the cursor.

    Args:
        state: How the row is drawn.
        kind: The heading's kind.
    """
    (chevron,) = _chevrons(state, kind)
    texture = chevron.find("texture")
    assert texture is not None

    assert texture.get("colordiffuse") == _heading_label(state, kind).findtext("textcolor")


@pytest.mark.parametrize("state", ["row", "focus"])
@pytest.mark.parametrize("kind", ["heading", "heading-folded"])
def test_chevron_sits_square_at_the_right_end_of_the_heading_row_centred_on_its_text(
    state: str, kind: str
) -> None:
    """The chevron is as far from the row's right edge as the text from its left edge.

    It is square, shown whole (``keep``), centred on the text's line, right of the text's box.

    Args:
        state: How the row is drawn.
        kind: The heading's kind.
    """
    (chevron,) = _chevrons(state, kind)
    rect, label = _rect(chevron), _rect(_heading_label(state, kind))

    assert (rect.width, chevron.findtext("aspectratio")) == (rect.height, "keep")
    assert ROW_WIDTH - (rect.left + rect.width) == label.left
    assert rect.top * 2 + rect.height == label.top * 2 + label.height
    assert label.left + label.width <= rect.left


def _title_colour(state: str, kind: str) -> _Colour:
    """Give the colour an album's name is drawn in.

    Args:
        state: A key of :data:`_ROW_STATES`.
        kind: ``user`` or ``system``.

    Returns:
        The label's ``selectedcolor`` on a selected row if it has one, else its ``textcolor``.
    """
    layout, _, selected = _ROW_STATES[state]
    label = _album_label(_layout(layout), "ListItem.Label", kind)
    colour = label.findtext("selectedcolor", "") if selected else ""
    return _argb(colour or label.findtext("textcolor", ""))[1]


def test_system_album_name_is_greyer_than_a_user_album_name() -> None:
    """On a row without the cursor, a system album's name is darker than a user album's.

    By at least :data:`_CONTRAST`; so system albums, which cannot be edited or deleted, look
    disabled.
    """
    system, user = _title_colour("row", "system"), _title_colour("row", "user")

    assert _luminance(system) < _luminance(user)
    assert _difference(system, user) >= _CONTRAST


@pytest.mark.parametrize("state", ["focus", "cursor", "focus-selected", "cursor-selected"])
def test_system_album_name_under_the_cursor_has_a_user_album_names_colour(state: str) -> None:
    """On the cursor's row, the list focused or not, a system album's name is as a user album's.

    The grey of the other rows is not used there (user decision, T177).

    Args:
        state: How the row is drawn.
    """
    assert _title_colour(state, "system") == _title_colour(state, "user")


@pytest.mark.parametrize("state", ["row", "focus", "cursor"])
def test_system_album_name_keeps_half_the_contrast_of_a_user_album_name(state: str) -> None:
    """On the bar it is drawn on, the greyer name stays readable.

    Its lightness differs from the bar's by at least half as much as a user album's name does.

    Args:
        state: How the row is drawn.
    """
    layout = _ROW_STATES[state].layout
    title = _rect(_album_label(_layout(layout), "ListItem.Label", "system"))
    bar = _luminance(_row_pixel("albums", state, title.left + title.width // 2, "system"))
    system, user = _title_colour(state, "system"), _title_colour(state, "user")

    assert abs(_luminance(system) - bar) * 2 >= abs(_luminance(user) - bar)


@pytest.mark.parametrize("kind", ["user", "system"])
def test_selected_album_name_turns_the_accent_colour(kind: str) -> None:
    """A selected row's name is drawn in the accent colour, a system album's too.

    Args:
        kind: The album's kind.
    """
    assert _title_colour("row-selected", kind) == (0x12, 0xB2, 0xE7)


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_system_and_user_album_names_are_laid_out_alike(layout: str) -> None:
    """Both names sit in the same box, font and alignment; the focused one scrolls in both.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    tags = ("left", "top", "width", "height", "font", "aligny", "scroll", "selectedcolor")
    system, user = (_album_label(element, "ListItem.Label", k) for k in ("system", "user"))

    assert [system.findtext(tag) for tag in tags] == [user.findtext(tag) for tag in tags]
    assert user.findtext("scroll") == {"itemlayout": None, "focusedlayout": "true"}[layout]


_HINT = "Press Space or 0 to select or deselect albums."


def _hint() -> ET.Element:
    """Find the album list window's label that shows the selection hint.

    Returns:
        The label control.
    """
    (label,) = [
        c
        for c in _albums_window().iter("control")
        if c.get("type") == "label"
        and _ADDON_LABEL.match(c.findtext("label", default=""))
        and _shown_label(c) == _HINT
    ]
    return label


def _list_panel() -> _Rect:
    """Give the rectangle of the lighter panel the album list lies on.

    Returns:
        The last opaque image of the window holding the list.
    """
    controls = _top_level("albums")
    (shown,) = [c for c in controls if c.get("id") == str(common.ALBUMS_LIST)]
    return [
        _rect(c)
        for c in controls
        if c.get("type") == "image" and _alpha(c) == 255 and _rect(c).holds(_rect(shown))
    ][-1]


def test_hint_is_outside_the_list_so_it_never_scrolls() -> None:
    """The hint is a control of the window, not of the list's rows."""
    (album_list,) = _controls_with_id(common.ALBUMS_LIST)

    assert _hint() not in list(album_list.iter("control"))


def test_hint_lies_on_the_list_panel_below_the_list() -> None:
    """The hint is inside the list's lighter panel and starts below the list's bottom edge."""
    hint, (album_list,) = _rect(_hint()), _controls_with_id(common.ALBUMS_LIST)

    assert _list_panel().holds(hint)
    assert hint.top >= _rect(album_list).top + _rect(album_list).height


def test_hint_text_stands_out_from_the_list_panel() -> None:
    """The hint's colour differs from the panel under it by at least :data:`_CONTRAST`."""
    colour = _argb(_hint().findtext("textcolor", ""))[1]

    assert _difference(colour, _under_list("albums")) >= _CONTRAST


def _hint_icon() -> ET.Element:
    """Find the album list window's one icon of its own: an image of a file other than white.png.

    List item art (``$INFO[...]``) and the headings' chevrons (``chevron_*.png``, T178) are not
    counted; the icon is searched in the whole window, list layouts included.

    Returns:
        The image control.
    """
    (icon,) = [
        c
        for c in _albums_window().iter("control")
        if c.get("type") == "image"
        and c.findtext("texture", "") not in ("white.png", "")
        and "$INFO[" not in c.findtext("texture", "")
        and not c.findtext("texture", "").startswith("chevron_")
    ]
    return icon


def test_hint_icon_lies_left_of_the_hint_text_without_overlapping_it() -> None:
    """The lightbulb comes first in the hint's row, and the text starts after it (T177)."""
    icon, hint = _rect(_hint_icon()), _rect(_hint())

    assert _right(icon) <= hint.left
    assert not _overlap(icon, hint)


def test_hint_icon_is_centred_in_the_hint_row() -> None:
    """The icon lies inside the hint's row, as far from its top as from its bottom."""
    icon, hint = _rect(_hint_icon()), _rect(_hint())

    assert hint.top <= icon.top and icon.top + icon.height <= hint.top + hint.height
    assert icon.top * 2 + icon.height == hint.top * 2 + hint.height


def test_hint_icon_lies_on_the_list_panel_below_the_list() -> None:
    """The icon is inside the list's lighter panel, under the list's bottom edge, as the hint."""
    icon, (album_list,) = _rect(_hint_icon()), _controls_with_id(common.ALBUMS_LIST)

    assert _list_panel().holds(icon)
    assert icon.top >= _rect(album_list).top + _rect(album_list).height


def test_hint_icon_is_tinted_the_hint_text_colour() -> None:
    """The white icon is drawn in the hint's text colour, alpha included."""
    texture = _hint_icon().find("texture")
    assert texture is not None

    assert _argb(texture.get("colordiffuse", "FFFFFFFF")) == _argb(
        _hint().findtext("textcolor", "")
    )


def test_hint_icon_is_outside_the_list_so_it_never_scrolls() -> None:
    """The icon is a control of the window, not of the list's rows."""
    (album_list,) = _controls_with_id(common.ALBUMS_LIST)

    assert _hint_icon() not in list(album_list.iter("control"))


# The list's scroll bar (T183, Tier 2 2026-11-23): the user saw no scroll bar on a long list.
_SLIDER_TEXTURES = ("texturesliderbackground", "texturesliderbar", "texturesliderbarfocus")
_NIB_TEXTURES = ("textureslidernib", "textureslidernibfocus")


def _scrollbar() -> ET.Element:
    """Find the album list window's one scroll bar control.

    Returns:
        The ``<control type="scrollbar">`` element.
    """
    found = [c for c in _albums_window().iter("control") if c.get("type") == "scrollbar"]
    assert len(found) == 1, f"{len(found)} scroll bars in the album list window"
    return found[0]


def _button_group() -> ET.Element:
    """Find the album list window's grouplist holding the buttons.

    Returns:
        The grouplist control.
    """
    (group,) = [
        c
        for c in _albums_window().iter("control")
        if c.get("type") == "grouplist" and str(common.ALBUMS_NEW) in [b.get("id") for b in c]
    ]
    return group


def test_album_list_scroll_bar_is_the_lists_vertical_page_control() -> None:
    """The window has one vertical scroll bar, and the list names it as its ``pagecontrol``.

    Unlinked, Kodi never gives the bar the list's item count and offset: it neither moves nor
    shows when the list overflows.
    """
    (album_list,) = _controls_with_id(common.ALBUMS_LIST)
    scrollbar = _scrollbar()

    assert scrollbar.get("id") == str(common.ALBUMS_SCROLLBAR)
    assert scrollbar.findtext("orientation") == "vertical"
    assert album_list.findtext("pagecontrol") == str(common.ALBUMS_SCROLLBAR)


def test_album_list_scroll_bar_hides_while_every_row_fits() -> None:
    """``showonepage`` is false, so the bar shows only when the list has more rows than a page.

    Kodi hides the bar then (``GUIScrollBarControl::IsVisible``: item count <= page size and not
    ``showonepage``); the factory default is true, which would show it over a short list too.
    """
    assert _scrollbar().findtext("showonepage") == "false"


def test_album_list_scroll_bar_runs_along_the_list_between_it_and_the_buttons() -> None:
    """The bar spans the list's height, right of the list and left of the buttons, on the panel.

    No overlap: over the list it would hide the rows' right ends (the count, the chevrons), over
    the buttons it would cover them.
    """
    (album_list,) = _controls_with_id(common.ALBUMS_LIST)
    shown, bar, group = _rect(album_list), _rect(_scrollbar()), _rect(_button_group())
    controls = _top_level("albums")
    panel = [
        _rect(c)
        for c in controls
        if c.get("type") == "image"
        and _alpha(c) == 255
        and _rect(c).holds(shown)
        and _rect(c).holds(group)
    ][-1]

    assert (bar.top, bar.height) == (shown.top, shown.height)
    assert _right(shown) <= bar.left and _right(bar) <= group.left
    assert panel.holds(bar)


def test_album_list_keys_never_move_the_focus_to_the_scroll_bar() -> None:
    """No arrow of any other control leads to the bar: the keyboard never lands on it."""
    leading = [
        (c.get("id"), move)
        for c in _albums_window().iter("control")
        if c.get("type") != "scrollbar"
        for move in _MOVES
        for entry in c.findall(move)
        if entry.text == str(common.ALBUMS_SCROLLBAR)
    ]

    assert leading == []


def test_album_list_scroll_bar_leads_left_to_the_list_and_right_to_the_buttons() -> None:
    """After a mouse click on the bar, left goes back to the list and right to the buttons."""
    scrollbar, group = _scrollbar(), _button_group()

    assert scrollbar.findtext("onleft") == str(common.ALBUMS_LIST)
    assert scrollbar.findtext("onright") == group.get("id")


def test_album_list_scroll_bar_draws_only_the_add_ons_textures_and_no_nib() -> None:
    """The track and bar are set to textures in ../media; the nib textures are set empty.

    Unset, a texture falls back to the user's skin's scroll bar default, a texture the add-on does
    not ship (Estuary's nib textures are empty, another skin's may not be).
    """
    scrollbar = _scrollbar()

    for tag in _SLIDER_TEXTURES:
        assert (MEDIA / scrollbar.findtext(tag, "")).is_file(), tag
    for tag in _NIB_TEXTURES:
        assert scrollbar.find(tag) is not None and not scrollbar.findtext(tag), tag


# --- the standard album manager window (T090, album-manager-ui.md §3) ------------------------

STANDARD_XML = SKIN_1080I / "script-picturelib-standard.xml"


def _standard_controls(control_id: int) -> list[ET.Element]:
    """Find the standard album manager's controls with an ID.

    Args:
        control_id: The control ID.

    Returns:
        The ``<control>`` elements with that ID, in document order.
    """
    root = ET.parse(STANDARD_XML).getroot()
    return [c for c in root.iter("control") if c.get("id") == str(control_id)]


@pytest.mark.parametrize(
    ("control_id", "kind"),
    [
        (common.STANDARD_NAME, "button"),
        (common.STANDARD_POSTER, "image"),
        (common.STANDARD_POSTER_CHANGE, "button"),
        (common.STANDARD_FOLDERS_TAB, "radiobutton"),
        (common.STANDARD_ALBUMS_TAB, "radiobutton"),
        (common.STANDARD_PATH, "fadelabel"),
        (common.STANDARD_ADD, "button"),
        (common.STANDARD_REMOVE, "button"),
        (common.STANDARD_OK, "button"),
        (common.STANDARD_CANCEL, "button"),
        (common.STANDARD_MEMBERS, "list"),
        (common.STANDARD_SOURCE, "list"),
    ],
    ids=[
        "name",
        "poster",
        "poster-change",
        "folders-tab",
        "albums-tab",
        "path",
        "add",
        "remove",
        "ok",
        "cancel",
        "members",
        "source",
    ],
)
def test_standard_manager_window_has_each_control_once_with_its_type(
    control_id: int, kind: str
) -> None:
    """Every control ID ``ui/standard_manager.py`` uses is in the XML once, with the right type.

    Args:
        control_id: The ``ui/common.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _standard_controls(control_id)] == [kind]


def test_standard_manager_window_starts_with_the_focus_on_the_source_panel() -> None:
    """``<defaultcontrol>`` is the source panel list."""
    root = ET.parse(STANDARD_XML).getroot()

    assert root.findtext("defaultcontrol") == str(common.STANDARD_SOURCE)


@pytest.mark.parametrize(
    ("control_id", "shown"),
    [
        (common.STANDARD_FOLDERS_TAB, "Folders/Files"),
        (common.STANDARD_ALBUMS_TAB, "Albums"),
        (common.STANDARD_REMOVE, "Delete"),
        (common.STANDARD_OK, "Save"),
        (common.STANDARD_CANCEL, "Cancel"),
    ],
    ids=["folders-tab", "albums-tab", "remove", "save", "cancel"],
)
def test_standard_manager_buttons_show_their_localized_labels(control_id: int, shown: str) -> None:
    """Each fixed button label is an addon string (constitution VII) with the expected text.

    The button that saves reads Save, no longer OK (user decision 2026-11-29, T225).

    Args:
        control_id: The button.
        shown: Its English label.
    """
    (button,) = _standard_controls(control_id)

    assert _shown_label(button) == shown


def test_standard_manager_save_button_is_the_smart_managers_save_string() -> None:
    """The standard manager's Save is the smart manager's Save string, so 저장 in Korean (T225)."""
    (button,) = _standard_controls(common.STANDARD_OK)

    assert button.findtext("label") == "$ADDON[script.picturelib 30346]"


def test_standard_manager_headings_are_localized() -> None:
    """The fixed headings of the album panel are addon strings, in layout order."""
    root = ET.parse(STANDARD_XML).getroot()
    headings = [
        _shown_label(c)
        for c in root.findall("./controls/control")
        if c.get("type") == "label" and c.get("id") is None
    ]

    assert headings == ["Album name", "Poster", "Members"]


@pytest.mark.parametrize("panel", [common.STANDARD_MEMBERS, common.STANDARD_SOURCE])
@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_standard_manager_items_show_icon_name_count_and_selection(panel: int, layout: str) -> None:
    """Both panels' item layouts show what the Python puts on each item, and selected items.

    Args:
        panel: The list.
        layout: The list's item layout element.
    """
    (control,) = _standard_controls(panel)
    (element,) = control.findall(layout)
    texts = " ".join(t.text or "" for t in element.iter() if t.tag in ("texture", "label"))
    visible = [v.text for v in element.iter("visible")]

    for info in ("ListItem.Art(icon)", "ListItem.Label", "ListItem.Label2"):
        assert f"$INFO[{info}]" in texts, info
    assert "ListItem.IsSelected" in visible


# A row of the manager's lists (T175): the count carries its unit, "1,000,000 items" at most
# (221 px in Estuary's font13, Noto Sans 30 px, measured with PIL), so the name stops before it;
# without a count (a picture) a second name label, as wide as the row allows, shows instead.
_WIDEST_COUNT = 221
_STANDARD_LISTS = ["standard-members", "standard-source"]
_LABEL2_EMPTY = "String.IsEmpty(ListItem.Label2)"


def _name_labels(layout: ET.Element) -> list[ET.Element]:
    """Find the label controls of a row that show the item's name.

    Args:
        layout: The item layout.

    Returns:
        The labels showing ``$INFO[ListItem.Label]``, in document order.
    """
    return [c for c in layout.iter("control") if c.findtext("label") == "$INFO[ListItem.Label]"]


def _shown_name(layout: ET.Element, label2_empty: bool) -> list[_Rect]:
    """Give the name labels a row shows, by its ``Label2``.

    Args:
        layout: The item layout.
        label2_empty: Whether the item has no ``Label2`` (a picture, ``..``).

    Returns:
        The rectangles of the name labels visible then; a label without ``visible`` always is.
    """
    shown = []
    for name in _name_labels(layout):
        condition = name.findtext("visible")
        if condition is None or _evaluate(condition, {_LABEL2_EMPTY: label2_empty}):
            shown.append(_rect(name))
    return shown


@pytest.mark.parametrize("listed", _STANDARD_LISTS)
@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_standard_manager_row_shows_one_name_with_a_count_and_another_without(
    layout: str, listed: str
) -> None:
    """Exactly one name label shows, with or without a count, and not the same one (T175).

    Args:
        layout: The list's item layout element.
        listed: The list.
    """
    element = _list_layout(listed, layout)
    shown = {empty: _shown_name(element, empty) for empty in (True, False)}

    assert [len(shown[True]), len(shown[False])] == [1, 1]
    assert shown[True] != shown[False]


@pytest.mark.parametrize("listed", _STANDARD_LISTS)
@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_standard_manager_name_beside_a_count_ends_before_the_count(
    layout: str, listed: str
) -> None:
    """With a count, the name shown stops before the count label starts (T175).

    Args:
        layout: The list's item layout element.
        listed: The list.
    """
    element = _list_layout(listed, layout)
    count = _rect(_row_label(element, "ListItem.Label2"))

    assert [_right(name) <= count.left for name in _shown_name(element, False)] == [True]


@pytest.mark.parametrize("listed", _STANDARD_LISTS)
@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_standard_manager_name_without_a_count_ends_where_the_count_ends(
    layout: str, listed: str
) -> None:
    """Without a count, the name shown takes the count's room too: a file name shows longer.

    Args:
        layout: The list's item layout element.
        listed: The list.
    """
    element = _list_layout(listed, layout)
    count = _rect(_row_label(element, "ListItem.Label2"))

    assert [_right(name) for name in _shown_name(element, True)] == [_right(count)]


@pytest.mark.parametrize("listed", _STANDARD_LISTS)
@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_standard_manager_count_fits_a_million_items_right_aligned(
    layout: str, listed: str
) -> None:
    """The count label holds "1,000,000 items" and ends at the same place whatever its length.

    Args:
        layout: The list's item layout element.
        listed: The list.
    """
    count = _row_label(_list_layout(listed, layout), "ListItem.Label2")

    assert (count.findtext("align"), _rect(count).width >= _WIDEST_COUNT) == ("right", True)


@pytest.mark.parametrize("listed", _STANDARD_LISTS)
@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_standard_manager_name_labels_look_alike(layout: str, listed: str) -> None:
    """Both name labels have the same font, colour, vertical place and (focused) scrolling.

    Args:
        layout: The list's item layout element.
        listed: The list.
    """
    tags = ("font", "textcolor", "aligny", "scroll", "top", "height", "left")
    looks = {
        tuple(name.findtext(tag) for tag in tags)
        for name in _name_labels(_list_layout(listed, layout))
    }

    assert len(looks) == 1


@pytest.mark.parametrize("listed", _STANDARD_LISTS)
@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_no_control_of_a_standard_manager_row_extends_beyond_the_row(
    layout: str, listed: str
) -> None:
    """Every control of a row lies inside it, so rows never draw over each other.

    Args:
        layout: The list's item layout element.
        listed: The list.
    """
    element = _list_layout(listed, layout)
    row = _Rect(0, 0, int(element.get("width", "0")), int(element.get("height", "0")))

    assert [_rect(c) for c in element.iter("control") if not row.holds(_rect(c))] == []


# The manager's layout (Tier 2, 2026-11-19): the source panel on the left, the add button in the
# middle pointing right, the album panel (members) on the right with its ``Delete`` button under it.
PANEL = (0, 0, 1600, 900)
_FOCUSABLE = ("button", "radiobutton", "list")
_MOVES = ("onleft", "onright", "onup", "ondown")


def _standard_root() -> ET.Element:
    """Parse the standard album manager window XML.

    Returns:
        The root ``<window>`` element.
    """
    return ET.parse(STANDARD_XML).getroot()


def _standard_rect(control_id: int) -> _Rect:
    """Give the rectangle of the standard album manager's control with an ID.

    Args:
        control_id: The control ID.

    Returns:
        Its rectangle.
    """
    (control,) = _standard_controls(control_id)
    return _rect(control)


def _heading(shown: str) -> ET.Element:
    """Find the manager's fixed heading showing a text.

    Args:
        shown: Its English text, such as "Members".

    Returns:
        The label control.
    """
    (label,) = [
        c
        for c in _standard_root().findall("./controls/control")
        if c.get("type") == "label" and c.get("id") is None and _shown_label(c) == shown
    ]
    return label


def _members_heading() -> _Rect:
    """Give the rectangle of the album panel's heading, the label showing "Members".

    Returns:
        Its rectangle.
    """
    return _rect(_heading("Members"))


def _right(rect: _Rect) -> int:
    """Give the x just right of a rectangle.

    Args:
        rect: The rectangle.

    Returns:
        Its left plus its width.
    """
    return rect.left + rect.width


def _focusable() -> dict[int, ET.Element]:
    """Give the manager's controls that can take the focus.

    Returns:
        The buttons, radio buttons and lists, by ID.
    """
    return {
        int(c.get("id", "")): c
        for c in _standard_root().iter("control")
        if c.get("id") and c.get("type") in _FOCUSABLE
    }


# The one condition form a move may carry (T177): a window property compared with a value.
_WINDOW_PROPERTY_IS = re.compile(r"String\.IsEqual\(Window\.Property\(([^(),]+)\),([^(),]*)\)$")


def _property_condition(condition: str, properties: Mapping[str, str]) -> bool:
    """Evaluate a move's condition: only ``String.IsEqual(Window.Property(NAME),VALUE)``.

    Kodi's window properties ignore the case of their names (an ``icompare`` map) and
    ``String.IsEqual`` compares without case; a property that is not set is empty.

    Args:
        condition: The ``condition`` attribute.
        properties: The window's properties by name.

    Returns:
        Whether the condition holds.

    Raises:
        AssertionError: For any other condition form, so that no move passes unevaluated.
    """
    match = _WINDOW_PROPERTY_IS.match(condition)
    if match is None:
        raise AssertionError(f"move condition not covered: {condition}")
    name, value = match.groups()
    shown = {key.lower(): text for key, text in properties.items()}.get(name.lower(), "")
    return shown.lower() == value.lower()


def _navigation(control: ET.Element, move: str, properties: Mapping[str, str]) -> int | None:
    """Resolve one move of a control as Kodi does (``CGUIAction::GetNavigation``, 20.5 and 21.3).

    Each ``<move>`` element is an entry (``CGUIControlFactory::GetActions``); the first one, in
    document order, whose text is a control ID and whose condition is absent or holds wins.

    Args:
        control: The control.
        move: ``onleft``, ``onright``, ``onup`` or ``ondown``.
        properties: The window's properties by name.

    Returns:
        The control the focus moves to; ``None`` if no entry applies.
    """
    entries = [
        (
            entry.text or "",
            entry.get("condition") is None
            or _property_condition(entry.get("condition", ""), properties),
        )
        for entry in control.findall(move)
    ]
    return next((int(text) for text, holds in entries if holds and text.isdigit()), None)


def _move(control_id: int, move: str, properties: Mapping[str, str] | None = None) -> int | None:
    """Follow one move of the remote's arrows from a control.

    Args:
        control_id: The focused control.
        move: ``onleft``, ``onright``, ``onup`` or ``ondown``.
        properties: The window's properties by name; none set if omitted.

    Returns:
        The control the focus moves to; ``None`` if the control sets no such move.
    """
    return _navigation(_focusable()[control_id], move, properties or {})


def test_navigation_takes_the_first_entry_in_document_order_whose_condition_holds() -> None:
    """A conditional entry wins only if it comes first and holds; text that is no ID is skipped."""
    control = ET.fromstring(
        "<control>"
        '<onleft condition="String.IsEqual(Window.Property(Tab),A)">2</onleft><onleft>1</onleft>'
        '<onup>1</onup><onup condition="String.IsEqual(Window.Property(tab),a)">2</onup>'
        "<ondown>SetFocus(3)</ondown><ondown>4</ondown>"
        "</control>"
    )

    assert [_navigation(control, "onleft", p) for p in ({"tab": "a"}, {"tab": "b"}, {})] == [
        2,
        1,
        1,
    ]
    assert _navigation(control, "onup", {"tab": "a"}) == 1
    assert _navigation(control, "ondown", {}) == 4
    assert _navigation(control, "onright", {}) is None


def test_navigation_refuses_a_condition_it_does_not_cover() -> None:
    """Any other condition form fails the test instead of passing unevaluated."""
    control = ET.fromstring(
        '<control><onleft condition="Control.HasFocus(31)">2</onleft><onleft>1</onleft></control>'
    )

    with pytest.raises(AssertionError, match="not covered"):
        _navigation(control, "onleft", {})


def _overlap(first: _Rect, second: _Rect) -> bool:
    """Tell whether two rectangles share any pixel.

    Args:
        first: A rectangle.
        second: Another rectangle.

    Returns:
        Whether they overlap.
    """
    return (
        first.left < second.left + second.width
        and second.left < first.left + first.width
        and first.top < second.top + second.height
        and second.top < first.top + first.height
    )


def test_standard_manager_controls_lie_inside_the_panel() -> None:
    """Every control but the dimmed screen lies inside the 1600 x 900 panel."""
    controls = _standard_root().findall("./controls/control")[1:]

    assert [
        c.get("id") or c.findtext("description")
        for c in controls
        if not _Rect(*PANEL).holds(_rect(c))
    ] == []


def test_standard_manager_controls_that_take_the_focus_do_not_overlap() -> None:
    """No two buttons, radio buttons or lists share a pixel; they are the ones the Python uses."""
    rects = {control_id: _rect(c) for control_id, c in _focusable().items()}
    used = [
        common.STANDARD_NAME,
        common.STANDARD_POSTER_CHANGE,
        common.STANDARD_FOLDERS_TAB,
        common.STANDARD_ALBUMS_TAB,
        common.STANDARD_ADD,
        common.STANDARD_REMOVE,
        common.STANDARD_OK,
        common.STANDARD_CANCEL,
        common.STANDARD_MEMBERS,
        common.STANDARD_SOURCE,
    ]

    overlapping = [(a, b) for a in rects for b in rects if a < b and _overlap(rects[a], rects[b])]
    assert (sorted(rects), overlapping) == (sorted(used), [])


def test_standard_manager_moves_lead_to_controls_that_take_the_focus() -> None:
    """Every ``onleft``, ``onright``, ``onup`` and ``ondown`` names a focusable control."""
    focusable = _focusable()
    targets = {(i, m): _move(i, m) for i in focusable for m in _MOVES}

    assert [
        key for key, target in targets.items() if target is not None and target not in focusable
    ] == []


@pytest.mark.parametrize("move", _MOVES)
def test_standard_manager_moves_go_the_way_of_the_arrow_pressed(move: str) -> None:
    """Each move leads to a control whose centre lies that way: right is right, up is up.

    Args:
        move: The move.
    """
    axis, sign = {"onleft": (0, -1), "onright": (0, 1), "onup": (1, -1), "ondown": (1, 1)}[move]

    def centre(control_id: int) -> float:
        """Give a control's centre along the move's axis.

        Args:
            control_id: The control.

        Returns:
            The centre's x for left and right, y for up and down.
        """
        rect = _standard_rect(control_id)
        return (rect.left + rect.width / 2, rect.top + rect.height / 2)[axis]

    moves = [(i, _move(i, move)) for i in _focusable()]
    wrong = [(i, t) for i, t in moves if t is not None and (centre(t) - centre(i)) * sign <= 0]
    assert (len([t for _, t in moves if t is not None]) > 0, wrong) == (True, [])


def _gap_that_way(start: _Rect, other: _Rect, move: str) -> int | None:
    """Measure how far a rectangle lies straight above or below another, sharing columns.

    Args:
        start: The rectangle moved from.
        other: Another rectangle.
        move: ``onup`` or ``ondown``.

    Returns:
        The vertical gap between them; ``None`` if ``other`` shares no column with ``start`` or
        does not lie wholly that way.
    """
    if not (start.left < _right(other) and other.left < _right(start)):
        return None
    if move == "onup":
        gap = start.top - (other.top + other.height)
    else:
        gap = other.top - (start.top + start.height)
    return gap if gap >= 0 else None


@pytest.mark.parametrize("move", ["onup", "ondown"])
def test_standard_manager_up_and_down_go_to_the_nearest_control_straight_that_way(
    move: str,
) -> None:
    """Up and down, where set, go to the nearest control straight above or below, if any.

    ``Delete`` sits right above ``Cancel``, so down from it is ``Cancel``, and up from ``OK`` is
    the members list (T175).

    Args:
        move: The move.
    """
    rects = {i: _rect(c) for i, c in _focusable().items()}
    wrong = []
    for i, rect in rects.items():
        gaps = {j: _gap_that_way(rect, other, move) for j, other in rects.items() if j != i}
        that_way = {j: gap for j, gap in gaps.items() if gap is not None}
        target = _move(i, move)
        if target is None or not that_way:
            continue
        if that_way.get(target) != min(that_way.values()):
            wrong.append((i, target))

    assert wrong == []


def test_standard_manager_every_control_is_reachable_from_the_start() -> None:
    """From the source list, where the focus starts, the arrows reach every focusable control."""
    reached, todo = set(), [common.STANDARD_SOURCE]
    while todo:
        control_id = todo.pop()
        reached.add(control_id)
        todo += [
            t for t in (_move(control_id, m) for m in _MOVES) if t is not None and t not in reached
        ]

    assert sorted(set(_focusable()) - reached) == []


@pytest.mark.parametrize(
    ("start", "moves", "end"),
    [
        (common.STANDARD_SOURCE, ["onright"], common.STANDARD_ADD),
        (common.STANDARD_ADD, ["onright"], common.STANDARD_MEMBERS),
        (common.STANDARD_MEMBERS, ["onleft", "onleft"], common.STANDARD_SOURCE),
        (common.STANDARD_NAME, ["onright"], common.STANDARD_POSTER_CHANGE),
        (common.STANDARD_POSTER_CHANGE, ["onleft"], common.STANDARD_NAME),
        (common.STANDARD_NAME, ["ondown", "ondown"], common.STANDARD_SOURCE),
        (common.STANDARD_SOURCE, ["onup", "onup"], common.STANDARD_NAME),
        (common.STANDARD_FOLDERS_TAB, ["onright"], common.STANDARD_ALBUMS_TAB),
        (common.STANDARD_MEMBERS, ["ondown"], common.STANDARD_REMOVE),
        (common.STANDARD_REMOVE, ["onup"], common.STANDARD_MEMBERS),
        (common.STANDARD_REMOVE, ["ondown"], common.STANDARD_CANCEL),
        (common.STANDARD_CANCEL, ["onup"], common.STANDARD_REMOVE),
        (common.STANDARD_OK, ["onup"], common.STANDARD_MEMBERS),
        (common.STANDARD_CANCEL, ["onleft"], common.STANDARD_OK),
        (common.STANDARD_ADD, ["onup"], common.STANDARD_NAME),
        (common.STANDARD_ADD, ["ondown"], common.STANDARD_OK),
        (common.STANDARD_SOURCE, ["onleft"], common.STANDARD_FOLDERS_TAB),
        (common.STANDARD_MEMBERS, ["onright"], common.STANDARD_REMOVE),
    ],
    ids=[
        "source-to-add",
        "add-to-members",
        "members-to-source",
        "name-to-poster",
        "poster-to-name",
        "name-to-tabs-to-source",
        "source-to-tabs-to-name",
        "folders-to-albums-tab",
        "members-to-remove",
        "remove-to-members",
        "remove-to-cancel",
        "cancel-to-remove",
        "ok-to-members",
        "cancel-to-ok",
        "add-up-to-name",
        "add-down-to-ok",
        "source-left-to-folders-tab",
        "members-right-to-remove",
    ],
)
def test_standard_manager_arrows_walk_the_layout(start: int, moves: list[str], end: int) -> None:
    """The remote's arrows move through the window as it is laid out, left to right.

    Args:
        start: The focused control.
        moves: The arrows pressed, in order.
        end: The control focused after them.
    """
    focus: int | None = start
    for move in moves:
        assert focus is not None
        focus = _move(focus, move)

    assert focus == end


@pytest.mark.parametrize("move", ["onleft", "onup"])
@pytest.mark.parametrize(
    ("tab", "target"),
    [
        (common.STANDARD_TAB_ALBUMS, common.STANDARD_ALBUMS_TAB),
        (common.STANDARD_TAB_FOLDERS, common.STANDARD_FOLDERS_TAB),
        ("", common.STANDARD_FOLDERS_TAB),
    ],
    ids=["albums", "folders", "unset"],
)
def test_left_and_up_from_the_source_list_go_to_the_active_tab(
    move: str, tab: str, target: int
) -> None:
    """← and ↑ on the source list focus the tab the Python's window property names (T177).

    Before the Python sets the property, they go to ``Folders/Files``, the tab the window opens on.

    Args:
        move: The move.
        tab: The value of the active tab property; empty for not set.
        target: The tab the focus must move to.
    """
    properties = {common.STANDARD_TAB_PROPERTY: tab} if tab else {}

    assert _move(common.STANDARD_SOURCE, move, properties) == target


def test_only_left_and_up_from_the_source_list_depend_on_the_active_tab() -> None:
    """Every other move of the window goes to the same control whichever tab is on."""
    tabs = [
        {common.STANDARD_TAB_PROPERTY: t}
        for t in (common.STANDARD_TAB_FOLDERS, common.STANDARD_TAB_ALBUMS)
    ]
    moves = {(i, m): [_move(i, m, p) for p in tabs] for i in _focusable() for m in _MOVES}

    assert sorted(key for key, (folders, albums) in moves.items() if folders != albums) == [
        (common.STANDARD_SOURCE, "onleft"),
        (common.STANDARD_SOURCE, "onup"),
    ]


def test_source_panel_lies_left_of_the_album_panel() -> None:
    """The tabs, the path and the source list all lie left of the album panel's controls."""
    source = [
        _standard_rect(i)
        for i in (common.STANDARD_FOLDERS_TAB, common.STANDARD_ALBUMS_TAB, common.STANDARD_PATH)
    ] + [_standard_rect(common.STANDARD_SOURCE)]
    album = [_members_heading()] + [
        _standard_rect(i) for i in (common.STANDARD_MEMBERS, common.STANDARD_REMOVE)
    ]

    assert max(r.left + r.width for r in source) < min(r.left for r in album)


def test_add_button_lies_between_the_source_list_and_the_album_list() -> None:
    """The add button, its arrow pointing right, sits between the source list and the members."""
    source, add = _standard_rect(common.STANDARD_SOURCE), _standard_rect(common.STANDARD_ADD)
    members = _standard_rect(common.STANDARD_MEMBERS)

    assert source.left + source.width <= add.left
    assert add.left + add.width <= members.left


def test_remove_button_lies_under_the_album_list() -> None:
    """``Delete`` is below the members list, within its width: it acts on the album panel."""
    members, remove = (
        _standard_rect(common.STANDARD_MEMBERS),
        _standard_rect(common.STANDARD_REMOVE),
    )

    assert members.top + members.height <= remove.top
    assert (
        members.left <= remove.left and remove.left + remove.width <= members.left + members.width
    )


def test_remove_button_ends_at_the_right_edge_of_the_album_list() -> None:
    """``Delete`` is aligned to the right of the members list it acts on (T175)."""
    members = _standard_rect(common.STANDARD_MEMBERS)

    assert _right(_standard_rect(common.STANDARD_REMOVE)) == _right(members)


def test_ok_and_cancel_sit_side_by_side_at_the_bottom() -> None:
    """``OK`` and ``Cancel`` share one row, ``OK`` first, under every other focusable control."""
    ok, cancel = _standard_rect(common.STANDARD_OK), _standard_rect(common.STANDARD_CANCEL)
    others = [
        _rect(c)
        for i, c in _focusable().items()
        if i not in (common.STANDARD_OK, common.STANDARD_CANCEL)
    ]

    assert (ok.top, ok.left + ok.width < cancel.left) == (cancel.top, True)
    assert max(r.top + r.height for r in others) <= ok.top


def _window_pixel(x: int, y: int, focus: int) -> _Colour:
    """Composite the manager's own images and button textures at one pixel, as Kodi draws them.

    Only ``white.png`` tinted with ``colordiffuse`` is drawn; pictures, icons and text are not.

    Args:
        x: The pixel's x in the window.
        y: The pixel's y in the window.
        focus: The focused control.

    Returns:
        The colour shown there.
    """
    root = _standard_root()
    infobools = {
        f"Control.HasFocus({c.get('id')})": c.get("id") == str(focus)
        for c in root.iter("control")
        if c.get("id")
    }
    shown: _Colour = (0, 0, 0)
    for control in root.findall("./controls/control"):
        rect, condition = _rect(control), control.findtext("visible")
        if not (rect.left <= x < rect.left + rect.width and rect.top <= y < rect.top + rect.height):
            continue
        if condition is not None and not _evaluate(condition, infobools):
            continue
        focused = control.get("id") == str(focus)
        tag = (
            "texture"
            if control.get("type") == "image"
            else ("texturenofocus", "texturefocus")[focused]
        )
        texture = control.find(tag)
        if texture is None or texture.text != "white.png":
            continue
        alpha, colour = _argb(texture.get("colordiffuse", "FFFFFFFF"))
        shown = cast(
            _Colour, tuple(round(c * alpha + s * (1 - alpha)) for c, s in zip(colour, shown))
        )
    return shown


def test_window_pixel_composites_the_panel_and_a_focused_button() -> None:
    """The heading bar, and the ``OK`` button's accent when focused (hand-read colours)."""
    ok = _standard_rect(common.STANDARD_OK)

    assert _window_pixel(5, 5, common.STANDARD_SOURCE) == (0x2A, 0x31, 0x3B)
    assert _window_pixel(ok.left + 5, ok.top + 5, common.STANDARD_OK) == (0x12, 0xB2, 0xE7)


def _luminance(colour: _Colour) -> int:
    """Measure how light a colour is.

    Args:
        colour: The colour.

    Returns:
        The sum of its channels.
    """
    return sum(colour)


def test_name_field_is_an_inset_darker_than_the_heading_bar() -> None:
    """The album name sits on a fill darker than the heading bar, like an input field."""
    name = _standard_rect(common.STANDARD_NAME)
    inside = _window_pixel(name.left + 5, name.top + name.height // 2, common.STANDARD_SOURCE)
    bar = _window_pixel(5, 5, common.STANDARD_SOURCE)

    assert _luminance(inside) < _luminance(bar)
    assert _difference(inside, bar) >= _CONTRAST


@pytest.mark.parametrize("offset", [1, 2], ids=["inner", "outer"])
def test_name_field_has_a_border_2_pixels_wide(offset: int) -> None:
    """The two pixels around the name field are a border that stands out from the fill.

    Args:
        offset: How far outside the field the pixel is.
    """
    name = _standard_rect(common.STANDARD_NAME)
    y = name.top + name.height // 2
    inside = _window_pixel(name.left + 5, y, common.STANDARD_SOURCE)
    bar = _window_pixel(5, 5, common.STANDARD_SOURCE)
    border = [
        _window_pixel(name.left - offset, y, common.STANDARD_SOURCE),
        _window_pixel(name.left + name.width - 1 + offset, y, common.STANDARD_SOURCE),
        _window_pixel(name.left + 5, name.top - offset, common.STANDARD_SOURCE),
        _window_pixel(name.left + 5, name.top + name.height - 1 + offset, common.STANDARD_SOURCE),
    ]

    assert [min(_difference(b, inside), _difference(b, bar)) >= _CONTRAST for b in border] == [
        True
    ] * 4


def test_name_field_border_shows_the_focus() -> None:
    """With the focus on the name, its border changes colour; the fill stays the input's fill."""
    name = _standard_rect(common.STANDARD_NAME)
    y = name.top + name.height // 2
    looks = [
        (_window_pixel(name.left - 1, y, focus), _window_pixel(name.left + 5, y, focus))
        for focus in (common.STANDARD_SOURCE, common.STANDARD_NAME)
    ]
    (border, inside), (focused_border, focused_inside) = looks

    assert _difference(border, focused_border) >= _CONTRAST
    assert _luminance(focused_inside) < _luminance(_window_pixel(5, 5, common.STANDARD_SOURCE))


def test_poster_image_lies_on_the_poster_button() -> None:
    """The poster is drawn over the button that changes it: inside it, after it, with no text."""
    controls = _standard_root().findall("./controls/control")
    ids = [c.get("id") for c in controls]
    (button,) = _standard_controls(common.STANDARD_POSTER_CHANGE)

    assert _standard_rect(common.STANDARD_POSTER_CHANGE).holds(
        _standard_rect(common.STANDARD_POSTER)
    )
    assert ids.index(str(common.STANDARD_POSTER_CHANGE)) < ids.index(str(common.STANDARD_POSTER))
    assert (button.findtext("label") or "") == ""


def test_poster_button_shows_the_focus_around_the_poster() -> None:
    """The button's margin around the poster changes colour when it has the focus."""
    button, poster = (
        _standard_rect(common.STANDARD_POSTER_CHANGE),
        _standard_rect(common.STANDARD_POSTER),
    )
    x, y = (button.left + poster.left) // 2, poster.top + poster.height // 2
    assert button.left < x < poster.left

    unfocused = _window_pixel(x, y, common.STANDARD_SOURCE)
    focused = _window_pixel(x, y, common.STANDARD_POSTER_CHANGE)

    assert _difference(unfocused, focused) >= _CONTRAST
    assert _difference(unfocused, _window_pixel(5, 5, common.STANDARD_SOURCE)) >= _CONTRAST


# The gap between a heading and the field it names, as between "Album name" and the name field:
# Estuary's font13 (Noto Sans, 30 px) draws "Album name" 181 px wide from the label's left, x=40,
# so it ends at 221, and the name field's border starts at 238 (measured with PIL, T175).
_HEADING_GAP = 17


def test_poster_button_ends_at_the_right_edge_of_the_content() -> None:
    """The poster sits at the right, its button ending where ``Cancel`` and the members end."""
    poster = _right(_standard_rect(common.STANDARD_POSTER_CHANGE))
    members = _right(_standard_rect(common.STANDARD_MEMBERS))

    assert [poster, members] == [_right(_standard_rect(common.STANDARD_CANCEL))] * 2


def test_poster_heading_is_right_aligned_the_heading_gap_left_of_the_poster() -> None:
    """The "Poster" text ends :data:`_HEADING_GAP` left of the poster button, in any language."""
    label = _heading("Poster")

    assert label.findtext("align") == "right"
    assert _right(_rect(label)) + _HEADING_GAP == _standard_rect(common.STANDARD_POSTER_CHANGE).left


def test_poster_heading_does_not_overlap_the_name_field() -> None:
    """The "Poster" label's box stays clear of the name field and its 2-pixel border."""
    name = _standard_rect(common.STANDARD_NAME)
    field = _Rect(name.left - 2, name.top - 2, name.width + 4, name.height + 4)

    assert not _overlap(_rect(_heading("Poster")), field)


def test_add_button_shows_the_arrow_icon_in_every_focus_state() -> None:
    """The add button has no text: the add-on's arrow icon is drawn over it, always visible."""
    controls = _standard_root().findall("./controls/control")
    (add,) = [c for c in controls if c.get("id") == str(common.STANDARD_ADD)]
    (arrow,) = [c for c in controls if c.findtext("texture") == "arrow_add.png"]

    assert _standard_rect(common.STANDARD_ADD).holds(_rect(arrow))
    assert controls.index(add) < controls.index(arrow)
    assert (arrow.find("visible"), add.findtext("label") or "") == (None, "")


# The path bar of the Folders/Files tab (T175): a dark inset behind the path, which is a fade label
# (a plain label stops scrolling after two loops: CGUILabelControl sets a scroll loop count of 2 in
# Kodi 20.5 and 21.3), one font size smaller than the other texts.


def _path_control() -> ET.Element:
    """Find the control showing the current path.

    Returns:
        The control.
    """
    (control,) = _standard_controls(common.STANDARD_PATH)
    return control


def _path_bar() -> ET.Element:
    """Find the path bar: the image drawn right before the path, under it.

    Returns:
        The image control.
    """
    ids = [c.get("id") for c in _standard_root().findall("./controls/control")]
    bar = _standard_root().findall("./controls/control")[ids.index(str(common.STANDARD_PATH)) - 1]
    assert bar.get("type") == "image", "no image is drawn right before the path"
    return bar


def test_path_bar_is_a_dark_inset_unlike_the_source_panel_around_it() -> None:
    """The bar is darker than the source panel and differs from a tab, a row and the cursor.

    It stands apart from a normal row (the panel's own colour), the unfocused tab face, the cursor
    row while the focus is elsewhere, and a selected row, each by at least :data:`_CONTRAST`.
    """
    bar = _rect(_path_bar())
    shown = _window_pixel(bar.left + 5, bar.top + bar.height // 2, common.STANDARD_SOURCE)
    tab = _standard_rect(common.STANDARD_FOLDERS_TAB)
    middle = _middle("standard-source")
    around = {
        "panel": _under_list("standard-source"),
        "row": _row_pixel("standard-source", "row", middle),
        "tab": _window_pixel(tab.left + 5, tab.top + 5, common.STANDARD_SOURCE),
        "cursor": _row_pixel("standard-source", "cursor", middle),
        "selected": _row_pixel("standard-source", "row-selected", middle),
    }

    assert _luminance(shown) < _luminance(around["panel"])
    assert [k for k, colour in around.items() if _difference(shown, colour) < _CONTRAST] == []


def test_path_lies_in_the_bar_with_as_much_room_left_as_right() -> None:
    """The path's text box lies inside the bar, the same padding on its left and its right."""
    bar, shown = _rect(_path_bar()), _rect(_path_control())

    assert bar.holds(shown)
    assert shown.left - bar.left == _right(bar) - _right(shown) > 0


def test_path_is_centred_on_the_bar_vertically() -> None:
    """The path's box spans the bar's height and its text is centred in it."""
    bar, control = _rect(_path_bar()), _path_control()

    assert (_rect(control).top, _rect(control).height) == (bar.top, bar.height)
    assert control.findtext("aligny") == "center"


def test_source_list_starts_below_the_path_bar() -> None:
    """The source list does not cover the bar."""
    bar = _rect(_path_bar())

    assert bar.top + bar.height <= _standard_rect(common.STANDARD_SOURCE).top


def test_path_scrolls_without_end_until_its_last_folder_shows() -> None:
    """A long path scrolls, stops with its end (the last folder) in view, pauses, and starts again.

    ``scrollout`` false stops the scroll when the end of the text reaches the right edge.
    """
    control = _path_control()
    pause = int(control.findtext("pauseatend", default="0"))

    assert (control.findtext("scroll"), control.findtext("scrollout"), pause > 0) == (
        "true",
        "false",
        True,
    )


def test_path_has_no_label_of_its_own() -> None:
    """The XML gives the fade label no text: it would cycle with the path the Python adds."""
    assert _path_control().find("label") is None


def test_path_shows_one_font_smaller_than_every_other_text() -> None:
    """The path uses font12; every other text of the window, the rows' too, uses font13."""
    fonts = [
        (c.get("id") or c.findtext("label"), c.findtext("font"))
        for c in _standard_root().iter("control")
        if c.find("font") is not None
    ]
    path_id = str(common.STANDARD_PATH)

    assert [f for c, f in fonts if c == path_id] == ["font12"]
    assert [(c, f) for c, f in fonts if c != path_id and f != "font13"] == []


def test_path_is_never_a_move_target() -> None:
    """No arrow leads to the path and it names no move: it can never take the focus."""
    moves = [m.text for c in _standard_root().iter("control") for m in c if m.tag in _MOVES]

    assert str(common.STANDARD_PATH) not in moves
    assert [m.tag for m in _path_control() if m.tag in _MOVES] == []


# The two lists' scroll bars (T184, Tier 2 2026-11-23): the user asked for one on each list, as
# the album list has (T183). Bars and lists by panel; the panels' backgrounds by description.
_STANDARD_BAR_IDS = ["source", "members"]
_STANDARD_BARS = [common.STANDARD_SOURCE_SCROLLBAR, common.STANDARD_MEMBERS_SCROLLBAR]
_STANDARD_SCROLLED = [
    (common.STANDARD_SOURCE, common.STANDARD_SOURCE_SCROLLBAR),
    (common.STANDARD_MEMBERS, common.STANDARD_MEMBERS_SCROLLBAR),
]
_STANDARD_BAR_PANELS = [
    (common.STANDARD_SOURCE, common.STANDARD_SOURCE_SCROLLBAR, "Source panel background"),
    (
        common.STANDARD_MEMBERS,
        common.STANDARD_MEMBERS_SCROLLBAR,
        "Album panel (members) background",
    ),
]


def _standard_scrollbar(bar_id: int) -> ET.Element:
    """Find the standard album manager's scroll bar with an ID.

    Args:
        bar_id: The bar's control ID.

    Returns:
        The one ``<control type="scrollbar">`` element with that ID.
    """
    found = [c for c in _standard_root().iter("control") if c.get("type") == "scrollbar"]
    with_id = [c for c in found if c.get("id") == str(bar_id)]
    assert len(with_id) == 1, f"{len(found)} scroll bars, {len(with_id)} with ID {bar_id}"
    return with_id[0]


def _panel_background(description: str) -> ET.Element:
    """Find the manager's image control with a description, such as a panel's background.

    Args:
        description: Its ``<description>`` text.

    Returns:
        The image control.
    """
    (image,) = [
        c
        for c in _standard_root().findall("./controls/control")
        if c.get("type") == "image" and c.findtext("description") == description
    ]
    return image


@pytest.mark.parametrize(("list_id", "bar_id"), _STANDARD_SCROLLED, ids=_STANDARD_BAR_IDS)
def test_standard_manager_list_names_its_vertical_scroll_bar_as_page_control(
    list_id: int, bar_id: int
) -> None:
    """Each list names its own vertical scroll bar as its ``pagecontrol`` (T184).

    Unlinked, Kodi never gives the bar the list's item count and offset: it neither moves nor
    shows when the list overflows.

    Args:
        list_id: The list.
        bar_id: Its scroll bar.
    """
    (listed,) = _standard_controls(list_id)

    assert _standard_scrollbar(bar_id).findtext("orientation") == "vertical"
    assert listed.findtext("pagecontrol") == str(bar_id)


@pytest.mark.parametrize("bar_id", _STANDARD_BARS, ids=_STANDARD_BAR_IDS)
def test_standard_manager_scroll_bar_hides_while_every_row_fits(bar_id: int) -> None:
    """``showonepage`` is false, so a bar shows only when its list has more rows than a page.

    Kodi hides the bar then (``GUIScrollBarControl::IsVisible``, 21.3); the factory default is
    true, which would show it over a short list too.

    Args:
        bar_id: The scroll bar.
    """
    assert _standard_scrollbar(bar_id).findtext("showonepage") == "false"


@pytest.mark.parametrize(
    ("list_id", "bar_id", "background"), _STANDARD_BAR_PANELS, ids=_STANDARD_BAR_IDS
)
def test_standard_manager_scroll_bar_runs_along_its_list_on_the_lists_panel(
    list_id: int, bar_id: int, background: str
) -> None:
    """A bar has its list's top and height, lies right of the list and inside its panel background.

    Over the list it would hide the rows' right ends (the counts); off the background it would
    float on the window's darker panel, away from the list it belongs to.

    Args:
        list_id: The list.
        bar_id: Its scroll bar.
        background: The description of the list's panel background.
    """
    shown, bar = _standard_rect(list_id), _rect(_standard_scrollbar(bar_id))

    assert (bar.top, bar.height) == (shown.top, shown.height)
    assert _right(shown) <= bar.left and bar.width > 0
    assert _rect(_panel_background(background)).holds(bar)


@pytest.mark.parametrize("bar_id", _STANDARD_BARS, ids=_STANDARD_BAR_IDS)
def test_standard_manager_scroll_bar_overlaps_no_other_control(bar_id: int) -> None:
    """No control shares a pixel with a bar, except the images it lies on (dim, panel, background).

    The add button lies right of the source list's bar, ``Delete`` below the members list's bar.

    Args:
        bar_id: The scroll bar.
    """
    under = _rect(_standard_scrollbar(bar_id))
    others = [c for c in _top_level("standard") if c.get("id") != str(bar_id)]

    assert [
        c.get("id") or c.findtext("description") or c.findtext("label")
        for c in others
        if _overlap(_rect(c), under) and not (c.get("type") == "image" and _rect(c).holds(under))
    ] == []


@pytest.mark.parametrize("bar_id", _STANDARD_BARS, ids=_STANDARD_BAR_IDS)
def test_standard_manager_keys_never_move_the_focus_to_a_scroll_bar(bar_id: int) -> None:
    """No arrow of any control other than the bars leads to a bar: the keyboard never lands on it.

    Args:
        bar_id: The scroll bar.
    """
    _standard_scrollbar(bar_id)
    leading = [
        (c.get("id"), move)
        for c in _standard_root().iter("control")
        if c.get("type") != "scrollbar"
        for move in _MOVES
        for entry in c.findall(move)
        if entry.text == str(bar_id)
    ]

    assert leading == []


@pytest.mark.parametrize(
    ("bar_id", "left", "right"),
    [
        (common.STANDARD_SOURCE_SCROLLBAR, common.STANDARD_SOURCE, common.STANDARD_ADD),
        (common.STANDARD_MEMBERS_SCROLLBAR, common.STANDARD_MEMBERS, common.STANDARD_REMOVE),
    ],
    ids=_STANDARD_BAR_IDS,
)
@pytest.mark.parametrize("tab", [common.STANDARD_TAB_FOLDERS, common.STANDARD_TAB_ALBUMS])
def test_standard_manager_scroll_bar_leads_left_to_its_list_and_right_as_the_list_does(
    tab: str, bar_id: int, left: int, right: int
) -> None:
    """After a mouse click on a bar, left goes back to its list, right where right on it goes.

    The same whichever tab of the source panel is on.

    Args:
        tab: The active tab property's value.
        bar_id: The scroll bar.
        left: Its list.
        right: The control right on the list leads to.
    """
    bar = _standard_scrollbar(bar_id)
    properties = {common.STANDARD_TAB_PROPERTY: tab}

    assert _navigation(bar, "onleft", properties) == left
    assert _navigation(bar, "onright", properties) == right


@pytest.mark.parametrize("bar_id", _STANDARD_BARS, ids=_STANDARD_BAR_IDS)
def test_standard_manager_scroll_bar_draws_only_the_add_ons_textures_and_no_nib(
    bar_id: int,
) -> None:
    """A bar's track and bar are textures in ../media; its nib textures are set empty.

    Unset, a texture falls back to the user's skin's scroll bar default, a texture the add-on does
    not ship.

    Args:
        bar_id: The scroll bar.
    """
    scrollbar = _standard_scrollbar(bar_id)

    for tag in _SLIDER_TEXTURES:
        assert (MEDIA / scrollbar.findtext(tag, "")).is_file(), tag
    for tag in _NIB_TEXTURES:
        assert scrollbar.find(tag) is not None and not scrollbar.findtext(tag), tag


# --- the look of both windows (a dialog like Kodi's settings dialogs) ------------------------

MEDIA = REPO_ROOT / "resources" / "skins" / "Default" / "media"
WINDOW_XML = {
    "albums": ALBUMS_XML,
    "standard": STANDARD_XML,
    "poster": SKIN_1080I / "script-picturelib-poster.xml",
    "exclusions": SKIN_1080I / "script-picturelib-exclusions.xml",
    "smart": SKIN_1080I / "script-picturelib-smart.xml",
    "check": SKIN_1080I / "script-picturelib-check.xml",
    "date": SKIN_1080I / "script-picturelib-date.xml",
    "folder": SKIN_1080I / "script-picturelib-folder.xml",
}
SCREEN = (0, 0, 1920, 1080)
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_RGBA = 6
# Bare texture names a window takes from the user's skin on purpose. Since 2026-11-17 the add-on
# ships no picture icon of its own (the icons derived from another skin were dropped), and
# DefaultPicture.png is the default icon Kodi itself gives picture items, so skins provide it
# (the standard manager's poster preview falls back to it).
SKIN_TEXTURES = {"DefaultPicture.png"}


class _Rect(NamedTuple):
    """A rectangle in 1080i skin pixels."""

    left: int
    top: int
    width: int
    height: int

    def holds(self, other: _Rect) -> bool:
        """Tell whether another rectangle lies inside this one.

        Args:
            other: The other rectangle.

        Returns:
            Whether it does.
        """
        return (
            self.left <= other.left
            and self.top <= other.top
            and other.left + other.width <= self.left + self.width
            and other.top + other.height <= self.top + self.height
        )


def _rect(element: ET.Element) -> _Rect:
    """Read the position and size of a control, or of ``<coordinates>`` (no size).

    Args:
        element: The element.

    Returns:
        Its rectangle; missing values are 0.
    """
    values = [int(element.findtext(tag, default="0")) for tag in ("left", "top", "width", "height")]
    return _Rect(*values)


def _on_screen(root: ET.Element, control: ET.Element) -> _Rect:
    """Give a top-level control's rectangle on the screen, after the window's coordinates.

    Args:
        root: The ``<window>`` element.
        control: One of its top-level controls.

    Returns:
        The rectangle.
    """
    coordinates = root.find("coordinates")
    origin = _rect(coordinates if coordinates is not None else ET.Element("coordinates"))
    rect = _rect(control)
    return rect._replace(left=origin.left + rect.left, top=origin.top + rect.top)


def _alpha(control: ET.Element) -> int:
    """Give the alpha of an image control's ``colordiffuse``.

    Args:
        control: The image control.

    Returns:
        0-255; 255 when the texture has no ``colordiffuse``.
    """
    texture = control.find("texture")
    assert texture is not None
    return int(texture.get("colordiffuse", "FFFFFFFF")[:2], 16)


def _top_level(name: str) -> list[ET.Element]:
    """Give a window's top-level controls.

    Args:
        name: ``albums`` or ``standard``.

    Returns:
        The controls, in document order.
    """
    return ET.parse(WINDOW_XML[name]).getroot().findall("./controls/control")


def _static_textures(name: str) -> set[str]:
    """Give every texture file a window names itself (not ``$INFO[...]``), fallbacks included.

    Args:
        name: ``albums`` or ``standard``.

    Returns:
        The texture file names.
    """
    found: set[str] = set()
    for element in ET.parse(WINDOW_XML[name]).getroot().iter():
        if not element.tag.startswith("texture"):
            continue
        found.update(n for n in [element.text or "", element.get("fallback", "")] if n)
    return {n for n in found if "$INFO[" not in n}


def _png_rows(path: Path) -> tuple[int, int, list[bytes]]:
    """Decode an 8-bit RGBA PNG, as Kodi would load it.

    Args:
        path: The PNG file.

    Returns:
        Its width, height, and rows (each a filter byte, then the pixels).
    """
    data = path.read_bytes()
    assert data[:8] == _PNG_SIGNATURE
    position, header, compressed = 8, b"", b""
    while position < len(data):
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind, body = data[position + 4 : position + 8], data[position + 8 : position + 8 + length]
        header = body if kind == b"IHDR" else header
        compressed += body if kind == b"IDAT" else b""
        position += 12 + length
    width, height, depth, color = struct.unpack(">IIBB", header[:10])
    assert (depth, color) == (8, _RGBA)
    raw = zlib.decompress(compressed)
    stride = 1 + 4 * width
    return width, height, [raw[i : i + stride] for i in range(0, len(raw), stride)]


@pytest.mark.parametrize("name", ["albums", "standard", "smart", "check", "date"])
def test_window_uses_only_textures_the_add_on_ships(name: str) -> None:
    """Every texture a window names is in the add-on's media folder, except the skin's own ones.

    Only the names in :data:`SKIN_TEXTURES` may come from the user's skin.

    Args:
        name: The window.
    """
    textures = _static_textures(name)

    assert textures - SKIN_TEXTURES
    assert sorted(t for t in textures - SKIN_TEXTURES if not (MEDIA / t).is_file()) == []


def test_white_texture_is_solid_opaque_white() -> None:
    """``white.png`` is opaque white, so ``colordiffuse`` shows exactly the color it names."""
    width, height, rows = _png_rows(MEDIA / "white.png")

    assert width > 0 and len(rows) == height
    assert all(row == b"\x00" + b"\xff" * 4 * width for row in rows)


def _paeth(left: int, up: int, corner: int) -> int:
    """Predict a byte with the PNG Paeth filter.

    Args:
        left: The byte of the pixel to the left.
        up: The byte of the pixel above.
        corner: The byte of the pixel above-left.

    Returns:
        Whichever of the three is closest to ``left + up - corner``; ties go left, then up.
    """
    estimate = left + up - corner
    distances = [abs(estimate - left), abs(estimate - up), abs(estimate - corner)]
    return (left, up, corner)[distances.index(min(distances))]


def _unfilter(kind: int, line: bytes, previous: bytes) -> bytes:
    """Undo the PNG filter of one row of RGBA pixels.

    Args:
        kind: The row's filter type (0 none, 1 sub, 2 up, 3 average, 4 Paeth).
        line: The filtered row, without its filter byte.
        previous: The row above, unfiltered (zeros for the first row).

    Returns:
        The row's pixels.
    """
    out = bytearray(line)
    for i, value in enumerate(line):
        left, up = (out[i - 4] if i >= 4 else 0), previous[i]
        if kind == 4:
            predictor = _paeth(left, up, previous[i - 4] if i >= 4 else 0)
        else:
            predictor = (0, left, up, (left + up) // 2)[kind]
        out[i] = (value + predictor) & 0xFF
    return bytes(out)


def _drawn_colours(name: str) -> tuple[set[bytes], int]:
    """Decode an icon of the media folder.

    Args:
        name: The PNG file.

    Returns:
        The colours (RGB) of its pixels that are not fully transparent, and the alpha of its
        top-left pixel.
    """
    rows = _png_rows(MEDIA / name)[2]
    previous, pixels = bytes(len(rows[0]) - 1), []
    for row in rows:
        previous = _unfilter(row[0], row[1:], previous)
        pixels.append(previous)
    drawn = {row[i : i + 3] for row in pixels for i in range(0, len(row), 4) if row[i + 3]}
    return drawn, pixels[0][3]


# The icons the windows show (white, on the dark and on the accent colour), and the black one.
WHITE_ICONS = [
    "album_white.png",
    "arrow_add.png",
    "bulb.png",
    "chevron_down.png",
    "chevron_forward.png",
    "poster_auto.png",
]
ICONS = ["album_dark.png", *WHITE_ICONS]


def test_media_folder_holds_only_the_icons_white_and_their_license() -> None:
    """The skin's media folder ships the Ionicons icons, ``white.png`` and the file crediting them.

    The icons derived from another skin were dropped on 2026-11-17; none may come back unnoticed.
    """
    assert sorted(p.name for p in MEDIA.iterdir()) == [
        "LICENSE-icons.txt",
        "album_dark.png",
        "album_white.png",
        "arrow_add.png",
        "bulb.png",
        "chevron_down.png",
        "chevron_forward.png",
        "poster_auto.png",
        "white.png",
    ]


@pytest.mark.parametrize("name", ICONS)
def test_icon_is_the_512_by_512_png_the_license_file_describes(name: str) -> None:
    """Each icon is a PNG whose header says 512 x 512 pixels, as ``LICENSE-icons.txt`` says.

    Args:
        name: The icon file.
    """
    data = (MEDIA / name).read_bytes()

    assert data[:8] == _PNG_SIGNATURE
    assert (data[12:16], struct.unpack(">II", data[16:24])) == (b"IHDR", (512, 512))


@pytest.mark.parametrize("name", WHITE_ICONS)
def test_white_icon_is_drawn_in_white_on_a_transparent_background(name: str) -> None:
    """Every drawn pixel is white, so the icon shows on the dark and the accent colour alike.

    Args:
        name: The icon file.
    """
    assert _drawn_colours(name) == ({b"\xff\xff\xff"}, 0)


def test_decoder_reads_the_black_album_icon_as_black() -> None:
    """``album_dark.png`` decodes as black on transparent: the decoder above tells colours apart."""
    assert _drawn_colours("album_dark.png") == ({b"\x00\x00\x00"}, 0)


def test_white_album_icon_is_not_a_copy_of_the_black_one() -> None:
    """``album_white.png`` differs from ``album_dark.png``: the list shows white, not black."""
    assert (MEDIA / "album_white.png").read_bytes() != (MEDIA / "album_dark.png").read_bytes()


@pytest.mark.parametrize("name", ["albums", "standard", "smart", "check", "date"])
def test_window_dims_the_whole_screen_behind_it(name: str) -> None:
    """The first control covers the screen with a semi-transparent image: the screen dims.

    Args:
        name: The window.
    """
    root = ET.parse(WINDOW_XML[name]).getroot()
    first = root.findall("./controls/control")[0]

    assert (first.get("type"), _on_screen(root, first)) == ("image", SCREEN)
    assert 0 < _alpha(first) < 255


@pytest.mark.parametrize("name", ["albums", "standard", "smart", "check", "date"])
def test_every_control_of_a_window_sits_on_an_opaque_panel(name: str) -> None:
    """Each control with an ID lies inside an opaque image: none floats on the dimmed screen.

    Args:
        name: The window.
    """
    controls = _top_level(name)
    panels = [_rect(c) for c in controls if c.get("type") == "image" and _alpha(c) == 255]
    with_id = [c for c in controls if c.get("id")]

    floating = [c.get("id") for c in with_id if not any(p.holds(_rect(c)) for p in panels)]
    assert (len(with_id) > 0, floating) == (True, [])
