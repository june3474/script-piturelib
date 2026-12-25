"""Tests for the smart album manager window ``ui/smart_manager.py`` (tasks T116, FR-039).

Behavior per album-manager-ui.md §1 and §4 and PRD §7.11.3. The window runs in the fake
``WindowXMLDialog``: its controls are those of the real ``script-picturelib-smart.xml`` (IDs and
types read from the file), and the user's keys and clicks are scripted window events. The Check
result window and the poster picker open over it, from their real XML files, and take the events
while they are open. The library is the real SQLite file of the fake ``addon_data``, read and
changed through the real album service and write job runner; the pictures are real files of a
fake Source, so the validity check finds them. Every expected value is a hand-written literal.

The editing rules themselves (what a press changes) are the model's, ``ui/smart_edit.py``, and
tested in ``tests/unit/test_smart_edit.py``; here the window shows them and drives them.
"""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Iterator, NamedTuple, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source, WindowEvent
from picturelib.domain.smart import Condition, SmartQuery, Sort, ValidationError, ValidationLocation
from picturelib.library import albums
from picturelib.storage import readmodels, smart
from picturelib.ui import common, smart_manager
from picturelib.ui import smart_manager as sm

from integration.library_builder import (
    add,
    empty_standard_album,
    record,
    smart_album,
    smart_query,
    user_album,
)

XML_NAME = "script-picturelib-smart.xml"
SKIN_1080I = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i"
CHECK_XML_NAME = "script-picturelib-check.xml"
PICKER_XML_NAME = "script-picturelib-poster.xml"
DATE_XML_NAME = "script-picturelib-date.xml"
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "radiobutton": xbmcgui.ControlRadioButton,
    "label": xbmcgui.ControlLabel,
    "fadelabel": xbmcgui.ControlFadeLabel,
    "image": xbmcgui.ControlImage,
}
AUTO_POSTER = f"{Path(__file__).resolve().parents[2]}/resources/skins/Default/media/poster_auto.png"
SourceBuilder = Callable[..., Source]

CHECK = fakekodi.click(sm.CHECK)
CANCEL = fakekodi.click(sm.CANCEL)
NAME = fakekodi.click(sm.NAME)
POSTER = fakekodi.click(sm.POSTER_BUTTON)
BACK = fakekodi.press(xbmcgui.ACTION_NAV_BACK)
PREVIOUS = fakekodi.press(xbmcgui.ACTION_PREVIOUS_MENU)
SPACE = fakekodi.press(xbmcgui.ACTION_PAUSE)
OK_KEY = fakekodi.press_ok()
# The Check result window's buttons, while it is open over the manager.
RESULT_OK = fakekodi.click(common.CHECK_OK)
RESULT_CANCEL = fakekodi.click(common.CHECK_CANCEL)
# Check, then OK in the result window: the button becomes Save.
CHECKED = [CHECK, RESULT_OK]
PICKER_CANCEL = fakekodi.click(common.POSTER_CANCEL)
SAVED = "Album saved."
DIM = "[COLOR FF5A616B]{}[/COLOR]"
# A bracket set at least once: amber, which the cyan of the focus does not hide.
AMBER = "[COLOR FFFFC107]{}[/COLOR]"
# A new album's sort order.
TAKEN_ASC = Sort("taken_at", "asc")
ROW_CATEGORIES = ("date", "place", "folder", "album", "path")


def _ids(category: str, part: int) -> int:
    """Give a category control's ID.

    Args:
        category: The category.
        part: ``sm.JOIN`` (not date) or ``sm.ADD``.

    Returns:
        The ID.
    """
    return sm.control(category, part)


def _row(category: str, row: int, part: int) -> int:
    """Give a condition row control's ID.

    Args:
        category: The category.
        row: The row.
        part: ``sm.GROUP``, ``sm.FIELD`` (not album), ``sm.OPERATOR``, ``sm.VALUE``,
            ``sm.REMOVE``, ``sm.ROW_OPEN``, ``sm.ROW_CLOSE`` or ``sm.ROW_JOIN``.

    Returns:
        The ID.
    """
    return sm.row_control(category, row, part)


def _add(category: str) -> WindowEvent:
    """Make a window event: ``+`` of a category.

    Args:
        category: The category.

    Returns:
        The event.
    """
    return fakekodi.click(_ids(category, sm.ADD))


class Run(NamedTuple):
    """One run of the manager.

    Attributes:
        saved: What ``edit_album`` returned.
        window: The manager window, closed; ``None`` if it never opened.
    """

    saved: bool
    window: xbmcgui.WindowXMLDialog | None


