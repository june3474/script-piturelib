"""Tests for the addon settings ``resources/settings.xml`` (tasks T005).

Expected keys, types, and defaults are the PRD §7.14 table. The Kodi behaviour these tests rely on
was checked in the Kodi 20.5 source:

- A ``version`` other than 0 selects the current settings format
  (``CAddonSettings::InitializeDefinitions``).
- An action setting runs its ``<data>`` as a builtin. With ``<close>true</close>`` on its button,
  Kodi first saves the settings and closes the dialog (``CAddonSettings::OnSettingAction``).
- An option ``label`` that parses as a positive integer is a string ID, never literal text
  (``CSettingInt::Deserialize``), so even numeric choices need an addon string.

The dialog layout relies on this, checked in the Kodi 21.3 source:

- A group gets a label row only when its ``label`` is above 0; a ``<control type="title">`` with
  ``separatorposition`` ``bottom`` draws the separator under that label.
- ``CGUIDialogSettingsBase::AddSetting`` prepends a bare "- " (no indent) to a setting with a
  ``parent``. Sub-options therefore have no ``parent``; their label strings start with
  "  - " (two spaces, a hyphen, a space) instead, which the ``.po`` reader keeps.
- The addon settings register no ``label`` control, so a heading row is an action without
  ``<data>``. It stays enabled so it is drawn in the normal text colour, not the disabled grey;
  ``CAddonSettings::OnSettingAction`` returns at once when the action data is empty,
  so pressing it does nothing.
- The dialog's description area (Estuary ``DialogAddonSettings.xml``, control 6) shows the
  ``help`` of the focused setting or category (``CGUIDialogSettingsBase``).
  ``ISetting::Deserialize`` reads ``help`` with ``QueryIntAttribute``, so it is a string ID like
  ``label``.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from unit.test_strings import parse_po

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS = REPO_ROOT / "resources" / "settings.xml"
LANGUAGE_DIR = REPO_ROOT / "resources" / "language"

# PRD §7.3.3; case is ignored by default. Folder art and media-center artwork stay out of the
# library (user decision 2026-12-24). ``landscape`` and ``thumb`` carry ``.*`` because a pattern
# without ``/`` has to match the whole file name, extension included. ``*-thumb.*`` is Kodi's
# thumbnail of one file, such as ``clip-thumb.jpg`` (user decision 2026-12-26, T279).
DEFAULT_GLOBS = "folder.jpg|landscape.*|thumb.*|*-thumb.*|poster*|fanart*"

# PRD §7.3.3: thumbnail folders stay out of the library (user decision 2026-12-24). The second
# pattern is needed because ``thumb*`` does not match a hidden folder such as ``.thumbnails``.
DEFAULT_PATH_GLOBS = "thumb*|.thumb*"

PRD_SETTINGS = [
    ("library", "autoupdate", "boolean", "false"),
    ("library", "autoupdate_confirm_delete", "boolean", "true"),
    ("library", "scan_exclude_videos", "boolean", "false"),
    ("library", "exclude_case_sensitive", "boolean", "false"),
    ("library", "exclude_file_globs", "string", DEFAULT_GLOBS),
    ("library", "exclude_path_globs", "string", DEFAULT_PATH_GLOBS),
    ("library", "location_enabled", "boolean", "true"),
    ("library", "location_geocode", "boolean", "true"),
    ("library", "recent_album_count", "integer", "100"),
    ("library", "random_album_count", "integer", "100"),
    ("album", "delete_empty_albums", "boolean", "true"),
    ("tools", "menu_slideshow", "boolean", "true"),
    ("tools", "slideshow_exclude_videos", "boolean", "true"),
]

PRD_ACTIONS = [
    ("library", "manage_exclusions"),
    ("library", "clean"),
    ("library", "export"),
    ("library", "import"),
    ("album", "albums"),
]

OPTIONS, ACTIONS = "30623", "30624"  # the group labels "Options" and "Actions"

# Each category's groups in order: (group label, setting IDs in order).
LAYOUT = {
    "library": [
        (
            OPTIONS,
            [
                "autoupdate",
                "autoupdate_confirm_delete",
                "scan_exclude_videos",
                "exclude_heading",
                "exclude_case_sensitive",
                "exclude_file_globs",
                "exclude_path_globs",
                "location_enabled",
                "location_geocode",
                "count_heading",
                "recent_album_count",
                "random_album_count",
            ],
        ),
        (
            ACTIONS,
            ["action_manage_exclusions", "action_clean", "action_export", "action_import"],
        ),
    ],
    "album": [(OPTIONS, ["delete_empty_albums"]), (ACTIONS, ["action_albums"])],
    "tools": [(OPTIONS, ["menu_slideshow", "slideshow_exclude_videos"])],
}

# Rows that only show a parent line; pressing them does nothing and they store nothing.
HEADINGS = ["exclude_heading", "count_heading"]

# Settings shown indented, with a "- " mark, below the row above them.
SUB_OPTIONS = {
    "autoupdate_confirm_delete",
    "exclude_case_sensitive",
    "exclude_file_globs",
    "exclude_path_globs",
    "location_geocode",
    "recent_album_count",
    "random_album_count",
    "slideshow_exclude_videos",
}

# The help string ID of every category and setting: its label ID + 50 (user request 2026-11-26).
HELP_IDS = [
    ("category", "library", "30650"),
    ("category", "album", "30651"),
    ("category", "tools", "30652"),
    ("setting", "autoupdate", "30653"),
    ("setting", "autoupdate_confirm_delete", "30654"),
    ("setting", "scan_exclude_videos", "30655"),
    ("setting", "exclude_heading", "30656"),
    ("setting", "action_manage_exclusions", "30657"),
    ("setting", "location_enabled", "30658"),
    ("setting", "location_geocode", "30659"),
    ("setting", "delete_empty_albums", "30660"),
    ("setting", "action_clean", "30661"),
    ("setting", "action_export", "30662"),
    ("setting", "action_import", "30663"),
    ("setting", "action_albums", "30664"),
    ("setting", "count_heading", "30665"),
    ("setting", "menu_slideshow", "30666"),
    ("setting", "slideshow_exclude_videos", "30668"),
    ("setting", "exclude_file_globs", "30675"),
    ("setting", "exclude_path_globs", "30676"),
    ("setting", "recent_album_count", "30677"),
    ("setting", "random_album_count", "30678"),
    ("setting", "exclude_case_sensitive", "30679"),
]

# About two lines of the Estuary description area; a longer text scrolls.
HELP_MAX_LENGTH = 150


def _root() -> ET.Element:
    """Parse ``resources/settings.xml``.

    Returns:
        The root ``<settings>`` element.
    """
    return ET.parse(SETTINGS).getroot()


def _all_settings() -> list[tuple[str, ET.Element]]:
    """List every setting with the ID of the category that holds it.

    Returns:
        ``(category id, <setting> element)`` pairs in document order.
    """
    return [(c.get("id") or "", s) for c in _root().iter("category") for s in c.iter("setting")]


def _setting(key: str) -> tuple[str, ET.Element]:
    """Find the one setting with an ID.

    Args:
        key: The setting ID.

    Returns:
        The category ID and the ``<setting>`` element.
    """
    (found,) = [(category, s) for category, s in _all_settings() if s.get("id") == key]
    return found


def _action_command(name: str) -> str:
    """Build the builtin a settings action runs, as tasks T005 specifies.

    Args:
        name: The action name.

    Returns:
        The ``RunScript`` builtin text.
    """
    return f"RunScript(script.picturelib,action={name})"


def _label_ids() -> list[str]:
    """Collect every ``label`` attribute in the settings file.

    Returns:
        The label values of categories, settings, and options, in document order.
    """
    return [e.get("label") or "" for e in _root().iter() if "label" in e.attrib]


def _real_actions() -> list[tuple[str, ET.Element]]:
    """List the action settings that run something, leaving out the heading rows.

    Returns:
        ``(category id, <setting> element)`` pairs in document order.
    """
    return [
        (category, s)
        for category, s in _all_settings()
        if s.get("type") == "action" and s.get("id") not in HEADINGS
    ]


def _groups(label: str) -> list[ET.Element]:
    """Find the groups with a label, in any category.

    Args:
        label: The group's label ID.

    Returns:
        The ``<group>`` elements in document order.
    """
    return [g for g in _root().iter("group") if g.get("label") == label]


def _marker(text: str) -> str:
    """Take the run of spaces and hyphens a label starts with.

    Args:
        text: The label text.

    Returns:
        The leading spaces and hyphens, or "" when the label starts with anything else.
    """
    return text[: len(text) - len(text.lstrip(" -"))]


def _described_items() -> list[ET.Element]:
    """List the items the dialog can focus and describe: every category and every setting.

    Returns:
        The ``<category>`` and ``<setting>`` elements, in document order.
    """
    return [e for e in _root().iter() if e.tag in ("category", "setting")]


def _shown_strings(language: str) -> dict[str, str]:
    """Read the text Kodi shows for each string ID in a language.

    Args:
        language: Kodi language folder suffix.

    Returns:
        The ``msgid`` for ``en_gb``, the ``msgstr`` otherwise, by string ID text.
    """
    po = (LANGUAGE_DIR / f"resource.language.{language}" / "strings.po").read_text(encoding="utf-8")
    field = 0 if language == "en_gb" else 1
    return {str(i): texts[field] for i, texts in parse_po(po).items()}


def test_uses_kodi_20_settings_format() -> None:
    """The file uses settings format version 1, not the pre-Kodi 18 format."""
    assert _root().get("version") == "1"


@pytest.mark.parametrize(("category", "key", "kind", "default"), PRD_SETTINGS)
def test_setting_matches_prd(category: str, key: str, kind: str, default: str) -> None:
    """Each PRD §7.14 setting sits in its category with the PRD type and default.

    Args:
        category: Expected category ID.
        key: Setting ID.
        kind: Expected Kodi setting type.
        default: Expected default value text.
    """
    found_category, setting = _setting(key)

    assert (found_category, setting.get("type"), setting.findtext("default")) == (
        category,
        kind,
        default,
    )


def test_declares_only_prd_settings() -> None:
    """Apart from actions, the file stores exactly the PRD §7.14 settings, none retired."""
    stored = {s.get("id") for _, s in _all_settings() if s.get("type") != "action"}

    assert stored == {key for _, key, _, _ in PRD_SETTINGS}


@pytest.mark.parametrize("category", list(LAYOUT))
def test_category_shows_its_groups_and_settings_in_order(category: str) -> None:
    """Every category has an Options group, above Actions where the category has both.

    Args:
        category: The category ID.
    """
    (found,) = [c for c in _root().iter("category") if c.get("id") == category]

    groups = [(g.get("label"), [s.get("id") for s in g.iter("setting")]) for g in found]
    assert groups == LAYOUT[category]


def test_every_group_starts_with_an_underlined_title() -> None:
    """Every group has a label row: a title control with its separator drawn below the label."""
    titles = [
        (
            c.get("id"),
            g.get("label"),
            g[0].tag,
            g[0].get("type"),
            g[0].findtext("separatorposition"),
        )
        for c in _root().iter("category")
        for g in c.iter("group")
    ]

    assert titles == [
        ("library", OPTIONS, "control", "title", "bottom"),
        ("library", ACTIONS, "control", "title", "bottom"),
        ("album", OPTIONS, "control", "title", "bottom"),
        ("album", ACTIONS, "control", "title", "bottom"),
        ("tools", OPTIONS, "control", "title", "bottom"),
    ]


def test_options_groups_hold_no_real_action() -> None:
    """An Options group runs nothing: its only actions are heading rows."""
    actions = [
        s.get("id")
        for g in _groups(OPTIONS)
        for s in g.iter("setting")
        if s.get("type") == "action" and s.get("id") not in HEADINGS
    ]

    assert actions == []


def test_actions_groups_hold_only_script_actions_that_close() -> None:
    """Every row of an Actions group runs the addon script after saving and closing."""
    rows = [
        (
            s.get("type"),
            (s.findtext("data") or "").startswith("RunScript("),
            s.findtext("control/close"),
        )
        for g in _groups(ACTIONS)
        for s in g.iter("setting")
    ]

    assert rows == [("action", True, "true")] * len(PRD_ACTIONS)


@pytest.mark.parametrize(
    ("heading", "label"), [("exclude_heading", "30606"), ("count_heading", "30615")]
)
def test_heading_row_is_an_enabled_action_without_data(heading: str, label: str) -> None:
    """A heading is drawn in the normal colour, runs nothing when pressed, and stores no value.

    Args:
        heading: The heading setting ID.
        label: Its label ID.
    """
    _, setting = _setting(heading)
    control = setting.find("control")
    assert control is not None

    assert (
        setting.get("type"),
        setting.get("label"),
        setting.find("enable"),
        setting.find("dependencies"),
        setting.find("data"),
        control.get("type"),
        control.get("format"),
        control.find("close"),
    ) == ("action", label, None, None, None, "button", "action", None)


@pytest.mark.parametrize(
    ("child", "parent"),
    [
        ("location_geocode", "location_enabled"),
        ("slideshow_exclude_videos", "menu_slideshow"),
    ],
)
def test_sub_setting_is_enabled_only_when_parent_is_on(child: str, parent: str) -> None:
    """These PRD sub-items are enabled only while the toggle above them is on.

    Args:
        child: The sub-setting ID.
        parent: The parent toggle ID.
    """
    _, setting = _setting(child)

    conditions = [
        (d.get("operator"), d.get("setting"), d.text)
        for d in setting.findall("dependencies/dependency")
        if d.get("type") == "enable"
    ]
    assert conditions == [("is", parent, "true")]


def test_confirm_delete_can_be_changed_with_startup_update_off() -> None:
    """The deletion confirmation has no dependency, so it is never greyed out (T255).

    ``action=update`` follows it even while "Update library on startup" is off (user decision
    2026-12-05), so the user must be able to change it then.
    """
    _, setting = _setting("autoupdate_confirm_delete")

    assert setting.find("dependencies") is None


def test_no_setting_uses_kodi_parent_nesting() -> None:
    """No ``parent``: Kodi would prefix a bare "- "; the sub-option labels carry "  - " instead."""
    assert [s.get("id") for _, s in _all_settings() if "parent" in s.attrib] == []


@pytest.mark.parametrize(("language", "field"), [("en_gb", 0), ("ko_kr", 1)])
def test_only_sub_option_labels_start_with_an_indented_hyphen(language: str, field: int) -> None:
    """Only sub-option labels start with spaces or a hyphen, exactly "  - ", in each language.

    Args:
        language: Kodi language folder suffix.
        field: 0 for the ``msgid`` Kodi shows in English, 1 for the translated ``msgstr``.
    """
    po = (LANGUAGE_DIR / f"resource.language.{language}" / "strings.po").read_text(encoding="utf-8")
    strings = parse_po(po)

    sub_option_labels = {_setting(key)[1].get("label") for key in SUB_OPTIONS}

    markers = {i: _marker(strings[int(i)][field]) for i in _label_ids()}
    assert {i: m for i, m in markers.items() if m} == {i: "  - " for i in sub_option_labels}


@pytest.mark.parametrize("key", ["exclude_file_globs", "exclude_path_globs"])
def test_glob_patterns_can_be_cleared(key: str) -> None:
    """The user can empty the glob patterns to exclude nothing; Kodi rejects empty by default.

    Args:
        key: The glob setting ID.
    """
    _, setting = _setting(key)

    assert setting.findtext("constraints/allowempty") == "true"


@pytest.mark.parametrize("key", ["recent_album_count", "random_album_count"])
def test_album_count_offers_prd_choices(key: str) -> None:
    """The recent and the random album sizes are each chosen from 50, 100, 200, and 500.

    Args:
        key: The count setting ID.
    """
    _, setting = _setting(key)

    values = [o.text for o in setting.findall("constraints/options/option")]
    assert values == ["50", "100", "200", "500"]


@pytest.mark.parametrize(("category", "name"), PRD_ACTIONS)
def test_action_runs_addon_script(category: str, name: str) -> None:
    """Each PRD action button runs the addon with its action name.

    Args:
        category: Expected category ID.
        name: The action name passed to the script.
    """
    actions = [
        found_category
        for found_category, s in _real_actions()
        if s.findtext("data") == _action_command(name)
    ]

    assert actions == [category]


def test_actions_save_settings_before_running() -> None:
    """Every real action closes the dialog first, so it reads settings the user just changed."""
    closes = [s.findtext("control/close") for _, s in _real_actions()]

    assert closes == ["true"] * len(PRD_ACTIONS)


def test_labels_use_settings_string_range() -> None:
    """All labels are string IDs in 30600-30699, the range tasks.md reserves for settings."""
    assert [i for i in _label_ids() if not (i.isdigit() and 30600 <= int(i) <= 30699)] == []


@pytest.mark.parametrize("language", ["en_gb", "ko_kr"])
def test_labels_exist_in_strings_file(language: str) -> None:
    """Every label ID is defined, or Kodi shows an empty label.

    Args:
        language: Kodi language folder suffix.
    """
    po = (LANGUAGE_DIR / f"resource.language.{language}" / "strings.po").read_text(encoding="utf-8")
    defined = set(re.findall(r'^msgctxt "#(\d+)"$', po, flags=re.MULTILINE))

    assert [i for i in _label_ids() if i not in defined] == []


@pytest.mark.parametrize("language", ["en_gb", "ko_kr"])
def test_every_item_has_a_help_text_of_its_own(language: str) -> None:
    """Every category and setting has a ``help`` string, not its label again, in each language.

    Kodi shows nothing in the description area for an item without ``help``, and a ``help`` ID
    missing from ``strings.po`` shows an empty text. Help IDs are 30650-30699, in the settings
    range.

    Args:
        language: Kodi language folder suffix.
    """
    shown = _shown_strings(language)

    wrong = []
    for item in _described_items():
        help_id = item.get("help", "")
        text = shown.get(help_id, "")
        in_range = help_id.isdigit() and 30650 <= int(help_id) <= 30699
        if not (in_range and text and text != shown.get(item.get("label", ""))):
            wrong.append(item.get("id"))
    assert wrong == []


def test_help_id_is_the_label_id_plus_50() -> None:
    """Each category and setting points to the help string kept 50 above its label (2026-11-26)."""
    helps = {(e.tag, e.get("id")): e.get("help") for e in _described_items()}

    assert helps == {(tag, key): help_id for tag, key, help_id in HELP_IDS}


@pytest.mark.parametrize("language", ["en_gb", "ko_kr"])
def test_help_texts_fit_the_description_area(language: str) -> None:
    """Each help text is at most 150 characters, so it fits without scrolling.

    Estuary's description area (``DialogAddonSettings.xml`` control 6, height 70) holds about two
    lines and scrolls a longer text; 150 characters is an approximation of "two lines in Estuary".

    Args:
        language: Kodi language folder suffix.
    """
    shown = _shown_strings(language)

    lengths = {e.get("id"): len(shown.get(e.get("help", ""), "")) for e in _described_items()}
    assert {key: n for key, n in lengths.items() if n > HELP_MAX_LENGTH} == {}


@pytest.mark.parametrize("language", ["en_gb", "ko_kr"])
@pytest.mark.parametrize(
    ("help_id", "album_id"),
    [
        ("30665", "30203"),
        ("30665", "30204"),
        ("30665", "30253"),
        ("30665", "30254"),
        ("30677", "30203"),
        ("30677", "30253"),
        ("30678", "30204"),
        ("30678", "30254"),
    ],
)
def test_album_count_help_quotes_the_system_album_and_node_names(
    language: str, help_id: str, album_id: str
) -> None:
    """The count help texts quote the names the album list shows, so a rename cannot go stale.

    Each count setting caps a system album's pictures and an album node's albums (PRD §7.14).

    Args:
        language: Kodi language folder suffix.
        help_id: The help string of the count heading (#30665) or a count setting.
        album_id: The name: "Recently added pictures" (#30203), "Random pictures" (#30204),
            "Recently added albums" (#30253) or "Random albums" (#30254).
    """
    shown = _shown_strings(language)

    assert f'"{shown[album_id]}"' in shown[help_id]