@pytest.fixture(autouse=True)
def _windows(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and default controls of the manager and the windows over it.

    Args:
        kodi: The fake Kodi state.
    """
    for name in (XML_NAME, CHECK_XML_NAME, PICKER_XML_NAME, DATE_XML_NAME):
        root = ET.parse(SKIN_1080I / name).getroot()
        kodi.window_layouts[name] = {
            int(control.get("id", "")): FAKE_CONTROLS.get(control.get("type", ""), xbmcgui.Control)
            for control in root.iter("control")
            if control.get("id")
        }
        kodi.window_default_controls[name] = int(root.findtext("defaultcontrol", default="0"))


@pytest.fixture
def pics(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> dict[str, int]:
    """Register a Source with real files: three images, a clip, and an image whose file is gone.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.

    Returns:
        The record IDs by file name.
    """
    files = ("a.jpg", "b.mp4", "c.jpg", "여행/d.jpg")
    source = make_source({name: b"x" for name in files})
    root = str(source.local_dir)
    ids = add(library_db, *(record(f"{root}/{name}", root) for name in (*files, "gone.jpg")))
    return {key[len(root) + 1 :]: value for key, value in ids.items()}


@pytest.fixture
def root(pics: dict[str, int], kodi: fakekodi.State) -> str:
    """Give the Source root of ``pics``.

    Args:
        pics: The registered pictures.
        kodi: The fake Kodi state.

    Returns:
        The root's path.
    """
    return str(kodi.sources[0].local_dir)


# --- helpers ---------------------------------------------------------------------------------


def _run(kodi: fakekodi.State, public_id: str | None, *events: WindowEvent) -> Run:
    """Open the manager with scripted input; it must close by the end of it.

    Args:
        kodi: The fake Kodi state.
        public_id: The album to edit, or ``None`` for a new one.
        *events: The user's input, in order.

    Returns:
        The result and the manager window, the first window the run opened.
    """
    opened = len(kodi.windows)
    kodi.script_window(*events)
    saved = smart_manager.edit_album(public_id)
    assert not kodi.window_events, "the window closed before all scripted input was used"
    window = kodi.windows[opened] if len(kodi.windows) > opened else None
    return Run(saved, window)


def _window(run: Run) -> xbmcgui.WindowXMLDialog:
    """Give the manager window of a run that opened it.

    Args:
        run: The run.

    Returns:
        The window.
    """
    assert run.window is not None
    return run.window


def _label(window: xbmcgui.WindowXMLDialog, control_id: int) -> str:
    """Give the label of a button or label, as the user reads it.

    Args:
        window: The window.
        control_id: The control.

    Returns:
        The label; empty for a single space, which is how the window blanks a button (Kodi keeps
        a button's text on an empty label).
    """
    text = cast(xbmcgui.ControlLabel, window.getControl(control_id)).getLabel()
    return "" if text == " " else text


def _enabled(window: xbmcgui.WindowXMLDialog, control_id: int) -> bool:
    """Tell whether a control is enabled.

    Args:
        window: The window.
        control_id: The control.

    Returns:
        Its fake state.
    """
    return window.getControl(control_id).fake_enabled


def _visible(window: xbmcgui.WindowXMLDialog, control_id: int) -> bool:
    """Tell whether a control is visible.

    Args:
        window: The window.
        control_id: The control.

    Returns:
        Its fake state.
    """
    return window.getControl(control_id).fake_visible


def _selected(window: xbmcgui.WindowXMLDialog, control_id: int) -> bool:
    """Tell whether a radio button is on.

    Args:
        window: The window.
        control_id: The radio button.

    Returns:
        Whether it is on.
    """
    return cast(xbmcgui.ControlRadioButton, window.getControl(control_id)).isSelected()


def _shown_rows(window: xbmcgui.WindowXMLDialog, category: str) -> list[tuple[str, str, str]]:
    """List the condition rows a category shows.

    Args:
        window: The window.
        category: The category.

    Returns:
        ``(field, operator, value)`` labels of each visible row; ``-`` for a hidden value, and
        an empty field for an album row, which has no field button.
    """
    shown = []
    for row in range(6):
        if not _visible(window, _row(category, row, sm.GROUP)):
            continue
        value = _row(category, row, sm.VALUE)
        shown.append(
            (
                ""
                if category in ("album", "path")
                else _label(window, _row(category, row, sm.FIELD)),
                _label(window, _row(category, row, sm.OPERATOR)),
                _label(window, value) if _visible(window, value) else "-",
            )
        )
    return shown


def _focus(window: xbmcgui.WindowXMLDialog) -> int | None:
    """Give the focused control.

    Args:
        window: The window.

    Returns:
        The control ID; ``None`` if no control has the focus.
    """
    try:
        return window.getFocusId()
    except RuntimeError:  # The fake's way to say no control has the focus.
        return None


def _note(seen: list[object], look: Callable[[xbmcgui.WindowXMLDialog], object]) -> WindowEvent:
    """Make a window event that notes something the open window shows.

    Args:
        seen: Where to note it.
        look: What to note.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note it.

        Args:
            window: The open window.
        """
        seen.append(look(window))

    return event


def _do(action: Callable[[], object]) -> WindowEvent:
    """Make a window event: something else happens while the window is open.

    Args:
        action: What happens.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Do it.

        Args:
            window: The open window.
        """
        action()

    return event


def _answer(method: str, response: object, then: WindowEvent) -> WindowEvent:
    """Make a window event: a click whose dialog the user answers.

    Args:
        method: The ``Dialog`` method the click opens.
        response: The user's answer.
        then: The click.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Script the answer, then click.

        Args:
            window: The open window.
        """
        fakekodi.state.script_dialog(method, response)
        then(window)

    return event


def _radio(control_id: int) -> WindowEvent:
    """Make a window event: OK on a radio button, which Kodi toggles before the click.

    ``CGUIRadioButtonControl::OnAction`` flips its state on ``ACTION_SELECT_ITEM`` (Kodi 20.5 and
    21.3), then the window gets ``onClick``.

    Args:
        control_id: The radio button.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Toggle and click.

        Args:
            window: The open window.
        """
        radio = cast(xbmcgui.ControlRadioButton, window.getControl(control_id))
        radio.setSelected(not radio.isSelected())
        fakekodi.click(control_id)(window)

    return event


def _date(row: int, typed: str, then: int = common.DATE_OK) -> WindowEvent:
    """Make a window event: a date row's value button, then input in the date window it opens.

    The date window takes the input queued after the click; with no regional format set, its
    blocks are year, month, day.

    Args:
        row: The date row.
        typed: The digits clicked on the date window's buttons, in order.
        then: The button that closes it: ``common.DATE_OK`` or ``common.DATE_CANCEL``.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Queue the date window's input before anything else, then click the value.

        Args:
            window: The open window.
        """
        keys = [fakekodi.click(common.DATE_DIGIT + int(digit)) for digit in typed]
        fakekodi.state.window_events.extendleft(reversed([*keys, fakekodi.click(then)]))
        fakekodi.click(_row("date", row, sm.VALUE))(window)

    return event


def _typed(
    click: WindowEvent,
    typed: str,
    then: int = common.DATE_OK,
    seen: list[object] | None = None,
) -> WindowEvent:
    """Make a window event: a click that opens the date window for a number, then input in it.

    Args:
        click: The click that opens it: a day count's value button or the limit.
        typed: The digits clicked on its buttons, in order.
        then: The button that closes it: ``common.DATE_OK`` or ``common.DATE_CANCEL``.
        seen: Where to note its title and line as it opens, as ``(title, line)``; ``None``
            notes nothing.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Queue the date window's input before anything else, then click.

        Args:
            window: The open window.
        """
        keys = [fakekodi.click(common.DATE_DIGIT + int(digit)) for digit in typed]
        if seen is not None:
            heading_and_line = (common.DATE_HEADING, common.DATE_LINE)
            keys.insert(0, _note(seen, lambda w: tuple(_label(w, i) for i in heading_and_line)))
        fakekodi.state.window_events.extendleft(reversed([*keys, fakekodi.click(then)]))
        click(window)

    return event


def _discard() -> WindowEvent:
    """Make a window event: Cancel, the user answering yes to "Discard your changes?".

    Returns:
        The event.
    """
    return _answer("yesno", True, CANCEL)


def _calls(kodi: fakekodi.State, method: str) -> list[dict[str, object]]:
    """List the arguments of the dialog calls of one kind.

    Args:
        kodi: The fake Kodi state.
        method: The ``Dialog`` method.

    Returns:
        The arguments, in call order.
    """
    return [call.args for call in kodi.dialog_calls if call.method == method]


def _notices(kodi: fakekodi.State) -> list[object]:
    """List the notification texts.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The texts, in order.
    """
    return [args["message"] for args in _calls(kodi, "notification")]


def _windows_opened(kodi: fakekodi.State) -> list[str]:
    """List the XML files of the windows opened, in order.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The file names.
    """
    return [window._xml for window in kodi.windows]


def _stored(conn: sqlite3.Connection, public_id: str) -> tuple[str, int | None, SmartQuery | None]:
    """Read a smart album as stored.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        Its name, designated poster and definition.
    """
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    return str(row.name), row.poster_id, smart.load_smart(conn, row.id)


def _user_albums(conn: sqlite3.Connection) -> list[str]:
    """List the user album names.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    return sorted(str(row.name) for row in readmodels.album_rows(conn) if row.type != "system")


def _album(conn: sqlite3.Connection, name: str) -> str:
    """Find a user album's public ID by name.

    Args:
        conn: A library connection.
        name: Its name.

    Returns:
        The public ID.
    """
    (row,) = [row for row in readmodels.album_rows(conn) if row.name == name]
    return row.public_id


def _query(
    conditions: dict[str, list[Condition]] | None = None,
    sort: Sort = TAKEN_ASC,
    limit: int | None = None,
) -> SmartQuery:
    """Build a definition joined by AND, without brackets.

    Args:
        conditions: The conditions by category; ``None`` gives every file (a folder condition
            every record meets), ``{}`` no condition at all (an empty album, T227).
        sort: The sort order.
        limit: The limit.

    Returns:
        The definition.
    """
    return smart_query(conditions, sort, limit)


IMAGES = {"media": [Condition("media_type", "is", "image")]}
# Sort by full path: a.jpg, b.mp4, c.jpg, gone.jpg, 여행/d.jpg.
BY_PATH = _answer("select", 1, fakekodi.click(sm.SORT_FIELD))
# A condition every file meets: "is not empty" (the 7th operator) on the blank folder row's
# ``folder1``, the Source root folder. Without one, a definition is empty (T227).
EVERY_FILE = [_answer("select", 6, fakekodi.click(_row("folder", 0, sm.OPERATOR)))]
AFTER_2024 = Condition("taken", "after", "2024-01-01")


def _is_empty(category: str, row: int = 0) -> WindowEvent:
    """Make a window event: a row becomes a condition without a value, "Is empty".

    Args:
        category: ``date``, ``place`` or ``folder``.
        row: The row.

    Returns:
        The event: the operator list, its "Is empty" picked (date's 4th, the texts' 6th).
    """
    position = 3 if category == "date" else 5
    return _answer("select", position, fakekodi.click(_row(category, row, sm.OPERATOR)))


def _zero_days(row: int) -> list[WindowEvent]:
    """Make the window events of a date row "In the last 0 days", a value the check refuses.

    Args:
        row: The date row.

    Returns:
        The events: the operator, then 0 typed in the date window as the day count.
    """
    return [
        _answer("select", 2, fakekodi.click(_row("date", row, sm.OPERATOR))),
        _typed(fakekodi.click(_row("date", row, sm.VALUE)), "0"),
    ]


# --- opening ---------------------------------------------------------------------------------


def test_new_album_is_named_new_album_with_the_automatic_poster(kodi: fakekodi.State) -> None:
    """A new album starts as ``New Album`` with the automatic poster's icon and ``Check``.

    Args:
        kodi: The fake Kodi state.
    """
    window = _window(_run(kodi, None, CANCEL))

    assert (_label(window, sm.NAME), _label(window, sm.CHECK)) == ("New Album", "Check")
    assert cast(xbmcgui.ControlImage, window.getControl(sm.POSTER)).fake_image == AUTO_POSTER


def test_new_album_shows_a_blank_row_per_category_all_media_and_sorts_by_date_taken(
    kodi: fakekodi.State,
) -> None:
    """A new album shows All, one blank row per category, disabled brackets, taken ascending.

    A disabled bracket has no colour tag of its own: the skin's disabled colour shows.

    Args:
        kodi: The fake Kodi state.
    """
    window = _window(_run(kodi, None, CANCEL))

    assert [_selected(window, sm.MEDIA_RADIOS[m]) for m in ("all", "pictures", "videos")] == [
        True,
        False,
        False,
    ]
    assert [_shown_rows(window, c) for c in ROW_CATEGORIES] == [
        [("Date", "Before", "")],
        [("Country", "Is", "")],
        [("Folder 1", "Is", "")],
        [("", "Is in", "")],
        [("", "are under", "")],
    ]
    brackets = {
        (_label(window, _row(c, 0, sm.ROW_OPEN)), _label(window, _row(c, 0, sm.ROW_CLOSE)))
        for c in ROW_CATEGORIES
    }
    assert brackets == {("(", ")")}
    assert [_label(window, i) for i in (sm.SORT_FIELD, sm.SORT_DIRECTION, sm.LIMIT)] == [
        "Date taken",
        "Ascending",
        "No limit",
    ]


def test_window_opens_with_the_focus_on_the_name(kodi: fakekodi.State) -> None:
    """The focus starts on the name, at the top of the window.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _run(kodi, None, _note(seen, _focus), CANCEL)

    assert seen == [sm.NAME]


def test_stored_album_opens_with_its_name_poster_and_definition(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int], root: str
) -> None:
    """A stored album shows its name, poster, rows, brackets, joins, sort and limit.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
        root: Their Source root.
    """
    family = empty_standard_album(library_db, "가족")
    query = smart_query(
        {
            "date": [AFTER_2024, Condition("added", "within_days", 30)],
            "folder": [Condition("last_folder", "contains", "여행")],
            "album": [Condition("album", "not_in", family)],
        },
        Sort("random", None),
        500,
    )
    query = query._replace(
        categories=(
            query.categories[0],
            query.categories[1]._replace(open=2),
            query.categories[2],
            query.categories[3]._replace(join="or"),
            query.categories[4]._replace(close=2),
            query.categories[5],
        )
    )
    # The poster is in the result: of the pictures, only 여행/d.jpg is in the folder 여행.
    trip = albums.save_smart(library_db, None, "Trip", pics["여행/d.jpg"], query).public_id

    window = _window(_run(kodi, trip, CANCEL))

    assert (_label(window, sm.NAME), _label(window, sm.CHECK)) == ("Trip", "Check")
    poster = cast(xbmcgui.ControlImage, window.getControl(sm.POSTER)).fake_image
    assert poster == f"{root}/여행/d.jpg"
    assert _shown_rows(window, "date") == [
        ("Date taken", "After", "2024-01-01"),
        ("Date added", "In the last N days", "30"),
    ]
    assert _shown_rows(window, "folder") == [("Last folder", "Contains", "여행")]
    assert _shown_rows(window, "album") == [("", "Is not in", "가족")]
    assert (
        _label(window, _row("date", 0, sm.ROW_OPEN)),
        _label(window, _row("date", 1, sm.ROW_CLOSE)),
        _label(window, _row("album", 0, sm.ROW_CLOSE)),
    ) == (AMBER.format("(("), DIM.format(")"), AMBER.format("))"))
    assert _label(window, _ids("folder", sm.JOIN)) == "OR"
    assert [_label(window, i) for i in (sm.SORT_FIELD, sm.SORT_DIRECTION, sm.LIMIT)] == [
        "Random",
        "",
        "500",
    ]


@pytest.mark.parametrize(
    ("field", "shown"),
    [
        ("folder1", "Folder 1"),
        ("folder5", "Folder 5"),
        ("last_folder", "Last folder"),
    ],
)
def test_folder_fields_are_named_by_their_level(
    kodi: fakekodi.State, library_db: sqlite3.Connection, field: str, shown: str
) -> None:
    """The folder levels are numbered from the Source root folder; the last one is named.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        field: The stored field.
        shown: Its label.
    """
    public_id = smart_album(
        library_db, "F", _query({"folder": [Condition(field, "starts_with", "a")]})
    )

    window = _window(_run(kodi, public_id, CANCEL))

    assert _shown_rows(window, "folder") == [(shown, "Starts with", "a")]


def test_unknown_album_says_it_no_longer_exists_without_opening(kodi: fakekodi.State) -> None:
    """An album deleted since the list was read is reported and the window does not open.

    Args:
        kodi: The fake Kodi state.
    """
    run = _run(kodi, "0f0e0d0c-0b0a-4908-8706-050403020100")

    assert (run, _notices(kodi)) == (Run(False, None), ["This album no longer exists."])


def test_standard_album_is_not_opened_by_the_smart_manager(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A standard album's public ID is no smart album: reported as gone, not opened.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    trip = empty_standard_album(library_db, "Trip")

    run = _run(kodi, trip)

    assert (run, _notices(kodi)) == (Run(False, None), ["This album no longer exists."])


def test_damaged_definition_is_reported_without_opening(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A smart album whose definition cannot be read is not opened; a notice says why.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    public_id = user_album(library_db, "Broken", "smart")

    run = _run(kodi, public_id)

    assert (run, _notices(kodi)) == (
        Run(False, None),
        ["This smart album's definition cannot be read, so it cannot be edited."],
    )


def test_definition_with_more_rows_than_shown_is_reported_without_opening(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Seven date conditions do not fit the six rows: a notice names the category, no window.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    rows = [Condition("taken", "after", f"2024-01-0{day}") for day in range(1, 8)]
    public_id = smart_album(library_db, "Seven", _query({"date": rows}))

    run = _run(kodi, public_id)

    assert (run, _notices(kodi)) == (
        Run(False, None),
        ["This smart album has more than 6 conditions in Date, so it cannot be edited here."],
    )


# --- brackets --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("part", "mark"), [(sm.ROW_OPEN, "("), (sm.ROW_CLOSE, ")")], ids=["open", "close"]
)
def test_bracket_cycles_from_none_to_three_and_back(
    kodi: fakekodi.State, part: int, mark: str
) -> None:
    """Each press adds a bracket, shown amber as many times; the fourth goes back to dim.

    Args:
        kodi: The fake Kodi state.
        part: The bracket button.
        mark: Its character.
    """
    press = fakekodi.click(_row("date", 0, part))
    seen: list[object] = []
    look = _note(seen, lambda window: _label(window, _row("date", 0, part)))

    _run(kodi, None, _is_empty("date"), *[e for _ in range(4) for e in (press, look)], _discard())

    assert seen == [
        AMBER.format(mark),
        AMBER.format(mark * 2),
        AMBER.format(mark * 3),
        DIM.format(mark),
    ]


def test_space_on_a_bracket_presses_it(kodi: fakekodi.State) -> None:
    """Space (``ACTION_PAUSE``) on a focused bracket button presses it, as OK does.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    def on_open(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the open bracket.

        Args:
            window: The open window.
        """
        window.setFocusId(_row("date", 0, sm.ROW_OPEN))

    _run(
        kodi,
        None,
        _is_empty("date"),
        on_open,
        SPACE,
        _note(seen, lambda w: _label(w, _row("date", 0, sm.ROW_OPEN))),
        _discard(),
    )

    assert seen == [AMBER.format("(")]


def test_space_elsewhere_presses_nothing(kodi: fakekodi.State) -> None:
    """Space on another control (here ``+``) changes nothing.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    def on_add(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus ``+``.

        Args:
            window: The open window.
        """
        window.setFocusId(_ids("date", sm.ADD))

    _run(kodi, None, on_add, SPACE, _note(seen, lambda w: _shown_rows(w, "date")), CANCEL)

    assert seen == [[("Date", "Before", "")]]


def test_brackets_are_disabled_in_a_category_without_conditions(kodi: fakekodi.State) -> None:
    """Brackets work only where a category has a condition; blank rows and media do not count.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    def look(window: xbmcgui.WindowXMLDialog) -> object:
        """Note which categories' brackets are enabled.

        Args:
            window: The open window.

        Returns:
            The categories whose open and close brackets are both enabled.
        """
        return [
            c
            for c in ROW_CATEGORIES
            if _enabled(window, _row(c, 0, sm.ROW_OPEN))
            and _enabled(window, _row(c, 0, sm.ROW_CLOSE))
        ]

    _run(
        kodi,
        None,
        _note(seen, look),
        _is_empty("folder"),
        _radio(sm.MEDIA_RADIOS["videos"]),
        _note(seen, look),
        _discard(),
    )

    assert seen == [[], ["folder"]]


def test_a_disabled_bracket_does_not_count(kodi: fakekodi.State) -> None:
    """A click that reaches a disabled bracket (a mouse, or a stale press) changes nothing.

    Args:
        kodi: The fake Kodi state.
    """
    window = _window(_run(kodi, None, fakekodi.click(_row("date", 0, sm.ROW_OPEN)), CANCEL))

    assert _label(window, _row("date", 0, sm.ROW_OPEN)) == "("


def _brackets_shown(window: xbmcgui.WindowXMLDialog, category: str) -> list[tuple[bool, bool]]:
    """List which brackets of a category's first three rows are shown.

    Args:
        window: The window.
        category: The row category.

    Returns:
        ``(open shown, close shown)`` per row: the bracket and its row's group are visible.
    """

    def shown(row: int, part: int) -> bool:
        """Tell whether a row control is shown.

        Args:
            row: The row.
            part: The control.

        Returns:
            True if it and its row are visible.
        """
        group = _visible(window, _row(category, row, sm.GROUP))
        return group and _visible(window, _row(category, row, part))

    return [(shown(row, sm.ROW_OPEN), shown(row, sm.ROW_CLOSE)) for row in range(3)]


def test_brackets_show_on_the_first_and_last_row_only(kodi: fakekodi.State) -> None:
    """The open bracket is on the first row, the close bracket on the last row shown.

    One row shows both; with three, the middle row has none; ``-`` on the last moves the close
    bracket up.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    look = _note(seen, lambda w: _brackets_shown(w, "place"))

    _run(
        kodi,
        None,
        look,
        _add("place"),
        _add("place"),
        look,
        fakekodi.click(_row("place", 2, sm.REMOVE)),
        look,
        CANCEL,
    )

    assert seen == [
        [(True, True), (False, False), (False, False)],
        [(True, False), (False, False), (False, True)],
        [(True, False), (False, True), (False, False)],
    ]


def test_a_new_last_row_shows_the_close_bracket_as_set(kodi: fakekodi.State) -> None:
    """With one close bracket set, ``+`` moves it to the new row, amber, and hides the old one.

    Args:
        kodi: The fake Kodi state.
    """
    window = _window(
        _run(
            kodi,
            None,
            _is_empty("folder"),
            fakekodi.click(_row("folder", 0, sm.ROW_CLOSE)),
            _add("folder"),
            _discard(),
        )
    )

    assert _brackets_shown(window, "folder")[:2] == [(True, False), (False, True)]
    assert _label(window, _row("folder", 1, sm.ROW_CLOSE)) == AMBER.format(")")


@pytest.mark.parametrize(
    ("clicked", "shown"),
    [
        (_row("date", 0, sm.ROW_OPEN), (AMBER.format("("), DIM.format(")"))),
        (_row("date", 1, sm.ROW_OPEN), (DIM.format("("), DIM.format(")"))),
        (_row("date", 0, sm.ROW_CLOSE), (DIM.format("("), DIM.format(")"))),
        (_row("date", 1, sm.ROW_CLOSE), (DIM.format("("), AMBER.format(")"))),
    ],
    ids=["first-row-open", "second-row-open", "first-row-close", "last-row-close"],
)
def test_only_a_shown_bracket_takes_a_click(
    kodi: fakekodi.State, clicked: int, shown: tuple[str, str]
) -> None:
    """A mouse click on a hidden bracket (a row's that is not first or last) presses nothing.

    Args:
        kodi: The fake Kodi state.
        clicked: The bracket clicked, with two date rows, the first a condition.
        shown: The labels of the shown brackets after it: the first row's open, the second's
            close.
    """
    window = _window(
        _run(kodi, None, _is_empty("date"), _add("date"), fakekodi.click(clicked), _discard())
    )

    assert (
        _label(window, _row("date", 0, sm.ROW_OPEN)),
        _label(window, _row("date", 1, sm.ROW_CLOSE)),
    ) == shown


def test_a_bracket_losing_its_last_condition_drops_its_colour_and_gets_it_back(
    kodi: fakekodi.State,
) -> None:
    """A set bracket is amber; once the row is blank again it is reset, disabled, untagged.

    A condition again enables it: dimmed for none.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    look = _note(
        seen,
        lambda w: (
            _label(w, _row("folder", 0, sm.ROW_OPEN)),
            _enabled(w, _row("folder", 0, sm.ROW_OPEN)),
        ),
    )
    blank = _answer("select", 0, fakekodi.click(_row("folder", 0, sm.OPERATOR)))

    _run(
        kodi,
        None,
        _is_empty("folder"),
        fakekodi.click(_row("folder", 0, sm.ROW_OPEN)),
        look,
        blank,
        look,
        _is_empty("folder"),
        look,
        _discard(),
    )

    assert seen == [(AMBER.format("("), True), ("(", False), (DIM.format("("), True)]


def test_space_on_a_hidden_bracket_presses_nothing(kodi: fakekodi.State) -> None:
    """Space with a hidden bracket focused (the focus cannot get there in Kodi) does nothing.

    Args:
        kodi: The fake Kodi state.
    """

    def on_hidden(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the second row's open bracket, which is hidden.

        Args:
            window: The open window.
        """
        window.setFocusId(_row("date", 1, sm.ROW_OPEN))

    window = _window(
        _run(kodi, None, _is_empty("date"), _add("date"), on_hidden, SPACE, _discard())
    )

    assert _label(window, _row("date", 0, sm.ROW_OPEN)) == DIM.format("(")


# --- AND/OR ----------------------------------------------------------------------------------


def test_join_toggles_between_and_and_or(kodi: fakekodi.State) -> None:
    """OK on an AND/OR button turns it to OR, then back to AND.

    Args:
        kodi: The fake Kodi state.
    """
    join = fakekodi.click(_ids("place", sm.JOIN))
    seen: list[object] = []
    look = _note(seen, lambda w: _label(w, _ids("place", sm.JOIN)))

    _run(
        kodi,
        None,
        _is_empty("date"),
        _is_empty("place"),
        look,
        join,
        look,
        join,
        look,
        _discard(),
    )

    assert seen == ["AND", "OR", "AND"]


def test_join_is_disabled_in_a_category_without_conditions(kodi: fakekodi.State) -> None:
    """AND/OR works only where its category has a condition; date has none to show.

    Args:
        kodi: The fake Kodi state.
    """
    window = _window(_run(kodi, None, _is_empty("folder"), _discard()))

    assert [_enabled(window, _ids(c, sm.JOIN)) for c in ("place", "folder", "album")] == [
        False,
        True,
        False,
    ]


def test_join_of_the_first_category_with_conditions_is_plain_text(kodi: fakekodi.State) -> None:
    """Every enabled AND/OR has the buttons' text colour: no tag, the first one's neither.

    With place and folder conditions, place is the first with conditions; both AND/OR are
    enabled and untagged, before and after a date condition (user 2026-12-01).

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    joins = [_ids("place", sm.JOIN), _ids("folder", sm.JOIN)]
    look = _note(seen, lambda w: [(_label(w, i), _enabled(w, i)) for i in joins])

    _run(
        kodi,
        None,
        _is_empty("place"),
        _is_empty("folder"),
        look,
        _is_empty("date"),
        look,
        _discard(),
    )

    assert seen == [[("AND", True), ("AND", True)]] * 2


# --- AND/OR between the rows of a category (T235) ----------------------------------------------


def _join_column(window: xbmcgui.WindowXMLDialog, category: str) -> list[tuple[str | None, bool]]:
    """List what each shown row of a category has in its AND/OR and close bracket column.

    Args:
        window: The window.
        category: The row category.

    Returns:
        Per shown row: the AND/OR's label if it is shown and enabled (``None`` if hidden), and
        whether the close bracket is shown.
    """
    column = []
    for row in range(6):
        if not _visible(window, _row(category, row, sm.GROUP)):
            continue
        join = _row(category, row, sm.ROW_JOIN)
        label = _label(window, join) if _visible(window, join) and _enabled(window, join) else None
        column.append((label, _visible(window, _row(category, row, sm.ROW_CLOSE))))
    return column


def _folder_album(conn: sqlite3.Connection, *conditions: Condition) -> str:
    """Store a smart album with folder conditions only.

    Args:
        conn: A library connection.
        *conditions: The folder conditions, with their joins.

    Returns:
        Its public ID.
    """
    return smart_album(conn, "Rows", smart_query({"folder": list(conditions)}))


# Two folder conditions: d.jpg's last folder is 여행; every record has a folder 1 (the root).
IN_TRIP = Condition("last_folder", "contains", "여행")
ANY_FOLDER = Condition("folder1", "not_empty", None)


def test_a_two_row_category_shows_and_on_its_first_row_and_the_close_bracket_on_its_last(
    kodi: fakekodi.State,
) -> None:
    """AND/OR stands where the close bracket would, on every row but the last; one row has none.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        _is_empty("folder"),
        _add("folder"),
        _note(seen, lambda w: [_join_column(w, c) for c in ("folder", "place")]),
        _discard(),
    )

    assert seen == [[[("AND", False), (None, True)], [(None, True)]]]


def test_a_rows_and_or_toggles_between_and_and_or_and_keeps_the_focus(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """OK on a row's AND/OR turns it to OR, then back to AND; the focus stays on it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    album = _folder_album(library_db, IN_TRIP, ANY_FOLDER)
    join = _row("folder", 0, sm.ROW_JOIN)
    seen: list[object] = []
    look = _note(seen, lambda w: (_label(w, join), _focus(w)))

    _run(kodi, album, fakekodi.click(join), look, fakekodi.click(join), look, _discard())

    assert seen == [("OR", join), ("AND", join)]


def test_or_between_rows_widens_the_checked_result_and_is_saved(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """With AND only 여행/d.jpg passes; with OR every file; Save stores the second row's ``or``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures (a.jpg, b.mp4, c.jpg, 여행/d.jpg and gone.jpg, missing).
    """
    album = _folder_album(library_db, IN_TRIP, ANY_FOLDER)
    results: list[object] = []
    heading = _note(results, lambda w: _label(w, common.CHECK_HEADING))

    run = _run(
        kodi,
        album,
        CHECK,
        heading,
        RESULT_CANCEL,
        fakekodi.click(_row("folder", 0, sm.ROW_JOIN)),
        CHECK,
        heading,
        RESULT_OK,
        CHECK,
    )

    assert results == ["Result: 1 items", "Result: 4 items"]
    assert run.saved is True
    stored = _stored(library_db, album)[2]
    assert stored is not None
    assert stored.categories[3].conditions == (IN_TRIP, ANY_FOLDER._replace(join="or"))


def test_switching_the_join_of_a_blank_row_keeps_save(
    kodi: fakekodi.State, stage_album: str
) -> None:
    """The AND/OR before a blank row joins nothing: switching it leaves the result alone.

    Args:
        kodi: The fake Kodi state.
        stage_album: The stored album, two date conditions.
    """
    seen: list[object] = []
    join = _row("date", 1, sm.ROW_JOIN)

    _run(
        kodi,
        stage_album,
        *CHECKED,
        _add("date"),
        fakekodi.click(join),
        _note(seen, lambda w: (_label(w, sm.CHECK), _label(w, join))),
        _discard(),
    )

    assert seen == [("Save", "OR")]


def test_plus_shows_the_former_last_rows_and_and_minus_hides_it_again(
    kodi: fakekodi.State,
) -> None:
    """``+`` gives the old last row its AND and the new row the close bracket; ``-`` undoes it.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    look = _note(seen, lambda w: _join_column(w, "place"))

    _run(
        kodi,
        None,
        look,
        _add("place"),
        look,
        _add("place"),
        look,
        fakekodi.click(_row("place", 2, sm.REMOVE)),
        look,
        CANCEL,
    )

    assert seen == [
        [(None, True)],
        [("AND", False), (None, True)],
        [("AND", False), ("AND", False), (None, True)],
        [("AND", False), (None, True)],
    ]


def test_a_stored_album_shows_its_row_joins(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Rows joined by and, or, and show AND, OR, AND; the first row's own join is not shown.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    album = _folder_album(
        library_db,
        Condition("folder1", "eq", "가족", "or"),
        Condition("folder2", "eq", "2024"),
        Condition("folder3", "eq", "서울", "or"),
        Condition("folder4", "eq", "봄"),
    )

    window = _window(_run(kodi, album, CANCEL))

    assert _join_column(window, "folder") == [
        ("AND", False),
        ("OR", False),
        ("AND", False),
        (None, True),
    ]


@pytest.mark.parametrize("row", [1, 2, 5], ids=["last-row", "beyond", "sixth"])
def test_a_click_on_a_hidden_rows_and_or_presses_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, row: int
) -> None:
    """A mouse click on the last row's AND/OR or a row not shown changes nothing (no discard).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        row: The row whose AND/OR is clicked; the album has two folder rows.
    """
    album = _folder_album(library_db, IN_TRIP, ANY_FOLDER._replace(join="or"))

    window = _window(_run(kodi, album, fakekodi.click(_row("folder", row, sm.ROW_JOIN)), CANCEL))

    assert _join_column(window, "folder") == [("OR", False), (None, True)]
    assert _calls(kodi, "yesno") == []


def test_space_on_a_rows_and_or_presses_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Space presses brackets only: on a row's AND/OR it does nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    album = _folder_album(library_db, IN_TRIP, ANY_FOLDER)
    join = _row("folder", 0, sm.ROW_JOIN)

    def on_join(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the first row's AND/OR.

        Args:
            window: The open window.
        """
        window.setFocusId(join)

    window = _window(_run(kodi, album, on_join, SPACE, CANCEL))

    assert _label(window, join) == "AND"


def test_a_new_value_keeps_the_rows_or(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Typing a new value into a row joined by OR keeps its OR, shown on the row above.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    album = _folder_album(library_db, IN_TRIP._replace(join="or"), IN_TRIP._replace(join="or"))
    seen: list[object] = []

    _run(
        kodi,
        album,
        _answer("input", "서울", fakekodi.click(_row("folder", 1, sm.VALUE))),
        _note(
            seen, lambda w: (_shown_rows(w, "folder")[1], _label(w, _row("folder", 0, sm.ROW_JOIN)))
        ),
        _discard(),
    )

    assert seen == [(("Last folder", "Contains", "서울"), "OR")]


# --- condition rows --------------------------------------------------------------------------


def test_plus_adds_a_row_with_the_first_field_and_operator_and_focuses_it(
    kodi: fakekodi.State,
) -> None:
    """``+`` shows a new row (first field and operator, no value) and moves the focus to it.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    window = _window(
        _run(
            kodi,
            None,
            _add("date"),
            _note(seen, _focus),
            _add("date"),
            _note(seen, _focus),
            CANCEL,
        )
    )

    assert _shown_rows(window, "date") == [("Date", "Before", "")] * 3
    assert seen == [_row("date", 1, sm.FIELD), _row("date", 2, sm.FIELD)]


@pytest.mark.parametrize(
    ("category", "shown", "focused"),
    [
        ("place", ("Country", "Is", ""), 321),
        ("folder", ("Folder 1", "Is", ""), 421),
        ("album", ("", "Is in", ""), 522),
        ("path", ("", "are under", ""), 722),
    ],
)
def test_plus_takes_each_categorys_first_field_and_operator(
    kodi: fakekodi.State, category: str, shown: tuple[str, str, str], focused: int
) -> None:
    """Each category's new row shows its own first field and operator, and takes the focus.

    Album and path rows have no field button: their operator takes the focus.

    Args:
        kodi: The fake Kodi state.
        category: The category.
        shown: The new row.
        focused: The control focused: the new row's field, or a fixed-subject row's operator.
    """
    seen: list[object] = []

    window = _window(_run(kodi, None, _add(category), _note(seen, _focus), CANCEL))

    assert _shown_rows(window, category) == [shown, shown]
    assert seen == [focused]


def test_plus_is_disabled_at_six_rows_and_adds_no_seventh(kodi: fakekodi.State) -> None:
    """Six rows fill a category: ``+`` turns disabled and a seventh press adds nothing.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    look = _note(seen, lambda w: _enabled(w, _ids("folder", sm.ADD)))

    window = _window(
        _run(
            kodi,
            None,
            *[_add("folder")] * 4,
            look,
            _add("folder"),
            look,
            _add("folder"),
            CANCEL,
        )
    )

    assert (seen, len(_shown_rows(window, "folder"))) == ([True, False], 6)


def test_minus_removes_its_row_and_keeps_the_focus_on_the_row_in_its_place(
    kodi: fakekodi.State,
) -> None:
    """``-`` takes its row out; the rows below move up and the focus stays at that position.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    value = _answer("input", "b", fakekodi.click(_row("place", 1, sm.VALUE)))

    window = _window(
        _run(
            kodi,
            None,
            *[_add("place")] * 2,
            value,
            _answer("input", "c", fakekodi.click(_row("place", 2, sm.VALUE))),
            fakekodi.click(_row("place", 0, sm.REMOVE)),
            _note(seen, _focus),
            _discard(),
        )
    )

    assert _shown_rows(window, "place") == [("Country", "Is", "b"), ("Country", "Is", "c")]
    assert seen == [_row("place", 0, sm.FIELD)]


def test_minus_on_a_middle_row_focuses_the_row_moved_into_its_place(kodi: fakekodi.State) -> None:
    """Of three album rows, ``-`` on the second focuses the second again: the former third.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        _add("album"),
        _add("album"),
        fakekodi.click(_row("album", 1, sm.REMOVE)),
        _note(seen, _focus),
        CANCEL,
    )

    assert seen == [_row("album", 1, sm.OPERATOR)]


@pytest.mark.parametrize(
    ("category", "focused"), [("date", 211), ("album", 512)], ids=["date", "album"]
)
def test_minus_on_the_last_row_focuses_the_row_above(
    kodi: fakekodi.State, category: str, focused: int
) -> None:
    """Taking out the bottom row moves the focus to the row now at the bottom.

    Args:
        kodi: The fake Kodi state.
        category: The row category.
        focused: That row's main control: its field, an album row's operator.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        _add(category),
        fakekodi.click(_row(category, 1, sm.REMOVE)),
        _note(seen, _focus),
        _note(seen, lambda w: _visible(w, _row(category, 1, sm.GROUP))),
        CANCEL,
    )

    assert seen == [focused, False]


def test_minus_on_the_last_of_three_rows_focuses_the_second_not_the_first(
    kodi: fakekodi.State,
) -> None:
    """Of three date rows, ``-`` on the third focuses the second (the row now at the bottom).

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        _add("date"),
        _add("date"),
        fakekodi.click(_row("date", 2, sm.REMOVE)),
        _note(seen, _focus),
        CANCEL,
    )

    assert seen == [_row("date", 1, sm.FIELD)]


def test_minus_on_the_only_row_blanks_it_and_resets_the_brackets(kodi: fakekodi.State) -> None:
    """``-`` on the only row puts a blank row in its place, focused; brackets reset, disabled.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    window = _window(
        _run(
            kodi,
            None,
            _is_empty("date"),
            fakekodi.click(_row("date", 0, sm.ROW_OPEN)),
            fakekodi.click(_row("date", 0, sm.REMOVE)),
            _note(seen, _focus),
            CANCEL,
        )
    )

    assert seen == [_row("date", 0, sm.FIELD)]
    assert _shown_rows(window, "date") == [("Date", "Before", "")]
    opening = _row("date", 0, sm.ROW_OPEN)
    assert (_label(window, opening), _enabled(window, opening)) == ("(", False)


def test_minus_on_the_only_place_row_blanks_its_value_button(kodi: fakekodi.State) -> None:
    """``Country is Korea``, then ``-``: the value button no longer shows "Korea" (Tier 2 bug).

    Kodi's ``ControlButton.setLabel("")`` keeps the old text (Kodi 21.3, legacy Control.cpp), so
    the window must blank the button another way.

    Args:
        kodi: The fake Kodi state.
    """
    value = _row("place", 0, sm.VALUE)
    seen: list[object] = []

    _run(
        kodi,
        None,
        _answer("input", "Korea", fakekodi.click(value)),
        _note(seen, lambda w: _label(w, value)),
        fakekodi.click(_row("place", 0, sm.REMOVE)),
        _note(seen, lambda w: _label(w, value)),
        CANCEL,
    )

    assert seen == ["Korea", ""]


def test_minus_on_the_only_place_row_empties_it_and_leaves_no_place_condition(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """With location on, ``-`` on a lone "Country is Korea" empties its value (user 2026-12-01).

    The row stays as Country, Is, no value; place then has no condition: its brackets go back to
    none and turn disabled, and the saved definition has no place condition.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    kodi.settings.update(location_enabled=True, location_geocode=True)
    opening = _row("place", 0, sm.ROW_OPEN)
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        _answer("input", "Korea", fakekodi.click(_row("place", 0, sm.VALUE))),
        fakekodi.click(opening),
        _note(seen, lambda w: _shown_rows(w, "place")),
        fakekodi.click(_row("place", 0, sm.REMOVE)),
        _note(seen, lambda w: _shown_rows(w, "place")),
        _note(seen, lambda w: (_label(w, opening), _enabled(w, opening))),
        *EVERY_FILE,
        *CHECKED,
        CHECK,
    )

    assert seen == [[("Country", "Is", "Korea")], [("Country", "Is", "")], ("(", False)]
    assert run.saved is True
    assert _stored(library_db, _album(library_db, "New Album"))[2] == _query()


def test_minus_on_a_changed_blank_only_row_puts_back_the_first_field(kodi: fakekodi.State) -> None:
    """A lone blank row whose field was changed goes back to the new row's field and operator.

    Args:
        kodi: The fake Kodi state.
    """
    field = _answer("select", 1, fakekodi.click(_row("date", 0, sm.FIELD)))
    seen: list[object] = []

    _run(
        kodi,
        None,
        field,
        _note(seen, lambda w: _shown_rows(w, "date")),
        fakekodi.click(_row("date", 0, sm.REMOVE)),
        _note(seen, lambda w: _shown_rows(w, "date")),
        CANCEL,
    )

    assert seen == [[("Date taken", "Before", "")], [("Date", "Before", "")]]


def test_minus_on_the_new_blank_only_row_changes_nothing(kodi: fakekodi.State) -> None:
    """``-`` on a new album's lone blank row is refused: the row stays, the focus stays on ``-``.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    window = _window(
        _run(
            kodi,
            None,
            fakekodi.click(_row("album", 0, sm.REMOVE)),
            _note(seen, _focus),
            CANCEL,
        )
    )

    assert (seen, _shown_rows(window, "album")) == (
        [_row("album", 0, sm.REMOVE)],
        [("", "Is in", "")],
    )


def test_field_opens_a_list_of_the_categorys_fields(kodi: fakekodi.State) -> None:
    """The field button lists the category's fields, the current one preselected.

    Args:
        kodi: The fake Kodi state.
    """
    field = fakekodi.click(_row("date", 0, sm.FIELD))

    window = _window(_run(kodi, None, _answer("select", 1, field), _discard()))

    assert [(c["heading"], c["list"], c["preselect"]) for c in _calls(kodi, "select")] == [
        ("Date", ["Date", "Date taken", "Date added"], 0)
    ]
    assert _shown_rows(window, "date") == [("Date taken", "Before", "")]


def test_picking_the_date_field_names_the_row_date(kodi: fakekodi.State) -> None:
    """The representative date shows as "Date", the operator and value kept (T236, T239).

    Args:
        kodi: The fake Kodi state.
    """
    op = _answer("select", 1, fakekodi.click(_row("date", 0, sm.OPERATOR)))
    value = _date(0, "20240305")
    taken = _answer("select", 1, fakekodi.click(_row("date", 0, sm.FIELD)))
    field = _answer("select", 0, fakekodi.click(_row("date", 0, sm.FIELD)))

    window = _window(_run(kodi, None, op, value, taken, field, _discard()))

    assert _shown_rows(window, "date") == [("Date", "After", "2024-03-05")]


def test_a_stored_date_taken_row_opens_as_date_taken_and_is_preselected(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A stored ``taken`` condition keeps its field: "Date taken", preselected in the list (T239).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    trip = albums.save_smart(library_db, None, "Trip", None, _query({"date": [AFTER_2024]}))
    field = _answer("select", -1, fakekodi.click(_row("date", 0, sm.FIELD)))

    window = _window(_run(kodi, trip.public_id, field, CANCEL))

    assert _shown_rows(window, "date") == [("Date taken", "After", "2024-01-01")]
    assert [c["preselect"] for c in _calls(kodi, "select")] == [1]


def test_a_new_albums_date_row_is_saved_as_the_representative_date(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """A date typed into the new album's date row is saved as ``rep_date`` before it (T239).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    value = _date(0, "20240305")
    seen: list[object] = []

    run = _run(kodi, None, value, _note(seen, lambda w: _shown_rows(w, "date")), *CHECKED, CHECK)

    assert seen == [[("Date", "Before", "2024-03-05")]]
    assert run.saved is True
    assert _stored(library_db, _album(library_db, "New Album"))[2] == _query(
        {"date": [Condition("rep_date", "before", "2024-03-05")]}
    )


def test_minus_on_a_lone_changed_date_row_puts_back_date_before_and_no_value(
    kodi: fakekodi.State,
) -> None:
    """``Date taken`` / ``After`` / a date, then ``-``: the row is "Date", "Before", blank (T239).

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        _answer("select", 1, fakekodi.click(_row("date", 0, sm.FIELD))),
        _answer("select", 1, fakekodi.click(_row("date", 0, sm.OPERATOR))),
        _date(0, "20240305"),
        _note(seen, lambda w: _shown_rows(w, "date")),
        fakekodi.click(_row("date", 0, sm.REMOVE)),
        _note(seen, lambda w: _shown_rows(w, "date")),
        _discard(),
    )

    assert seen == [[("Date taken", "After", "2024-03-05")], [("Date", "Before", "")]]


@pytest.mark.parametrize(
    ("category", "listed"),
    [
        ("place", ["Country", "City"]),
        (
            "folder",
            ["Folder 1", "Folder 2", "Folder 3", "Folder 4", "Folder 5", "Last folder"],
        ),
    ],
)
def test_representative_date_is_offered_only_for_date_rows(
    kodi: fakekodi.State, category: str, listed: list[str]
) -> None:
    """Place and folder rows list their own fields, never the date fields (T236).

    Args:
        kodi: The fake Kodi state.
        category: A row category other than date.
        listed: Its literal field names.
    """
    field = fakekodi.click(_row(category, 0, sm.FIELD))

    _run(kodi, None, _answer("select", -1, field), _discard())

    assert _calls(kodi, "select")[0]["list"] == listed


def test_folder_field_list_names_every_level(kodi: fakekodi.State) -> None:
    """The folder category offers its five levels and the last folder.

    Args:
        kodi: The fake Kodi state.
    """
    field = fakekodi.click(_row("folder", 0, sm.FIELD))

    _run(kodi, None, _answer("select", -1, field), _discard())

    assert _calls(kodi, "select")[0]["list"] == [
        "Folder 1",
        "Folder 2",
        "Folder 3",
        "Folder 4",
        "Folder 5",
        "Last folder",
    ]


@pytest.mark.parametrize(
    ("category", "heading", "listed"),
    [
        (
            "date",
            "Date",
            ["Before", "After", "In the last N days", "Is empty", "Is not empty"],
        ),
        (
            "place",
            "Country",
            [
                "Is",
                "Is not",
                "Contains",
                "Does not contain",
                "Starts with",
                "Is empty",
                "Is not empty",
            ],
        ),
        ("album", "Album", ["Is in", "Is not in"]),
        ("path", "Items", ["are under", "are in"]),
    ],
)
def test_operator_opens_a_list_of_the_categorys_operators(
    kodi: fakekodi.State, category: str, heading: str, listed: list[str]
) -> None:
    """The operator button lists the category's operators under the field's name.

    Args:
        kodi: The fake Kodi state.
        category: The category.
        heading: The field's name.
        listed: The operators.
    """
    op = fakekodi.click(_row(category, 0, sm.OPERATOR))

    _run(kodi, None, _answer("select", -1, op), _discard())

    assert [(c["heading"], c["list"], c["preselect"]) for c in _calls(kodi, "select")] == [
        (heading, listed, 0)
    ]


def test_path_value_uses_the_picker_and_front_truncates_its_result(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The path value calls the seam and keeps the last 35 columns after an ellipsis.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    chosen = "/0123456789/abcdefghijklmnopqrstuvwxyz"
    currents: list[str | None] = []

    def choose(current: str | None) -> str | None:
        """Return a generated identity-key path while recording the current value.

        Args:
            current: The row's current path.

        Returns:
            The chosen path.
        """
        currents.append(current)
        return chosen

    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", choose)

    window = _window(_run(kodi, None, fakekodi.click(_row("path", 0, sm.VALUE)), _discard()))

    assert currents == [None]
    assert _shown_rows(window, "path") == [("", "are under", "…bcdefghijklmnopqrstuvwxyz")]


def test_cancelled_path_picker_leaves_a_blank_row_blank(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder window closed without a choice stores nothing in a blank path row.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", lambda current: None)

    run = _run(kodi, None, fakekodi.click(_row("path", 0, sm.VALUE)), CANCEL)

    assert _shown_rows(_window(run), "path") == [("", "are under", "")]
    assert run.saved is False


def test_path_value_label_hides_credentials(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path that carried user info is shown redacted, never with the password.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(
        smart_manager.folder_picker, "choose_folder", lambda current: "smb://user:secret@nas/사진"
    )

    window = _window(_run(kodi, None, fakekodi.click(_row("path", 0, sm.VALUE)), _discard()))

    assert _shown_rows(window, "path") == [("", "are under", "smb://<CRED>@nas/사진")]


def test_cancelled_path_picker_keeps_the_stored_path(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A picker result of ``None`` must not blank or otherwise store the path.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = "/사진/기존"
    public_id = smart_album(
        library_db, "Path", _query({"path": [Condition("items", "under", path)]})
    )
    currents: list[str | None] = []

    def cancel(current: str | None) -> str | None:
        """Cancel while recording the value offered to the picker.

        Args:
            current: The current path.

        Returns:
            ``None`` to cancel.
        """
        currents.append(current)
        return None

    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", cancel)

    window = _window(_run(kodi, public_id, fakekodi.click(_row("path", 0, sm.VALUE)), CANCEL))

    assert currents == [path]
    assert _shown_rows(window, "path") == [("", "are under", path)]


def test_path_brackets_joins_plus_and_minus_use_the_row_controls(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The path category drives its bracket, category join, row join, ``+`` and ``-`` controls.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", lambda current: "/사진")
    seen: list[object] = []

    window = _window(
        _run(
            kodi,
            None,
            fakekodi.click(_row("path", 0, sm.VALUE)),
            fakekodi.click(_row("path", 0, sm.ROW_OPEN)),
            fakekodi.click(_ids("path", sm.JOIN)),
            _add("path"),
            fakekodi.click(_row("path", 0, sm.ROW_JOIN)),
            _note(
                seen,
                lambda w: (
                    _label(w, _row("path", 0, sm.ROW_OPEN)),
                    _label(w, _ids("path", sm.JOIN)),
                    _label(w, _row("path", 0, sm.ROW_JOIN)),
                ),
            ),
            fakekodi.click(_row("path", 1, sm.REMOVE)),
            _discard(),
        )
    )

    assert seen == [(AMBER.format("("), "OR", "OR")]
    assert _shown_rows(window, "path") == [("", "are under", "/사진")]


def test_path_in_disables_only_the_limit_until_the_operator_changes_back(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit greys out for ``in`` and returns for ``under``; the sort stays selectable.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", lambda current: "/사진")
    operator = fakekodi.click(_row("path", 0, sm.OPERATOR))
    seen: list[object] = []

    def states(window: xbmcgui.WindowXMLDialog) -> list[bool]:
        """Read whether the sort and limit controls are enabled.

        Args:
            window: The manager window.

        Returns:
            The enabled states of sort field, direction and limit.
        """
        return [_enabled(window, i) for i in (sm.SORT_FIELD, sm.SORT_DIRECTION, sm.LIMIT)]

    _run(
        kodi,
        None,
        _answer("select", 1, operator),
        fakekodi.click(_row("path", 0, sm.VALUE)),
        _note(seen, states),
        _answer("select", 0, operator),
        _note(seen, states),
        _discard(),
    )

    assert seen == [[True, True, False], [True, True, True]]


@pytest.mark.parametrize("op", [3, 4], ids=["empty", "not-empty"])
def test_empty_and_not_empty_hide_the_value(kodi: fakekodi.State, op: int) -> None:
    """``Is empty`` and ``Is not empty`` take no value: the value button is hidden.

    Args:
        kodi: The fake Kodi state.
        op: The operator's position in the list.
    """
    choose = _answer("select", op, fakekodi.click(_row("date", 0, sm.OPERATOR)))
    seen: list[object] = []

    _run(
        kodi,
        None,
        _note(seen, lambda w: _visible(w, _row("date", 0, sm.VALUE))),
        choose,
        _note(seen, lambda w: _visible(w, _row("date", 0, sm.VALUE))),
        _discard(),
    )

    assert seen == [True, False]


def test_an_operator_with_another_input_clears_the_value(kodi: fakekodi.State) -> None:
    """From a date to a day count the value goes; between two date operators it stays.

    Args:
        kodi: The fake Kodi state.
    """
    date = _date(0, "20240305")
    op = fakekodi.click(_row("date", 0, sm.OPERATOR))
    seen: list[object] = []
    look = _note(seen, lambda w: _shown_rows(w, "date"))

    _run(
        kodi,
        None,
        date,
        _answer("select", 1, op),
        look,
        _answer("select", 2, op),
        look,
        _discard(),
    )

    assert seen == [
        [("Date", "After", "2024-03-05")],
        [("Date", "In the last N days", "")],
    ]


def test_cancelled_lists_change_nothing(kodi: fakekodi.State) -> None:
    """Back in the field or operator list keeps the row as it was.

    Args:
        kodi: The fake Kodi state.
    """
    field = _answer("select", -1, fakekodi.click(_row("date", 0, sm.FIELD)))
    op = _answer("select", -1, fakekodi.click(_row("date", 0, sm.OPERATOR)))

    window = _window(_run(kodi, None, field, op, _discard()))

    assert _shown_rows(window, "date") == [("Date", "Before", "")]


def test_date_value_opens_the_date_window_on_the_current_date(kodi: fakekodi.State) -> None:
    """The picked date lands on the row as ``YYYY-MM-DD``; the window opens again on it.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    line = _note(seen, lambda w: _label(w, common.DATE_LINE))

    def reopen(window: xbmcgui.WindowXMLDialog) -> None:
        """Open the date window again, note its date line, and cancel it.

        Args:
            window: The manager.
        """
        fakekodi.state.window_events.extendleft([fakekodi.click(common.DATE_CANCEL), line])
        fakekodi.click(_row("date", 0, sm.VALUE))(window)

    window = _window(_run(kodi, None, _date(0, "20240305"), reopen, _discard()))

    assert seen == ["[COLOR FF12B2E7]2024[/COLOR]-03-05"]
    assert _shown_rows(window, "date") == [("Date", "Before", "2024-03-05")]
    assert _windows_opened(kodi) == [XML_NAME, DATE_XML_NAME, DATE_XML_NAME]


@pytest.mark.parametrize(
    ("field", "title"),
    [(0, "Date (YYYY-MM-DD)"), (1, "Date taken (YYYY-MM-DD)"), (2, "Date added (YYYY-MM-DD)")],
    ids=["date", "taken", "added"],
)
def test_date_window_is_headed_by_the_rows_field_and_the_format(
    kodi: fakekodi.State, field: int, title: str
) -> None:
    """The date window's title is the row's field name and the format (T236, T238, T239).

    Args:
        kodi: The fake Kodi state.
        field: The field's position in the field list.
        title: The date window's title.
    """
    seen: list[object] = []
    pick_field = _answer("select", field, fakekodi.click(_row("date", 0, sm.FIELD)))

    def value(window: xbmcgui.WindowXMLDialog) -> None:
        """Open the date window, note its title, and cancel it.

        Args:
            window: The manager.
        """
        heading = _note(seen, lambda w: _label(w, common.DATE_HEADING))
        fakekodi.state.window_events.extendleft([fakekodi.click(common.DATE_CANCEL), heading])
        fakekodi.click(_row("date", 0, sm.VALUE))(window)

    _run(kodi, None, pick_field, value, _discard())

    assert seen == [title]


def test_date_window_starts_on_the_devices_local_today_for_a_row_without_a_date(
    kodi: fakekodi.State,
) -> None:
    """A blank date row opens on today in the device's time zone: OK puts that date on it.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("KST-9")
    kodi.set_time(1717272000.0)  # 2024-06-01 20:00:00 UTC, 2024-06-02 05:00 in Seoul

    window = _window(_run(kodi, None, _date(0, ""), _discard()))

    assert _shown_rows(window, "date") == [("Date", "Before", "2024-06-02")]


def test_cancelling_the_date_window_keeps_the_row_and_the_save_stage(
    kodi: fakekodi.State, stage_album: str
) -> None:
    """Cancel in the date window, after typing, changes nothing: the row and Save stay.

    Args:
        kodi: The fake Kodi state.
        stage_album: The stored album, its first date row "Date taken" after 2024-01-01.
    """
    seen: list[object] = []
    look = _note(seen, lambda w: (_label(w, sm.CHECK), _shown_rows(w, "date")[0]))
    back = _date(0, "1999", then=common.DATE_CANCEL)

    _run(kodi, stage_album, *CHECKED, look, back, look, CANCEL)

    assert seen == [("Save", ("Date taken", "After", "2024-01-01"))] * 2


# --- the date row's button in the regional format (T240) -------------------------------------

DMY = {"dateshortraw": "DD/MM/YYYY"}
DATE_ACCENT = "[COLOR FF12B2E7]{}[/COLOR]"


@pytest.mark.parametrize(
    ("regions", "typed", "shown"),
    [
        (DMY, "05032024", "05/03/2024"),
        ({"dateshortraw": "YYYY-MM-DD"}, "20240305", "2024-03-05"),
        ({"dateshortraw": "MM/DD/YYYY"}, "03052024", "03/05/2024"),
        ({"dateshortraw": "D. M. YYYY"}, "05032024", "05. 03. 2024"),
        ({"dateshort": "%d/%m/%Y"}, "05032024", "05/03/2024"),
        ({}, "20240305", "2024-03-05"),
    ],
    ids=["kodi21-dmy", "kodi21-iso", "kodi21-mdy", "kodi21-dotted", "kodi20-strftime", "none"],
)
def test_a_picked_date_shows_on_the_button_in_the_regional_format(
    kodi: fakekodi.State, regions: dict[str, str], typed: str, shown: str
) -> None:
    """The value button shows 2024-03-05 as the date window does, typed in its block order.

    Args:
        kodi: The fake Kodi state.
        regions: Kodi's regional settings ``getRegion`` answers.
        typed: The digits typed in the date window, in its block order.
        shown: The button's text.
    """
    kodi.regions.update(regions)

    window = _window(_run(kodi, None, _date(0, typed), _discard()))

    assert _shown_rows(window, "date") == [("Date", "Before", shown)]


def test_a_stored_albums_dates_open_in_the_regional_format_and_day_counts_stay_plain(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A stored album's date rows show their dates as ``DD/MM/YYYY``; a day count stays "30".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    kodi.regions.update(DMY)
    rows = [
        AFTER_2024,
        Condition("added", "before", "2030-12-31"),
        Condition("added", "within_days", 30),
    ]
    trip = albums.save_smart(library_db, None, "Trip", None, _query({"date": rows})).public_id

    window = _window(_run(kodi, trip, CANCEL))

    assert _shown_rows(window, "date") == [
        ("Date taken", "After", "01/01/2024"),
        ("Date added", "Before", "31/12/2030"),
        ("Date added", "In the last N days", "30"),
    ]


def test_text_and_album_values_that_look_like_dates_show_as_they_are(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Only date rows take the regional format: a folder text and an album name are kept.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    kodi.regions.update(DMY)
    named = empty_standard_album(library_db, "2024-03-05")
    query = _query(
        {
            "folder": [Condition("last_folder", "contains", "2024-03-05")],
            "album": [Condition("album", "in", named)],
        }
    )
    trip = albums.save_smart(library_db, None, "Trip", None, query).public_id

    window = _window(_run(kodi, trip, CANCEL))

    assert _shown_rows(window, "folder") == [("Last folder", "Contains", "2024-03-05")]
    assert _shown_rows(window, "album") == [("", "Is in", "2024-03-05")]


def test_cancelling_the_date_window_keeps_the_regional_text(
    kodi: fakekodi.State, stage_album: str
) -> None:
    """Cancel in the date window after typing leaves the button's regional text as it was.

    Args:
        kodi: The fake Kodi state.
        stage_album: The stored album, its first date row "Date taken" after 2024-01-01.
    """
    kodi.regions.update(DMY)
    seen: list[object] = []
    look = _note(seen, lambda w: _shown_rows(w, "date")[0])

    _run(kodi, stage_album, look, _date(0, "1999", then=common.DATE_CANCEL), look, CANCEL)

    assert seen == [("Date taken", "After", "01/01/2024")] * 2


def _date_window_look(seen: list[object]) -> WindowEvent:
    """Make a window event: note the button, open the date window, note its title and line.

    Args:
        seen: Where to note them: the button's text, then the date window's title and line.

    Returns:
        The event; the date window is cancelled.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the button, then open the date window over the manager.

        Args:
            window: The manager.
        """
        seen.append(_label(window, _row("date", 0, sm.VALUE)))
        look = _note(seen, lambda w: (_label(w, common.DATE_HEADING), _label(w, common.DATE_LINE)))
        fakekodi.state.window_events.extendleft([fakekodi.click(common.DATE_CANCEL), look])
        fakekodi.click(_row("date", 0, sm.VALUE))(window)

    return event


def test_the_date_window_starts_on_the_rows_date_in_the_buttons_format(
    kodi: fakekodi.State,
) -> None:
    """The button and the date window opened from it show the same date in the same format.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.regions.update(DMY)
    seen: list[object] = []

    _run(kodi, None, _date(0, "05032024"), _date_window_look(seen), _discard())

    assert seen == [
        "05/03/2024",
        ("Date (DD/MM/YYYY)", f"{DATE_ACCENT.format('05')}/03/2024"),
    ]


def test_the_date_window_keeps_the_managers_format_when_kodi_changes_meanwhile(
    kodi: fakekodi.State,
) -> None:
    """The format read as the manager opened is the date window's too, whatever Kodi says later.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.regions.update(DMY)
    seen: list[object] = []
    switch = _do(lambda: kodi.regions.update({"dateshortraw": "MM/DD/YYYY"}))

    window = _window(
        _run(kodi, None, switch, _date(0, "05032024"), _date_window_look(seen), _discard())
    )

    assert seen == [
        "05/03/2024",
        ("Date (DD/MM/YYYY)", f"{DATE_ACCENT.format('05')}/03/2024"),
    ]
    assert _shown_rows(window, "date") == [("Date", "Before", "05/03/2024")]


@pytest.mark.parametrize(
    ("regions", "queries"),
    [
        (DMY, ["dateshortraw"]),
        ({"dateshort": "%d/%m/%Y"}, ["dateshortraw", "dateshort"]),
    ],
    ids=["kodi21", "kodi20"],
)
def test_the_regional_format_is_read_once_per_manager_open(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    regions: dict[str, str],
    queries: list[str],
) -> None:
    """Three date rows, two picked dates, an operator change, ``+`` and ``-``: one reading.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        regions: Kodi's regional settings ``getRegion`` answers.
        queries: The ``getRegion`` queries the whole run makes.
    """
    kodi.regions.update(regions)
    rows = [
        AFTER_2024,
        Condition("added", "before", "2030-12-31"),
        Condition("taken", "before", "2024-06-01"),
    ]
    trip = albums.save_smart(library_db, None, "Trip", None, _query({"date": rows})).public_id
    edits = [
        _date(0, "05032024"),
        _date(1, "06032024"),
        _answer("select", 1, fakekodi.click(_row("date", 2, sm.OPERATOR))),
        _add("date"),
        fakekodi.click(_row("date", 3, sm.REMOVE)),
    ]

    window = _window(_run(kodi, trip, *edits, _discard()))

    assert kodi.region_queries == queries
    assert [value for _, _, value in _shown_rows(window, "date")] == [
        "05/03/2024",
        "06/03/2024",
        "01/06/2024",
    ]


def test_a_picked_date_is_stored_as_iso_while_the_button_shows_the_regional_text(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """``DD/MM/YYYY`` is only shown: the saved definition and its database row hold 2024-03-05.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    kodi.regions.update(DMY)
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        _date(0, "05032024"),
        _note(seen, lambda w: _shown_rows(w, "date")),
        *CHECKED,
        CHECK,
    )

    assert (run.saved, seen) == (True, [[("Date", "Before", "05/03/2024")]])
    assert _stored(library_db, _album(library_db, "New Album"))[2] == _query(
        {"date": [Condition("rep_date", "before", "2024-03-05")]}
    )
    stored = library_db.execute("SELECT field, op, value FROM smart_condition").fetchall()
    # The value column holds the value as JSON: the ISO text in quotes.
    assert [tuple(row) for row in stored] == [("rep_date", "before", '"2024-03-05"')]


@pytest.mark.parametrize(
    ("regions", "typed"),
    [(DMY, "05032024"), ({"dateshortraw": "YYYY-MM-DD"}, "20240305"), ({}, "20240305")],
    ids=["dmy", "iso", "none"],
)
def test_check_and_save_do_not_depend_on_the_display_format(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    regions: dict[str, str],
    typed: str,
) -> None:
    """The same date picked in any display format gives the same result and the same definition.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        regions: Kodi's regional settings ``getRegion`` answers.
        typed: 2024-03-05, typed in the date window's block order.
    """
    kodi.regions.update(regions)
    files = ("a.jpg", "b.jpg", "늦게.jpg")
    root = str(make_source({name: b"x" for name in files}).local_dir)
    # Added after every capture time, so the capture times are the representative dates: a later
    # one would not be valid (PRD §7.2, T269).
    added = "2024-08-01 00:00:00"
    add(
        library_db,
        record(f"{root}/a.jpg", root, taken_at="2024-03-04 23:59:59", added_at=added),
        record(f"{root}/b.jpg", root, taken_at="2024-03-06 00:00:00", added_at=added),
        record(f"{root}/늦게.jpg", root, taken_at="2024-07-01 00:00:00", added_at=added),
    )
    seen: list[object] = []
    after = _answer("select", 1, fakekodi.click(_row("date", 0, sm.OPERATOR)))
    result = _note(seen, lambda w: _label(w, common.CHECK_HEADING))

    run = _run(kodi, None, after, _date(0, typed), CHECK, result, RESULT_OK, CHECK)

    assert (run.saved, seen) == (True, ["Result: 2 items"])
    assert _stored(library_db, _album(library_db, "New Album"))[2] == _query(
        {"date": [Condition("rep_date", "after", "2024-03-05")]}
    )


IN_THE_LAST = _answer("select", 2, fakekodi.click(_row("date", 0, sm.OPERATOR)))
DAYS = fakekodi.click(_row("date", 0, sm.VALUE))


def test_days_value_opens_the_date_window_as_a_day_count(kodi: fakekodi.State) -> None:
    """``In the last N days`` takes its count in the date window titled "Days", not Kodi's pad.

    It opens empty on a new row; the picked count lands on the row as the plain number; the
    window opens again on it; a count typed and cancelled there keeps it. (The fake has no
    ``Dialog.numeric``: a call to Kodi's pad would fail the test.)

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    look = _typed(DAYS, "5", common.DATE_CANCEL, seen)

    window = _window(_run(kodi, None, IN_THE_LAST, look, _typed(DAYS, "30"), look, _discard()))

    assert seen == [("Days", DATE_ACCENT.format("")), ("Days", DATE_ACCENT.format("30"))]
    assert _shown_rows(window, "date") == [("Date", "In the last N days", "30")]
    assert _windows_opened(kodi) == [XML_NAME, *[DATE_XML_NAME] * 3]


def test_ok_on_an_empty_days_window_leaves_the_row_without_a_value(kodi: fakekodi.State) -> None:
    """OK without typing on a row without a count changes nothing: the value stays empty.

    Args:
        kodi: The fake Kodi state.
    """
    window = _window(_run(kodi, None, IN_THE_LAST, _typed(DAYS, ""), _discard()))

    assert _shown_rows(window, "date") == [("Date", "In the last N days", "")]


def test_a_picked_day_count_is_stored_as_a_number(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """30 typed in the date window is saved as the number 30, in the definition and the database.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    run = _run(kodi, None, IN_THE_LAST, _typed(DAYS, "30"), *CHECKED, CHECK)

    assert run.saved
    assert _stored(library_db, _album(library_db, "New Album"))[2] == _query(
        {"date": [Condition("rep_date", "within_days", 30)]}
    )
    stored = library_db.execute("SELECT field, op, value FROM smart_condition").fetchall()
    # The value column holds the value as JSON: a number, without quotes.
    assert [tuple(row) for row in stored] == [("rep_date", "within_days", "30")]


@pytest.mark.parametrize("category", ["place", "folder"])
def test_text_value_opens_the_keyboard_and_keeps_cjk_text(
    kodi: fakekodi.State, category: str
) -> None:
    """Text is typed on the keyboard, CJK included; cancel (or nothing typed) keeps it.

    Args:
        kodi: The fake Kodi state.
        category: The text category.
    """
    value = fakekodi.click(_row(category, 0, sm.VALUE))

    window = _window(
        _run(
            kodi,
            None,
            _answer("input", "가족 「제주」", value),
            _answer("input", "", value),
            _discard(),
        )
    )

    assert [(c["type"], c["defaultt"]) for c in _calls(kodi, "input")] == [
        (0, ""),
        (0, "가족 「제주」"),
    ]
    assert _shown_rows(window, category)[0][2] == "가족 「제주」"


def test_album_value_lists_user_albums_but_the_edited_one(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The album value is picked from the user albums by name, without system albums or itself.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Zoo")
    empty_standard_album(library_db, "가족")
    edited = smart_album(library_db, "Self", _query())
    value = fakekodi.click(_row("album", 0, sm.VALUE))

    window = _window(_run(kodi, edited, _answer("select", 1, value), _discard()))

    assert [(c["heading"], c["list"]) for c in _calls(kodi, "select")] == [
        ("Album", ["Zoo", "가족"])
    ]
    assert _shown_rows(window, "album") == [("", "Is in", "가족")]


def test_album_value_list_cancelled_changes_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Back in the album list keeps the value.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Zoo")
    value = fakekodi.click(_row("album", 0, sm.VALUE))

    window = _window(_run(kodi, None, _answer("select", -1, value), _discard()))

    assert _shown_rows(window, "album") == [("", "Is in", "")]


# --- media -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("media", "leave"),
    [("pictures", _discard()), ("videos", _discard()), ("all", CANCEL)],
    ids=["pictures", "videos", "all"],
)
def test_media_radio_turns_on_the_choice_only(
    kodi: fakekodi.State, media: str, leave: WindowEvent
) -> None:
    """OK on a media radio turns it on and the others off, whatever Kodi toggled.

    Back to All is the album as it opened, so leaving asks nothing then.

    Args:
        kodi: The fake Kodi state.
        media: The choice.
        leave: How the user leaves.
    """
    events = [_radio(sm.MEDIA_RADIOS["videos"]), _radio(sm.MEDIA_RADIOS[media])]

    window = _window(_run(kodi, None, *events, leave))

    assert {m: _selected(window, i) for m, i in sm.MEDIA_RADIOS.items()} == {
        m: m == media for m in sm.MEDIA_RADIOS
    }


def test_media_radio_pressed_again_stays_on(kodi: fakekodi.State) -> None:
    """OK on the radio already on keeps it on (Kodi turned it off before the click).

    Args:
        kodi: The fake Kodi state.
    """
    window = _window(_run(kodi, None, _radio(sm.MEDIA_RADIOS["all"]), CANCEL))

    assert _selected(window, sm.MEDIA_RADIOS["all"]) is True


# --- location settings ------------------------------------------------------------------------

PLACE_CONTROLS = [
    _row("place", 0, sm.ROW_OPEN),
    _row("place", 0, sm.ROW_CLOSE),
    _ids("place", sm.JOIN),
    _ids("place", sm.ADD),
    _row("place", 0, sm.FIELD),
    _row("place", 0, sm.OPERATOR),
    _row("place", 0, sm.VALUE),
    _row("place", 0, sm.REMOVE),
]


@pytest.mark.parametrize(
    ("enabled", "geocode"),
    [(True, True), (False, True), (True, False), (False, False)],
    ids=["location-on", "location-off", "geocode-off", "both-off"],
)
def test_place_is_edited_the_same_whatever_the_location_settings(
    kodi: fakekodi.State, library_db: sqlite3.Connection, enabled: bool, geocode: bool
) -> None:
    """Place is never disabled (user 2026-12-01): the library may hold places of earlier scans.

    Its stored row and brackets show enabled and amber; its value, ``+``, brackets and AND/OR
    work as with location on.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        enabled: The ``location_enabled`` setting.
        geocode: The ``location_geocode`` setting.
    """
    kodi.settings.update(location_enabled=enabled, location_geocode=geocode)
    query = _query({"place": [Condition("city", "eq", "Seoul")]})
    place = query.categories[2]._replace(open=1, close=1)
    query = query._replace(categories=(*query.categories[:2], place, *query.categories[3:]))
    public_id = smart_album(library_db, "Seoul", query)
    opening = _row("place", 0, sm.ROW_OPEN)
    seen: list[object] = []

    _run(
        kodi,
        public_id,
        _note(seen, lambda w: [_enabled(w, i) for i in PLACE_CONTROLS]),
        _note(seen, lambda w: (_label(w, opening), _label(w, _row("place", 0, sm.ROW_CLOSE)))),
        _answer("input", "부산", fakekodi.click(_row("place", 0, sm.VALUE))),
        _add("place"),
        fakekodi.click(opening),
        fakekodi.click(_ids("place", sm.JOIN)),
        _note(seen, lambda w: _shown_rows(w, "place")),
        _note(seen, lambda w: (_label(w, opening), _label(w, _ids("place", sm.JOIN)))),
        _discard(),
    )

    assert seen == [
        [True] * 8,
        (AMBER.format("("), AMBER.format(")")),
        [("City", "Is", "부산"), ("Country", "Is", "")],
        (AMBER.format("(("), "OR"),
    ]


# --- sort and limit --------------------------------------------------------------------------


def test_sort_field_lists_the_sort_fields_and_random_disables_the_direction(
    kodi: fakekodi.State,
) -> None:
    """The sort field is picked from a list; random has no direction, so it is disabled.

    Args:
        kodi: The fake Kodi state.
    """
    offered = ["File name", "Full path", "Date", "Date added", "Date taken", "Random"]
    sort = fakekodi.click(sm.SORT_FIELD)
    seen: list[object] = []
    look = _note(
        seen,
        lambda w: (
            _label(w, sm.SORT_FIELD),
            _label(w, sm.SORT_DIRECTION),
            _enabled(w, sm.SORT_DIRECTION),
        ),
    )

    _run(kodi, None, _answer("select", 5, sort), look, _answer("select", 0, sort), look, _discard())

    assert [(c["heading"], c["list"], c["preselect"]) for c in _calls(kodi, "select")] == [
        ("Sort", offered, 4),
        ("Sort", offered, 5),
    ]
    assert seen == [("Random", "", False), ("File name", "Ascending", True)]


def test_direction_toggles_between_ascending_and_descending(kodi: fakekodi.State) -> None:
    """OK on the direction turns it to descending, then back.

    Args:
        kodi: The fake Kodi state.
    """
    direction = fakekodi.click(sm.SORT_DIRECTION)
    seen: list[object] = []
    look = _note(seen, lambda w: _label(w, sm.SORT_DIRECTION))

    _run(kodi, None, direction, look, direction, look, _discard())

    assert seen == ["Descending", "Ascending"]


LIMIT = fakekodi.click(sm.LIMIT)
# OK on a set limit: the list "Change limit", "No limit".
CHANGE_LIMIT, NO_LIMIT = 0, 1


def _limit_choice(choice: int, then: WindowEvent = LIMIT) -> WindowEvent:
    """Make a window event: OK on a set limit, the user picking in its list.

    Args:
        choice: ``CHANGE_LIMIT``, ``NO_LIMIT`` or ``-1`` to close the list.
        then: The click, with any later answer scripted.

    Returns:
        The event.
    """
    return _answer("select", choice, then)


@pytest.fixture
def limited(library_db: sqlite3.Connection, kodi: fakekodi.State) -> str:
    """Store a valid album with the limit 250.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.

    Returns:
        Its public ID.
    """
    return smart_album(library_db, "Limited", _query(limit=250))


def _limit_and_stage(seen: list[object]) -> WindowEvent:
    """Make a window event noting the limit's label and the Check/Save label.

    Args:
        seen: Where to note them.

    Returns:
        The event.
    """
    return _note(seen, lambda w: (_label(w, sm.LIMIT), _label(w, sm.CHECK)))


def test_limit_without_one_opens_the_number_window_at_once_empty(kodi: fakekodi.State) -> None:
    """With no limit, OK on it opens the date window titled "Limit", empty; 250 typed is the limit.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    look = _note(seen, lambda w: _label(w, sm.LIMIT))

    _run(kodi, None, _typed(LIMIT, "250", seen=seen), look, _discard())

    assert seen == [("Limit", DATE_ACCENT.format("")), "250"]
    assert (_calls(kodi, "select"), _windows_opened(kodi)) == ([], [XML_NAME, DATE_XML_NAME])


@pytest.mark.parametrize(
    ("typed", "then"),
    [("", common.DATE_OK), ("25", common.DATE_CANCEL)],
    ids=["ok-on-empty", "cancel"],
)
def test_empty_or_cancelled_number_window_without_a_limit_changes_nothing(
    kodi: fakekodi.State, typed: str, then: int
) -> None:
    """OK on the empty line, or Cancel after typing, leaves no limit and the Save stage.

    Args:
        kodi: The fake Kodi state.
        typed: The digits typed.
        then: How the window is closed.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        *EVERY_FILE,
        *CHECKED,
        _typed(LIMIT, typed, then),
        _limit_and_stage(seen),
        _discard(),
    )

    assert seen == [("No limit", "Save")]


def test_set_limit_asks_whether_to_change_it_or_have_none(
    kodi: fakekodi.State, limited: str
) -> None:
    """OK on the limit 250 lists "Change limit" and "No limit" under "Limit" first.

    Args:
        kodi: The fake Kodi state.
        limited: The stored album.
    """
    _run(kodi, limited, _limit_choice(-1), CANCEL)

    assert [(c["heading"], c["list"]) for c in _calls(kodi, "select")] == [
        ("Limit", ["Change limit", "No limit"])
    ]


def test_closing_the_list_of_a_set_limit_changes_nothing(
    kodi: fakekodi.State, limited: str
) -> None:
    """Back in the list keeps 250 and the Save stage; the number window does not open.

    Args:
        kodi: The fake Kodi state.
        limited: The stored album.
    """
    seen: list[object] = []

    _run(kodi, limited, *CHECKED, _limit_choice(-1), _limit_and_stage(seen), CANCEL)

    assert (seen, DATE_XML_NAME in _windows_opened(kodi)) == ([("250", "Save")], False)


def test_change_limit_opens_the_number_window_on_the_limit(
    kodi: fakekodi.State, limited: str
) -> None:
    """The "Change limit" choice opens the window titled "Limit" on 250; 30 typed replaces it.

    Args:
        kodi: The fake Kodi state.
        limited: The stored album.
    """
    seen: list[object] = []

    _run(
        kodi,
        limited,
        *CHECKED,
        _limit_choice(CHANGE_LIMIT, _typed(LIMIT, "30", seen=seen)),
        _limit_and_stage(seen),
        _discard(),
    )

    assert seen == [("Limit", DATE_ACCENT.format("250")), ("30", "Check")]


def test_change_limit_cancelled_keeps_the_limit(kodi: fakekodi.State, limited: str) -> None:
    """The "Change limit" choice, 30 typed, then Cancel keeps 250 and the Save stage.

    Args:
        kodi: The fake Kodi state.
        limited: The stored album.
    """
    seen: list[object] = []
    cancelled = _limit_choice(CHANGE_LIMIT, _typed(LIMIT, "30", common.DATE_CANCEL))

    _run(kodi, limited, *CHECKED, cancelled, _limit_and_stage(seen), CANCEL)

    assert seen == [("250", "Save")]


@pytest.mark.parametrize("typed", ["250", ""], ids=["typed-again", "untouched"])
def test_change_limit_to_the_same_number_keeps_save(
    kodi: fakekodi.State, limited: str, typed: str
) -> None:
    """The "Change limit" choice answered with 250 again, or OK untouched, changes nothing.

    Args:
        kodi: The fake Kodi state.
        limited: The stored album.
        typed: The digits typed before OK.
    """
    seen: list[object] = []
    same = _limit_choice(CHANGE_LIMIT, _typed(LIMIT, typed))

    _run(kodi, limited, *CHECKED, same, _limit_and_stage(seen), CANCEL)

    assert seen == [("250", "Save")]


def test_no_limit_clears_the_limit_and_goes_back_to_check(
    kodi: fakekodi.State, limited: str
) -> None:
    """The "No limit" choice removes 250 without the number window; the button is Check again.

    Args:
        kodi: The fake Kodi state.
        limited: The stored album.
    """
    seen: list[object] = []

    _run(kodi, limited, *CHECKED, _limit_choice(NO_LIMIT), _limit_and_stage(seen), _discard())

    assert (seen, DATE_XML_NAME in _windows_opened(kodi)) == ([("No limit", "Check")], False)


# --- Check -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("events", "notice", "focused"),
    [
        (_zero_days(0), "Enter a valid value for this condition.", _row("date", 0, sm.VALUE)),
        (
            [
                _answer("input", "x", fakekodi.click(_row("folder", 0, sm.VALUE))),
                fakekodi.click(_row("folder", 0, sm.ROW_OPEN)),
            ],
            "The brackets do not match.",
            _row("folder", 0, sm.ROW_OPEN),
        ),
        (
            [
                _answer("input", "x", fakekodi.click(_row("folder", 0, sm.VALUE))),
                _add("folder"),
                fakekodi.click(_row("folder", 1, sm.ROW_CLOSE)),
            ],
            "The brackets do not match.",
            _row("folder", 1, sm.ROW_CLOSE),
        ),
        (
            [*EVERY_FILE, _typed(LIMIT, "0")],
            "The limit must be a number from 1 to 10,000.",
            sm.LIMIT,
        ),
        (
            [*EVERY_FILE, _typed(LIMIT, "10001")],
            "The limit must be a number from 1 to 10,000.",
            sm.LIMIT,
        ),
        ([_answer("input", "   ", NAME)], "Enter an album name.", sm.NAME),
        (
            [_answer("input", "가" * 21, NAME)],
            "Album names can be at most 40 characters wide (20 for CJK characters).",
            sm.NAME,
        ),
    ],
    ids=[
        "no-value",
        "unmatched-open",
        "unmatched-close",
        "limit-0",
        "limit-10001",
        "blank-name",
        "name-too-wide",
    ],
)
def test_failed_check_tells_why_and_focuses_the_failing_control(
    kodi: fakekodi.State, events: list[WindowEvent], notice: str, focused: int
) -> None:
    """A failed check says the first reason and moves the focus there; no result window opens.

    Args:
        kodi: The fake Kodi state.
        events: The edit before Check.
        notice: The reason shown.
        focused: The control focused after the check.
    """
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        *events,
        CHECK,
        _note(seen, _focus),
        _note(seen, lambda w: _label(w, sm.CHECK)),
        _discard(),
    )

    assert (_notices(kodi), seen) == ([notice], [focused, "Check"])
    # Besides the manager only the date window of a number edit, no result window.
    assert [name for name in _windows_opened(kodi) if name != DATE_XML_NAME] == [XML_NAME]
    assert run.saved is False


NO_CONDITIONS = (
    "This smart album has no conditions, so it would be empty."
    " Add a date, place, folder, album or path condition."
)


def _oks(kodi: fakekodi.State) -> list[object]:
    """List the messages of the OK dialogs.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [args["message"] for args in _calls(kodi, "ok")]


@pytest.mark.parametrize("setting", [True, False], ids=["delete-empty-on", "delete-empty-off"])
@pytest.mark.parametrize(
    ("events", "leave"),
    [
        ([], CANCEL),
        ([_radio(sm.MEDIA_RADIOS["pictures"])], _discard()),
        ([_radio(sm.MEDIA_RADIOS["videos"])], _discard()),
    ],
    ids=["new-album", "pictures-only", "videos-only"],
)
def test_check_refuses_a_definition_without_conditions_and_focuses_the_date_add_button(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    pics: dict[str, int],
    events: list[WindowEvent],
    leave: WindowEvent,
    setting: bool,
) -> None:
    """No date, place, folder, album or path condition: an OK dialog says it would be empty.

    The library has pictures, so this is no empty result: no result window opens, the focus
    moves to the date ``+``, the button stays Check and nothing is saved, whatever the setting.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
        events: The edit before Check.
        leave: How the user then leaves.
        setting: ``delete_empty_albums``.
    """
    kodi.settings["delete_empty_albums"] = setting
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        *events,
        CHECK,
        _note(seen, _focus),
        _note(seen, lambda w: _label(w, sm.CHECK)),
        leave,
    )

    assert (_oks(kodi), _notices(kodi)) == ([NO_CONDITIONS], [])
    assert seen == [_ids("date", sm.ADD), "Check"]
    assert _windows_opened(kodi) == [XML_NAME]
    assert (run.saved, _user_albums(library_db)) == (False, [])


def test_check_refuses_path_in_beside_another_condition_and_focuses_its_operator(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dedicated OK dialog explains ``in`` uniqueness and focus lands on that operator.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", lambda current: "/사진")
    seen: list[object] = []

    _run(
        kodi,
        None,
        _is_empty("date"),
        _answer("select", 1, fakekodi.click(_row("path", 0, sm.OPERATOR))),
        fakekodi.click(_row("path", 0, sm.VALUE)),
        CHECK,
        _note(seen, _focus),
        _discard(),
    )

    assert _oks(kodi) == [
        '"are in" can only be used as the album\'s only condition. Remove the other '
        'conditions, or choose "are under".'
    ]
    assert seen == [_row("path", 0, sm.OPERATOR)]
    assert _windows_opened(kodi) == [XML_NAME]


def test_path_in_check_lists_folders_then_pictures_and_can_save(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    pics: dict[str, int],
    root: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check consumes the listing service and Save keeps the path condition with default order.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
        root: The Source root identity key.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", lambda current: root)
    result: list[object] = []

    def listed(window: xbmcgui.WindowXMLDialog) -> object:
        """Read the Check window title and labels.

        Args:
            window: The Check result window.

        Returns:
            Its title and labels in order.
        """
        control = cast(xbmcgui.ControlList, window.getControl(common.CHECK_LIST))
        labels = [control.getListItem(i).getLabel() for i in range(control.size())]
        return _label(window, common.CHECK_HEADING), labels

    run = _run(
        kodi,
        None,
        _answer("select", 1, fakekodi.click(_row("path", 0, sm.OPERATOR))),
        fakekodi.click(_row("path", 0, sm.VALUE)),
        CHECK,
        _note(result, listed),
        RESULT_OK,
        CHECK,
    )

    public_id = _album(library_db, "New Album")
    stored = _stored(library_db, public_id)[2]
    assert result == [("Result: 4 items", ["여행", "a.jpg", "b.mp4", "c.jpg"])]
    assert run.saved is True
    assert stored == _query({"path": [Condition("items", "in", root)]})


def test_path_in_check_and_save_follow_the_chosen_sort(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    pics: dict[str, int],
    root: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Name descending beside "are in": Check lists c, b, a after the folder; Save keeps it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
        root: The Source root identity key.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(smart_manager.folder_picker, "choose_folder", lambda current: root)
    result: list[object] = []

    def listed(window: xbmcgui.WindowXMLDialog) -> object:
        """Read the Check window's labels.

        Args:
            window: The Check result window.

        Returns:
            Its labels in order.
        """
        control = cast(xbmcgui.ControlList, window.getControl(common.CHECK_LIST))
        return [control.getListItem(i).getLabel() for i in range(control.size())]

    _run(
        kodi,
        None,
        _answer("select", 1, fakekodi.click(_row("path", 0, sm.OPERATOR))),
        fakekodi.click(_row("path", 0, sm.VALUE)),
        _answer("select", 0, fakekodi.click(sm.SORT_FIELD)),
        fakekodi.click(sm.SORT_DIRECTION),
        CHECK,
        _note(result, listed),
        RESULT_OK,
        CHECK,
    )

    stored = _stored(library_db, _album(library_db, "New Album"))[2]
    assert result == [["여행", "c.jpg", "b.mp4", "a.jpg"]]
    assert stored == _query({"path": [Condition("items", "in", root)]})._replace(
        sort=Sort("file_name", "desc")
    )


def test_check_passes_once_a_condition_is_added_after_the_refusal(
    kodi: fakekodi.State, pics: dict[str, int]
) -> None:
    """The edit goes on after the refusal: with a folder condition, Check shows the result.

    Args:
        kodi: The fake Kodi state.
        pics: The registered pictures.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        CHECK,
        *EVERY_FILE,
        CHECK,
        _note(seen, lambda w: _label(w, common.CHECK_HEADING)),
        RESULT_CANCEL,
        _discard(),
    )

    assert (_oks(kodi), seen) == ([NO_CONDITIONS], ["Result: 4 items"])


def test_poster_is_refused_for_a_definition_without_conditions(
    kodi: fakekodi.State, pics: dict[str, int]
) -> None:
    """Pictures only: the poster button says the album would be empty; no picker opens.

    The focus goes to the date category's ``+``, as for Check (user, 2026-11-30); the poster's
    refusals of a definition that fails for another reason leave the focus on the poster.

    Args:
        kodi: The fake Kodi state.
        pics: The registered pictures.
    """
    seen: list[object] = []

    _run(kodi, None, _radio(sm.MEDIA_RADIOS["pictures"]), POSTER, _note(seen, _focus), _discard())

    assert (_oks(kodi), _notices(kodi), seen) == ([NO_CONDITIONS], [], [_ids("date", sm.ADD)])
    assert _windows_opened(kodi) == [XML_NAME]


def test_stored_album_without_conditions_opens_and_check_refuses_it(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """An old album saved without conditions opens; to save it again a condition must be added.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    old = smart_album(library_db, "Old", _query(IMAGES))
    before = _stored(library_db, old)

    run = _run(kodi, old, CHECK, CANCEL)

    assert (_windows_opened(kodi), _oks(kodi)) == ([XML_NAME], [NO_CONDITIONS])
    assert (run.saved, _stored(library_db, old)) == (False, before)


def test_check_refuses_a_name_another_album_has_and_focuses_the_name(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A standard album "Trip" exists: Check on " trip " says so; no result window, no save.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Trip")
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        _answer("input", " trip ", NAME),
        CHECK,
        _note(seen, _focus),
        _note(seen, lambda w: _label(w, sm.CHECK)),
        _discard(),
    )

    assert (_notices(kodi), seen) == (["An album named trip already exists."], [sm.NAME, "Check"])
    assert _windows_opened(kodi) == [XML_NAME]
    assert (run.saved, _user_albums(library_db)) == (False, ["Trip"])


def test_check_refuses_a_cycle_with_the_names_and_focuses_the_album_row(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """B "in Zoo" and "in A", where A is "in B": Check says B > A > B and focuses the A row.

    Check is a check before saving, so it does not say "Not saved" as Save does (T228).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Zoo")
    b = smart_album(library_db, "B", _query())
    smart_album(library_db, "A", _query({"album": [Condition("album", "in", b)]}))
    seen: list[object] = []
    zoo = _answer("select", 1, fakekodi.click(_row("album", 0, sm.VALUE)))
    a = _answer("select", 0, fakekodi.click(_row("album", 1, sm.VALUE)))

    run = _run(
        kodi,
        b,
        _add("album"),
        zoo,
        a,
        CHECK,
        _note(seen, _focus),
        _note(seen, lambda w: _label(w, sm.CHECK)),
        _discard(),
    )

    assert _notices(kodi) == ["These albums refer to each other: B > A > B"]
    assert seen == [_row("album", 1, sm.VALUE), "Check"]
    assert _windows_opened(kodi) == [XML_NAME]
    assert (run.saved, _stored(library_db, b)[2]) == (False, _query())


def test_first_failing_row_is_focused_when_several_fail(kodi: fakekodi.State) -> None:
    """Of two rows with a refused value, the first one's value is focused.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        _add("date"),
        _add("date"),
        *_zero_days(1),
        *_zero_days(2),
        CHECK,
        _note(seen, _focus),
        _discard(),
    )

    assert seen == [_row("date", 1, sm.VALUE)]


def test_failing_row_after_a_blank_row_is_focused_where_it_is_shown(kodi: fakekodi.State) -> None:
    """A blank row is left out of the checked definition, yet the focus finds the shown row.

    The second place row is the first place condition the check sees; its value is focused.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []
    place = _answer("input", "   ", fakekodi.click(_row("place", 1, sm.VALUE)))

    _run(kodi, None, _add("place"), place, CHECK, _note(seen, _focus), _discard())

    assert (_notices(kodi), seen) == (
        ["Enter a valid value for this condition."],
        [_row("place", 1, sm.VALUE)],
    )


@pytest.mark.parametrize(
    ("location", "focused"),
    [
        (ValidationLocation(4, 0, "field"), 512),
        (ValidationLocation(4, 1, "value"), 523),
        (ValidationLocation(3, None, "join"), 403),
        (ValidationLocation(1, None, "open"), 215),
        (ValidationLocation(4, None, "close"), 526),
        (ValidationLocation(2, None, "conditions"), 304),
        (ValidationLocation(0, None, "value"), 106),
    ],
    ids=["album-field", "album-value", "join", "open", "close-last-row", "conditions", "media"],
)
def test_a_failed_check_focuses_the_control_of_its_first_error(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    location: ValidationLocation,
    focused: int,
) -> None:
    """Each kind of error focuses its control as shown: Pictures chosen, two album rows.

    An album row has no field button, so a field error focuses its operator; a close bracket
    error the close bracket of the last row shown; a media error the chosen radio button.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
        location: Where the check finds the error.
        focused: The control focused.
    """
    zoo = empty_standard_album(library_db, "Zoo")
    family = empty_standard_album(library_db, "가족")
    rows = [Condition("album", "in", zoo), Condition("album", "not_in", family)]
    public_id = smart_album(library_db, "Two", _query({"album": rows}))

    def refuse(*args: object) -> list[int]:
        """Refuse the definition with one error.

        Args:
            *args: The check's arguments.

        Raises:
            SmartQueryInvalid: Always.
        """
        raise albums.SmartQueryInvalid([ValidationError(location, "unbalanced_parens")])

    monkeypatch.setattr(albums, "check_smart_album_listing", refuse)
    seen: list[object] = []

    _run(
        kodi,
        public_id,
        _radio(sm.MEDIA_RADIOS["pictures"]),
        CHECK,
        _note(seen, _focus),
        _discard(),
    )

    assert seen == [focused]


def test_successful_check_shows_the_result_and_ok_turns_check_into_save(
    kodi: fakekodi.State, pics: dict[str, int]
) -> None:
    """Check opens the result window on the accessible result; OK there makes the button Save.

    Args:
        kodi: The fake Kodi state.
        pics: The registered pictures.
    """
    seen: list[object] = []
    result: list[object] = []

    def rows(window: xbmcgui.WindowXMLDialog) -> object:
        """Read the result window's title and file names.

        Args:
            window: The result window.

        Returns:
            Its title and row labels.
        """
        control = cast(xbmcgui.ControlList, window.getControl(common.CHECK_LIST))
        names = [control.getListItem(i).getLabel() for i in range(control.size())]
        return _label(window, common.CHECK_HEADING), names

    _run(
        kodi,
        None,
        _radio(sm.MEDIA_RADIOS["pictures"]),
        *EVERY_FILE,
        BY_PATH,
        CHECK,
        _note(result, rows),
        RESULT_OK,
        _note(seen, lambda w: _label(w, sm.CHECK)),
        _discard(),
    )

    assert result == [("Result: 3 items", ["a.jpg", "c.jpg", "d.jpg"])]
    assert seen == ["Save"]


def test_check_of_a_representative_date_row_counts_capture_or_else_added_dates(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The Date field after 2024-03-05: 늦게.jpg by its capture time, b.jpg by its added time.

    a.jpg was taken before, though added after. Date taken alone would give 1 item, date added 3.
    늦게.jpg was added the day before it was taken: a capture time counts only before
    ``added_at`` + 1 day (PRD §7.2, T269).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    files = ("a.jpg", "b.jpg", "늦게.jpg")
    root = str(make_source({name: b"x" for name in files}).local_dir)
    add(
        library_db,
        record(
            f"{root}/a.jpg", root, taken_at="2024-01-01 00:00:00", added_at="2024-06-01 00:00:00"
        ),
        record(f"{root}/b.jpg", root, taken_at=None, added_at="2024-06-01 00:00:00"),
        record(
            f"{root}/늦게.jpg", root, taken_at="2024-03-05 12:00:00", added_at="2024-03-04 13:00:00"
        ),
    )
    seen: list[object] = []

    _run(
        kodi,
        None,
        _answer("select", 0, fakekodi.click(_row("date", 0, sm.FIELD))),
        _answer("select", 1, fakekodi.click(_row("date", 0, sm.OPERATOR))),
        _date(0, "20240305"),
        CHECK,
        _note(seen, lambda w: _label(w, common.CHECK_HEADING)),
        RESULT_CANCEL,
        _discard(),
    )

    assert seen == ["Result: 2 items"]


@pytest.mark.parametrize("leave", [RESULT_CANCEL, BACK], ids=["cancel", "back"])
def test_leaving_the_result_window_without_ok_keeps_check(
    kodi: fakekodi.State, leave: WindowEvent
) -> None:
    """Cancel or back in the result window leaves the button at Check.

    Args:
        kodi: The fake Kodi state.
        leave: How the user leaves the result window.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        *EVERY_FILE,
        CHECK,
        leave,
        _note(seen, lambda w: _label(w, sm.CHECK)),
        _discard(),
    )

    assert seen == ["Check"]


def test_empty_result_is_shown_and_can_be_accepted(kodi: fakekodi.State) -> None:
    """A definition matching nothing still shows its result, 0 items, and OK makes it Save.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        *EVERY_FILE,
        CHECK,
        _note(seen, lambda w: _label(w, common.CHECK_HEADING)),
        RESULT_OK,
        _note(seen, lambda w: _label(w, sm.CHECK)),
        _discard(),
    )

    assert seen == ["Result: 0 items", "Save"]


def test_check_applies_the_limit_after_the_validity_check(
    kodi: fakekodi.State, pics: dict[str, int]
) -> None:
    """The limit counts accessible pictures: the missing file does not take a place.

    Args:
        kodi: The fake Kodi state.
        pics: The registered pictures.
    """
    seen: list[object] = []
    sort = _answer("select", 0, fakekodi.click(sm.SORT_FIELD))
    direction = fakekodi.click(sm.SORT_DIRECTION)

    _run(
        kodi,
        None,
        _radio(sm.MEDIA_RADIOS["pictures"]),
        *EVERY_FILE,
        sort,
        direction,
        _typed(LIMIT, "1"),
        CHECK,
        _note(seen, lambda w: _label(w, common.CHECK_HEADING)),
        RESULT_CANCEL,
        _discard(),
    )

    assert seen == ["Result: 1 items"]


# --- the Save stage --------------------------------------------------------------------------


def _changes() -> list[tuple[str, list[WindowEvent]]]:
    """List one change of each kind T116 names, on the album ``_stage_album`` stores.

    Returns:
        ``(id, events)`` per change.
    """
    return [
        ("name", [_answer("input", "Other", NAME)]),
        ("media", [_radio(sm.MEDIA_RADIOS["videos"])]),
        ("remove-row", [fakekodi.click(_row("date", 1, sm.REMOVE))]),
        ("field", [_answer("select", 2, fakekodi.click(_row("date", 0, sm.FIELD)))]),
        ("operator", [_answer("select", 0, fakekodi.click(_row("date", 0, sm.OPERATOR)))]),
        ("value", [_date(0, "20230202")]),
        ("join", [fakekodi.click(_ids("place", sm.JOIN))]),
        ("row-join", [fakekodi.click(_row("date", 0, sm.ROW_JOIN))]),
        ("open-bracket", [fakekodi.click(_row("date", 0, sm.ROW_OPEN))]),
        ("close-bracket", [fakekodi.click(_row("place", 0, sm.ROW_CLOSE))]),
        ("sort-field", [_answer("select", 0, fakekodi.click(sm.SORT_FIELD))]),
        ("direction", [fakekodi.click(sm.SORT_DIRECTION)]),
        ("limit", [_typed(LIMIT, "7")]),
    ]


@pytest.fixture
def stage_album(library_db: sqlite3.Connection, kodi: fakekodi.State) -> str:
    """Store a valid album with rows in date and place, for the Save stage changes.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.

    Returns:
        Its public ID.
    """
    kodi.settings.update(location_enabled=True, location_geocode=True)
    query = _query(
        {
            "date": [AFTER_2024, Condition("added", "before", "2030-01-01")],
            "place": [Condition("country", "contains", "Korea")],
        }
    )
    return smart_album(library_db, "Stage", query)


@pytest.mark.parametrize(
    "events", [events for _, events in _changes()], ids=[name for name, _ in _changes()]
)
def test_every_change_but_the_poster_goes_back_to_check(
    kodi: fakekodi.State, stage_album: str, events: list[WindowEvent]
) -> None:
    """In the Save stage, each kind of change turns the button back to Check (T116).

    Args:
        kodi: The fake Kodi state.
        stage_album: The stored album.
        events: The change.
    """
    seen: list[object] = []
    look = _note(seen, lambda w: _label(w, sm.CHECK))

    _run(kodi, stage_album, *CHECKED, look, *events, look, _discard())

    assert seen == ["Save", "Check"]


@pytest.mark.parametrize(
    ("events", "shown"),
    [
        ([_add("folder")], [("Folder 1", "Is", "")] * 2),
        ([_add("folder"), fakekodi.click(_row("folder", 1, sm.REMOVE))], [("Folder 1", "Is", "")]),
        (
            [_answer("select", 1, fakekodi.click(_row("folder", 0, sm.FIELD)))],
            [("Folder 2", "Is", "")],
        ),
    ],
    ids=["add-row", "remove-blank-row", "blank-row-field"],
)
def test_an_edit_of_blank_rows_keeps_save(
    kodi: fakekodi.State,
    stage_album: str,
    events: list[WindowEvent],
    shown: list[tuple[str, str, str]],
) -> None:
    """A blank row is no condition: adding, removing or editing one leaves the result alone.

    The rows are shown as edited all the same.

    Args:
        kodi: The fake Kodi state.
        stage_album: The stored album (no folder condition: its folder row is blank).
        events: The edit.
        shown: The folder rows after it.
    """
    seen: list[object] = []
    look = _note(seen, lambda w: (_label(w, sm.CHECK), _shown_rows(w, "folder")))

    _run(kodi, stage_album, *CHECKED, *events, look, CANCEL)

    assert seen == [("Save", shown)]


def test_changing_only_the_poster_keeps_save(
    kodi: fakekodi.State, pics: dict[str, int], root: str
) -> None:
    """Picking a poster in the Save stage keeps Save: the result is the same.

    Args:
        kodi: The fake Kodi state.
        pics: The registered pictures.
        root: Their Source root.
    """
    seen: list[object] = []
    pick = [fakekodi.click(sm.POSTER_BUTTON), _move_picker(2), OK_KEY]

    window = _window(
        _run(
            kodi,
            None,
            *EVERY_FILE,
            BY_PATH,
            *CHECKED,
            *pick,
            _note(seen, lambda w: _label(w, sm.CHECK)),
            _discard(),
        )
    )

    assert seen == ["Save"]
    assert cast(xbmcgui.ControlImage, window.getControl(sm.POSTER)).fake_image == f"{root}/c.jpg"


def _move_picker(position: int) -> WindowEvent:
    """Make a window event: in the poster picker, the cursor keys move to a row.

    Args:
        position: The row: 0 for "Auto (first picture)", then the pictures.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Move the cursor.

        Args:
            window: The poster picker.
        """
        cast(xbmcgui.ControlList, window.getControl(common.POSTER_LIST)).selectItem(position)

    return event


def test_check_in_the_check_stage_never_saves(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The button checks while it says Check: no write job runs.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _run(kodi, None, *EVERY_FILE, CHECK, RESULT_CANCEL, _discard())

    assert library_db.execute("SELECT COUNT(*) FROM write_job").fetchone()[0] == 0


# --- poster ----------------------------------------------------------------------------------


def test_poster_offers_auto_then_the_accessible_images_of_the_current_result(
    kodi: fakekodi.State, pics: dict[str, int], root: str
) -> None:
    """The candidates are "Auto (first picture)" and the result's images that are reachable.

    The clip is not an image, and ``gone.jpg`` has no file, so the validity check drops it.

    Args:
        kodi: The fake Kodi state.
        pics: The registered pictures.
        root: Their Source root.
    """
    seen: list[object] = []

    def rows(window: xbmcgui.WindowXMLDialog) -> object:
        """Read the picker's rows.

        Args:
            window: The poster picker.

        Returns:
            ``(label, thumb)`` per row.
        """
        control = cast(xbmcgui.ControlList, window.getControl(common.POSTER_LIST))
        items = [control.getListItem(i) for i in range(control.size())]
        return [(item.getLabel(), item.getArt("thumb")) for item in items]

    _run(
        kodi,
        None,
        *EVERY_FILE,
        BY_PATH,
        POSTER,
        _note(seen, rows),
        PICKER_CANCEL,
        _discard(),
    )

    assert seen == [
        [
            ("Auto (first picture)", AUTO_POSTER),
            ("a.jpg", f"{root}/a.jpg"),
            ("c.jpg", f"{root}/c.jpg"),
            ("d.jpg", f"{root}/여행/d.jpg"),
        ]
    ]


def test_poster_is_refused_while_the_definition_fails_its_check(kodi: fakekodi.State) -> None:
    """With a row lacking its value, the poster says why and no picker opens.

    Args:
        kodi: The fake Kodi state.
    """
    _run(kodi, None, *_zero_days(0), POSTER, _discard())

    assert _notices(kodi) == ["Enter a valid value for this condition."]
    # The day count's input, then no picker.
    assert _windows_opened(kodi) == [XML_NAME, DATE_XML_NAME]


def test_poster_picker_opens_although_the_name_is_another_albums(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The name is not part of the definition: only Check refuses it, the poster does not.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Trip")

    _run(kodi, None, *EVERY_FILE, _answer("input", "TRIP", NAME), POSTER, PICKER_CANCEL, _discard())

    assert _notices(kodi) == []
    assert _windows_opened(kodi) == [XML_NAME, PICKER_XML_NAME]


def test_picked_poster_is_saved(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """A picked poster is saved with the album.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    pick = [POSTER, _move_picker(1), OK_KEY]

    run = _run(kodi, None, *EVERY_FILE, BY_PATH, *pick, *CHECKED, CHECK)

    assert run.saved is True
    assert _stored(library_db, _album(library_db, "New Album"))[1] == pics["a.jpg"]


# --- saving ----------------------------------------------------------------------------------


def test_save_stores_a_new_album_in_a_write_job_and_closes(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """Save stores the definition through an ``album_edit`` job, says so and returns True.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    events = [
        _answer("input", "가족 여행", NAME),
        _radio(sm.MEDIA_RADIOS["pictures"]),
        _answer("select", 5, fakekodi.click(_row("folder", 0, sm.FIELD))),
        _answer("input", "여행", fakekodi.click(_row("folder", 0, sm.VALUE))),
        _typed(LIMIT, "50"),
    ]

    run = _run(kodi, None, *events, *CHECKED, CHECK)

    assert run.saved is True
    name, poster, query = _stored(library_db, _album(library_db, "가족 여행"))
    assert (name, poster) == ("가족 여행", None)
    assert query == smart_query(
        {"media": IMAGES["media"], "folder": [Condition("last_folder", "eq", "여행")]},
        TAKEN_ASC,
        50,
    )
    jobs_run = library_db.execute("SELECT kind, label, status FROM write_job").fetchall()
    assert [tuple(job) for job in jobs_run] == [("album_edit", "Save album", "succeeded")]
    assert _notices(kodi) == [SAVED]


def test_save_keeps_the_public_id_of_an_edited_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, stage_album: str
) -> None:
    """An edited album is overwritten under its public ID.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        stage_album: The stored album (empty: "Delete empty albums automatically" is off here).
    """
    kodi.settings["delete_empty_albums"] = False
    run = _run(kodi, stage_album, _answer("input", "Renamed", NAME), *CHECKED, CHECK)

    assert (run.saved, _stored(library_db, stage_album)[0]) == (True, "Renamed")


def test_duplicate_name_is_reported_and_focuses_the_name(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A name another album took after the Check is refused on Save; the edit goes on.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    taken = _do(lambda: empty_standard_album(library_db, "Trip"))
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        _answer("input", " trip ", NAME),
        *CHECKED,
        taken,
        CHECK,
        _note(seen, _focus),
        _discard(),
    )

    assert (_notices(kodi), seen) == (["An album named trip already exists."], [sm.NAME])
    assert (run.saved, _user_albums(library_db)) == (False, ["Trip"])


def test_cycle_is_reported_with_the_names_and_focuses_the_album_row(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A cycle another edit closed after the Check is refused on Save with the cycle's names.

    Save says "Not saved", unlike Check (T228): nothing was saved.

    B is edited to "in Zoo" and "in A"; after the Check, A is saved "in B". The focus goes to the
    row naming the album after this one in the cycle.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Zoo")
    b = smart_album(library_db, "B", _query())
    a_id = smart_album(library_db, "A", _query())
    in_b = _query({"album": [Condition("album", "in", b)]})
    closed = _do(lambda: albums.save_smart(library_db, a_id, "A", None, in_b))
    seen: list[object] = []
    zoo = _answer("select", 1, fakekodi.click(_row("album", 0, sm.VALUE)))
    a = _answer("select", 0, fakekodi.click(_row("album", 1, sm.VALUE)))

    run = _run(
        kodi,
        b,
        _add("album"),
        zoo,
        a,
        *CHECKED,
        closed,
        CHECK,
        _note(seen, _focus),
        _discard(),
    )

    assert _calls(kodi, "select")[0]["list"] == ["A", "Zoo"]
    assert _notices(kodi) == ["An album cannot contain itself. Not saved: B > A > B"]
    assert seen == [_row("album", 1, sm.VALUE)]
    assert (run.saved, _stored(library_db, b)[2]) == (False, _query())


def test_condition_on_an_album_deleted_meanwhile_is_left_out_and_counted(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """An album condition whose album was deleted during the edit is not saved (FR-054).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures, so the saved album is not empty.
    """
    zoo = empty_standard_album(library_db, "Zoo")
    gone = _do(lambda: albums.delete_albums(library_db, [zoo]))

    run = _run(
        kodi,
        None,
        *EVERY_FILE,
        _answer("select", 0, fakekodi.click(_row("album", 0, sm.VALUE))),
        *CHECKED,
        gone,
        CHECK,
    )

    assert run.saved is True
    assert _stored(library_db, _album(library_db, "New Album"))[2] == _query()
    assert _notices(kodi) == ["Album saved. Deleted items left out: 1"]


def test_save_refuses_when_the_only_condition_was_on_an_album_deleted_meanwhile(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """A row "in Zoo" passes Check; Zoo is deleted before Save, which leaves it out (FR-054).

    Nothing is left but the media choice, so Save refuses as Check does (T227): an OK dialog,
    the focus on the date ``+``, nothing saved, the edit goes on.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    zoo = empty_standard_album(library_db, "Zoo")
    gone = _do(lambda: albums.delete_albums(library_db, [zoo]))
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        _answer("select", 0, fakekodi.click(_row("album", 0, sm.VALUE))),
        *CHECKED,
        gone,
        CHECK,
        _note(seen, _focus),
        _note(seen, lambda w: w._open),
        _discard(),
    )

    assert (_oks(kodi), _notices(kodi), seen) == ([NO_CONDITIONS], [], [_ids("date", sm.ADD), True])
    assert (run.saved, _user_albums(library_db)) == (False, [])


def test_definition_refused_by_the_save_tells_why_and_focuses_the_control(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A definition the save refuses (``SmartQueryInvalid``) is reported as a failed check is.

    The window's Check finds the same errors first, so the service is made to refuse here.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    bad = ValidationError(ValidationLocation(None, None, "limit"), "bad_limit")

    def refuse(*args: object) -> albums.SaveResult:
        """Refuse the definition, as the save would.

        Args:
            *args: The save's arguments.

        Raises:
            SmartQueryInvalid: Always, with one limit error.
        """
        raise albums.SmartQueryInvalid([bad])

    monkeypatch.setattr(albums, "save_smart", refuse)
    seen: list[object] = []

    run = _run(kodi, None, *EVERY_FILE, *CHECKED, CHECK, _note(seen, _focus), _discard())

    assert (run.saved, _notices(kodi), seen) == (
        False,
        ["The limit must be a number from 1 to 10,000."],
        [sm.LIMIT],
    )


def test_album_deleted_during_the_edit_is_reported_and_the_window_closes(
    kodi: fakekodi.State, library_db: sqlite3.Connection, stage_album: str
) -> None:
    """Save on an album deleted meanwhile saves nothing, says why and closes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        stage_album: The stored album.
    """
    gone = _do(lambda: albums.delete_albums(library_db, [stage_album]))

    run = _run(kodi, stage_album, *CHECKED, gone, CHECK)

    assert (run.saved, _user_albums(library_db)) == (False, [])
    assert _notices(kodi) == ["This album no longer exists."]


def test_failed_save_keeps_the_edit_open_and_saves_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    pics: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write that fails midway shows the FR-052 error; the edit goes on, nothing is stored.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def fail(*args: object) -> albums.SaveResult:
        """Fail as a broken disk would.

        Args:
            *args: The save's arguments.

        Raises:
            OSError: Always.
        """
        raise OSError("disk I/O error")

    monkeypatch.setattr(albums, "save_smart", fail)
    seen: list[object] = []

    run = _run(kodi, None, *EVERY_FILE, *CHECKED, CHECK, _note(seen, lambda w: w._open), _discard())

    assert (run.saved, seen, _user_albums(library_db)) == (False, [True], [])
    assert [c["heading"] for c in _calls(kodi, "ok")] == ["Error"]


@pytest.fixture
def delete_empty(kodi: fakekodi.State) -> None:
    """Turn "Delete empty albums automatically" on (its default, stated for the reader).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.settings["delete_empty_albums"] = True


@pytest.mark.parametrize("setting", [True, False], ids=["setting-on", "setting-off"])
def test_save_of_a_definition_without_result_asks_nothing_and_deletes_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, setting: bool
) -> None:
    """Every file, with no file registered: the album has a condition, so it saves as usual.

    Empty, a standard album without members, stays too: a save deletes no album (T258).

    Catches: a save that still asks about deleting empty albums (#30246), deletes the saved
    album or another empty one, or says how many it deleted (#30248) instead of "Album saved.".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        setting: ``delete_empty_albums``.
    """
    empty_standard_album(library_db, "Empty")
    kodi.settings["delete_empty_albums"] = setting

    run = _run(kodi, None, *EVERY_FILE, *CHECKED, CHECK)

    assert (_calls(kodi, "yesno"), _notices(kodi), run.saved) == ([], [SAVED], True)
    assert _user_albums(library_db) == ["Empty", "New Album"]


def test_save_with_pictures_does_not_ask_even_with_the_setting_on(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int], delete_empty: None
) -> None:
    """A save whose album keeps pictures asks nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
        delete_empty: The setting turned on.
    """
    run = _run(kodi, None, *EVERY_FILE, *CHECKED, CHECK)

    assert (run.saved, _calls(kodi, "yesno"), _notices(kodi)) == (True, [], [SAVED])


# --- leaving ---------------------------------------------------------------------------------


@pytest.mark.parametrize("leave", [CANCEL, BACK, PREVIOUS], ids=["cancel", "back", "previous"])
def test_leaving_without_changes_closes_silently(kodi: fakekodi.State, leave: WindowEvent) -> None:
    """Cancel or back without a change closes at once, asking nothing.

    Args:
        kodi: The fake Kodi state.
        leave: How the user leaves.
    """
    run = _run(kodi, None, leave)

    assert (run.saved, _calls(kodi, "yesno")) == (False, [])


@pytest.mark.parametrize("leave", [CANCEL, BACK], ids=["cancel", "back"])
def test_leaving_after_a_change_asks_and_no_keeps_editing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, leave: WindowEvent
) -> None:
    """After a change, leaving asks "Discard your changes?"; no keeps the window open.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        leave: How the user leaves.
    """
    seen: list[object] = []

    _run(
        kodi,
        None,
        _answer("input", "Other", NAME),
        _answer("yesno", False, leave),
        _note(seen, lambda w: w._open),
        _discard(),
    )

    assert [c["message"] for c in _calls(kodi, "yesno")] == ["Discard your changes?"] * 2
    assert (seen, _user_albums(library_db)) == ([True], [])


def test_a_change_undone_is_no_change(kodi: fakekodi.State) -> None:
    """Adding a row and taking it out again leaves nothing to discard.

    Args:
        kodi: The fake Kodi state.
    """
    _run(kodi, None, _add("date"), fakekodi.click(_row("date", 0, sm.REMOVE)), CANCEL)

    assert _calls(kodi, "yesno") == []


def test_changing_only_the_poster_asks_to_discard(
    kodi: fakekodi.State, library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """The poster counts as a change for "Discard your changes?".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        pics: The registered pictures.
    """
    every = smart_album(library_db, "Every", smart_query())

    _run(kodi, every, POSTER, _move_picker(1), OK_KEY, _discard())

    assert [c["message"] for c in _calls(kodi, "yesno")] == ["Discard your changes?"]


# --- Kodi calls ------------------------------------------------------------------------------


@pytest.fixture
def control_calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, int]]]:
    """Record every call that changes a control, as Kodi takes its GUI lock for each.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Yields:
        ``(method, control ID)`` per call, in order.
    """
    calls: list[tuple[str, int]] = []
    for cls, method in (
        (xbmcgui.Control, "setEnabled"),
        (xbmcgui.Control, "setVisible"),
        (xbmcgui.ControlButton, "setLabel"),
        (xbmcgui.ControlRadioButton, "setLabel"),
        (xbmcgui.ControlRadioButton, "setSelected"),
    ):
        real = getattr(cls, method)

        def spy(
            self: xbmcgui.Control,
            *args: object,
            _real: Callable[..., None] = real,
            _name: str = method,
            **kwargs: object,
        ) -> None:
            """Record the call, then make it.

            Args:
                self: The control.
                *args: The call's arguments.
                _real: The real method.
                _name: Its name.
                **kwargs: The call's keyword arguments.
            """
            calls.append((_name, self.getId()))
            _real(self, *args, **kwargs)

        monkeypatch.setattr(cls, method, spy)
    yield calls


def test_a_press_changes_only_the_controls_it_affects(
    kodi: fakekodi.State, control_calls: list[tuple[str, int]]
) -> None:
    """A bracket press sends Kodi only its new label: each control call may wait for a frame.

    Args:
        kodi: The fake Kodi state.
        control_calls: The recorded control calls.
    """
    seen: list[object] = []
    mark = _do(control_calls.clear)

    _run(
        kodi,
        None,
        _is_empty("folder"),
        mark,
        fakekodi.click(_row("folder", 0, sm.ROW_OPEN)),
        _note(seen, lambda w: list(control_calls)),
        _discard(),
    )

    assert seen == [[("setLabel", _row("folder", 0, sm.ROW_OPEN))]]
