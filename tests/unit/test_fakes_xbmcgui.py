"""Tests for the fake ``xbmcgui`` module, ``tests/fakes/xbmcgui.py`` (tasks T009).

Progress behaviour follows research R15 (Kodi 20.5 ``xbmc/interfaces/legacy/Dialog.cpp``): the
modal ``DialogProgress.update`` hides the bar for a percent outside 0-100, while
``DialogProgressBG.update`` only sets the percent when it is in range. Both keep the previous text
when the new one is empty.
"""

from __future__ import annotations

from typing import Callable

import fakekodi
import pytest
import xbmcgui
from fakekodi import ProgressUpdate


def test_window_properties_are_shared_and_case_insensitive() -> None:
    """Home-window properties live in Kodi, not the object, and keys ignore case."""
    xbmcgui.Window(10000).setProperty("PictureLib.Session", "abc")

    assert xbmcgui.Window(10000).getProperty("picturelib.session") == "abc"
    assert xbmcgui.Window(10000).getProperty("PictureLib.Other") == ""


def test_window_clear_property_removes_value() -> None:
    """A cleared property reads as empty."""
    home = xbmcgui.Window(10000)
    home.setProperty("PictureLib.Job.1.Alive", "1")

    home.clearProperty("PICTURELIB.JOB.1.ALIVE")

    assert home.getProperty("PictureLib.Job.1.Alive") == ""


def test_remote_number_key_action_uses_kodi_real_name() -> None:
    """The fake pins Kodi's real name ``REMOTE_0`` (ActionIDs.h), not an invented one.

    Kodi exports ``REMOTE_0`` .. ``REMOTE_9`` without the ``ACTION_`` prefix; production code that
    read ``xbmcgui.ACTION_REMOTE_0`` crashed the real service at import (Kodi 21.3).
    """
    assert xbmcgui.REMOTE_0 == 58
    assert not hasattr(xbmcgui, "ACTION_REMOTE_0")


def test_remote_number_keys_one_to_nine_follow_zero() -> None:
    """``REMOTE_1`` .. ``REMOTE_9`` are 59 .. 67 in ActionIDs.h of Kodi 20.5 and 21.3 (T238)."""
    digits = [
        xbmcgui.REMOTE_1,
        xbmcgui.REMOTE_2,
        xbmcgui.REMOTE_3,
        xbmcgui.REMOTE_4,
        xbmcgui.REMOTE_5,
        xbmcgui.REMOTE_6,
        xbmcgui.REMOTE_7,
        xbmcgui.REMOTE_8,
        xbmcgui.REMOTE_9,
    ]

    assert digits == [59, 60, 61, 62, 63, 64, 65, 66, 67]


def test_dialog_returns_scripted_responses_in_order() -> None:
    """Each call consumes the next scripted response."""
    fakekodi.state.script_dialog("select", 2)
    fakekodi.state.script_dialog("yesno", True)

    picked = xbmcgui.Dialog().select("Album", ["a", "b", "c"])
    confirmed = xbmcgui.Dialog().yesno("Delete", "Delete 3 photos?")

    assert (picked, confirmed) == (2, True)


def test_dialog_call_for_another_method_than_scripted_fails() -> None:
    """A dialog the test did not expect fails the test instead of returning a default."""
    fakekodi.state.script_dialog("select", 0)

    with pytest.raises(AssertionError, match="yesno"):
        xbmcgui.Dialog().yesno("Delete", "Delete?")


def test_dialog_call_with_empty_script_fails() -> None:
    """A dialog with no scripted response fails loudly."""
    with pytest.raises(AssertionError, match="select"):
        xbmcgui.Dialog().select("Album", ["a"])


def test_dialog_response_of_wrong_type_fails() -> None:
    """A scripted response must have the type the real method returns."""
    fakekodi.state.script_dialog("select", "2")

    with pytest.raises(TypeError):
        xbmcgui.Dialog().select("Album", ["a", "b", "c"])


def test_dialog_records_calls_with_kodi_parameter_names() -> None:
    """Calls are logged with their arguments, including defaults such as ``autoclose``."""
    fakekodi.state.script_dialog("yesno", False)

    xbmcgui.Dialog().yesno("Remove", "Remove 2 photos?", autoclose=0)

    assert fakekodi.state.dialog_calls == [
        fakekodi.DialogCall(
            "yesno",
            {
                "heading": "Remove",
                "message": "Remove 2 photos?",
                "nolabel": "",
                "yeslabel": "",
                "autoclose": 0,
                "defaultbutton": xbmcgui.DLG_YESNO_NO_BTN,
            },
        )
    ]


def test_yesnocustom_returns_the_scripted_button_and_records_kodi_parameters() -> None:
    """The three-button dialog answers as scripted and logs every Kodi 20 parameter."""
    fakekodi.state.script_dialog("yesnocustom", 2)

    answer = xbmcgui.Dialog().yesnocustom("Remove", "Remove 2 photos?", "Never add")

    assert answer == 2
    assert fakekodi.state.dialog_calls == [
        fakekodi.DialogCall(
            "yesnocustom",
            {
                "heading": "Remove",
                "message": "Remove 2 photos?",
                "customlabel": "Never add",
                "nolabel": "",
                "yeslabel": "",
                "autoclose": 0,
                "defaultbutton": xbmcgui.DLG_YESNO_NO_BTN,
            },
        )
    ]


@pytest.mark.parametrize("response", [3, -2, True])
def test_yesnocustom_rejects_an_answer_kodi_never_gives(response: object) -> None:
    """Kodi returns -1 (cancelled), 0, 1 or 2 (custom); a script with anything else is a bug.

    Args:
        response: The impossible scripted answer.
    """
    fakekodi.state.script_dialog("yesnocustom", response)

    with pytest.raises((TypeError, ValueError)):
        xbmcgui.Dialog().yesnocustom("Remove", "Remove?", "Never add")


def test_multiselect_can_return_none_for_cancel() -> None:
    """``multiselect`` returns ``None`` when the user cancels, so the script allows it."""
    fakekodi.state.script_dialog("multiselect", None)

    assert xbmcgui.Dialog().multiselect("Albums", ["a", "b"]) is None


def test_browse_records_type_and_mask() -> None:
    """``browse`` records folder (0) and file (1) selection with the mask."""
    fakekodi.state.script_dialog("browse", "/media/usb/")
    fakekodi.state.script_dialog("browse", "/media/usb/backup.json")

    folder = xbmcgui.Dialog().browse(0, "Export to", "files")
    file = xbmcgui.Dialog().browse(1, "Import", "files", ".json")

    assert (folder, file) == ("/media/usb/", "/media/usb/backup.json")
    calls = [(c.args["type"], c.args["mask"]) for c in fakekodi.state.dialog_calls]
    assert calls == [(0, ""), (1, ".json")]


def test_notification_and_ok_do_not_consume_the_script() -> None:
    """Informational dialogs are recorded and need no scripted response."""
    fakekodi.state.script_dialog("select", 1)

    xbmcgui.Dialog().notification("PictureLib", "Scan finished")
    ok = xbmcgui.Dialog().ok("PictureLib", "Done")

    assert ok
    assert xbmcgui.Dialog().select("x", ["a", "b"]) == 1
    assert [c.method for c in fakekodi.state.dialog_calls] == ["notification", "ok", "select"]


def test_modal_progress_records_updates_and_hides_bar_out_of_range() -> None:
    """In-range percents show; -1 and 101 hide the bar; the heading is the one from create."""
    dialog = xbmcgui.DialogProgress()
    dialog.create("Scan", "Checking folders")
    dialog.update(-1, "Checking folders\n12 found")
    dialog.update(0, "Processing\n0 / 2")
    dialog.update(100, "Processing\n2 / 2")
    dialog.update(101, "")
    dialog.close()

    record = fakekodi.state.progress[0]
    assert (record.kind, record.closed) == ("modal", True)
    assert record.updates == [
        ProgressUpdate(None, "Scan", "Checking folders\n12 found"),
        ProgressUpdate(0, "Scan", "Processing\n0 / 2"),
        ProgressUpdate(100, "Scan", "Processing\n2 / 2"),
        ProgressUpdate(None, "Scan", "Processing\n2 / 2"),
    ]


def test_background_progress_keeps_percent_and_text_when_out_of_range_or_empty() -> None:
    """The background dialog only sets in-range percents and non-empty texts."""
    dialog = xbmcgui.DialogProgressBG()
    dialog.create("PictureLib: 1/2 Scan", "0 / 10")
    dialog.update(40, message="4 / 10")
    dialog.update(-1, "PictureLib: 2/2 Clean")
    finished_before_close = dialog.isFinished()
    dialog.close()

    assert fakekodi.state.progress[0].updates == [
        ProgressUpdate(40, "PictureLib: 1/2 Scan", "4 / 10"),
        ProgressUpdate(40, "PictureLib: 2/2 Clean", "4 / 10"),
    ]
    assert (finished_before_close, dialog.isFinished()) == (False, True)


def test_progress_cancel_rule_cancels_and_stays_canceled() -> None:
    """``iscanceled`` turns true once the cancel rule matches, and stays true."""
    fakekodi.state.cancel_progress_when = lambda updates: len(updates) >= 2
    dialog = xbmcgui.DialogProgress()
    dialog.create("Scan")
    dialog.update(10, "a")
    before = dialog.iscanceled()
    dialog.update(20, "b")
    at_rule = dialog.iscanceled()
    fakekodi.state.cancel_progress_when = None

    assert (before, at_rule, dialog.iscanceled()) == (False, True, True)


def test_progress_without_cancel_rule_is_never_canceled() -> None:
    """Without a rule the user never cancels."""
    dialog = xbmcgui.DialogProgress()
    dialog.create("Scan")
    dialog.update(10, "a")

    assert not dialog.iscanceled()


def test_list_item_properties_ignore_key_case() -> None:
    """ListItem property keys are case-insensitive, as Kodi lower-cases them."""
    item = xbmcgui.ListItem("a.jpg", path="smb://nas/pics/a.jpg")
    item.setProperty("PictureLib.Last_Folder", "2024")

    assert item.getProperty("picturelib.last_folder") == "2024"
    assert (item.getLabel(), item.getPath()) == ("a.jpg", "smb://nas/pics/a.jpg")


def test_list_item_art_merges_and_selection_toggles() -> None:
    """``setArt`` adds to existing art; ``select`` drives ``isSelected``."""
    item = xbmcgui.ListItem("Trip")
    item.setArt({"thumb": "a.jpg"})
    item.setArt({"poster": "b.jpg"})
    item.select(True)

    assert (item.getArt("thumb"), item.getArt("poster"), item.getArt("fanart")) == (
        "a.jpg",
        "b.jpg",
        "",
    )
    assert item.isSelected()


def test_picture_info_tag_keeps_values_across_calls() -> None:
    """``getPictureInfoTag`` returns the item's single tag, so values set on it stick."""
    item = xbmcgui.ListItem("a.jpg")
    item.getPictureInfoTag().setResolution(4032, 3024)
    item.getPictureInfoTag().setDateTimeTaken("2024-05-03T11:58:21")

    tag = item.getPictureInfoTag()
    assert (tag.fake_resolution, tag.fake_datetime_taken) == ((4032, 3024), "2024-05-03T11:58:21")


def test_picture_info_tag_exists_only_once_asked_for() -> None:
    """As in Kodi, only ``getPictureInfoTag`` creates the tag; looking and a size do not."""
    untouched, asked = xbmcgui.ListItem("a.mp4"), xbmcgui.ListItem("b.jpg")
    untouched.setInfo("pictures", {"size": "1"})
    asked.getPictureInfoTag()

    # Read twice: the first look must not create what the second one sees.
    looks = [(untouched.fake_has_picture_info, asked.fake_has_picture_info) for _ in range(2)]
    assert looks == [(False, True)] * 2


def test_list_item_size_is_zero_until_set() -> None:
    """A new item has Kodi's ``m_dwSize`` 0: the info window shows "0.00 B" (T252)."""
    assert xbmcgui.ListItem("a.jpg").fake_size == 0


@pytest.mark.parametrize(
    ("info_type", "key"), [("pictures", "size"), ("Pictures", "SIZE")], ids=["lower", "mixed"]
)
def test_set_info_pictures_size_sets_the_item_size(info_type: str, key: str) -> None:
    """``setInfo("pictures", {"size": ...})`` sets ``m_dwSize`` (``ListItem::setInfo``, T252).

    Kodi compares the type without case and lower-cases the keys.

    Args:
        info_type: The info type as written.
        key: The key as written.
    """
    item = xbmcgui.ListItem("a.jpg")

    item.setInfo(info_type, {key: "2147483648"})

    assert item.fake_size == 2_147_483_648


@pytest.mark.parametrize("value", ["-1", "12a", "", " 5", 12, True])
def test_set_info_pictures_size_refuses_what_kodi_would_mangle(value: object) -> None:
    """Kodi parses the text with ``strtoll`` and keeps no error, so the fake refuses all but digits.

    Args:
        value: A value that is not a decimal string of a non-negative integer.
    """
    item = xbmcgui.ListItem("a.jpg")

    with pytest.raises((TypeError, ValueError)):
        item.setInfo("pictures", {"size": value})  # type: ignore[dict-item]


@pytest.mark.parametrize(
    ("info_type", "labels"),
    [("video", {"size": "1"}), ("pictures", {"title": "a"}), ("pictures", {"exif:model": "x"})],
    ids=["other-type", "other-key", "exif-key"],
)
def test_set_info_refuses_what_the_fake_does_not_model(
    info_type: str, labels: dict[str, str]
) -> None:
    """Only the picture size is modelled; anything else fails instead of being made up.

    Args:
        info_type: The info type.
        labels: The info labels.
    """
    with pytest.raises(NotImplementedError):
        xbmcgui.ListItem("a.jpg").setInfo(info_type, labels)


def test_list_item_has_no_date_time_until_set() -> None:
    """A new item's ``m_dateTime`` is invalid in Kodi: it sorts as an empty text."""
    assert xbmcgui.ListItem("a.jpg").fake_date_time is None


@pytest.mark.parametrize(
    ("value", "read"),
    [
        pytest.param("2024-05-03T11:58:21", "2024-05-03 11:58:21", id="w3c"),
        pytest.param("2024-05-03T11:58", "2024-05-03 11:58:00", id="w3c-minutes"),
        pytest.param("2024-05-03 11:58:21", "2024-05-03 00:00:00", id="no-t-loses-the-time"),
        pytest.param("03.05.2024", "2024-05-03 00:00:00", id="ten-characters-are-dd-mm-yyyy"),
        pytest.param("2024-05-03", None, id="ten-characters-in-iso-order-are-no-date"),
        pytest.param("", None, id="empty"),
    ],
)
def test_set_date_time_reads_the_text_as_kodi_does(value: str, read: str | None) -> None:
    """``setDateTime`` reads 10 characters as DD.MM.YYYY and any other text as W3C.

    Expectations worked out by hand from ``ListItem::setDateTimeRaw`` and
    ``CDateTime::SetFromW3CDateTime`` (20.5 and 21.3): the time counts only after a ``T``.

    Args:
        value: The text given.
        read: The item's date-time, ``None`` for an invalid one.
    """
    item = xbmcgui.ListItem("a.jpg")

    item.setDateTime(value)

    assert item.fake_date_time == read


def test_set_date_time_refuses_a_time_zone_the_fake_does_not_model() -> None:
    """Kodi converts a zoned time to local time; the fake fails instead of making one up."""
    with pytest.raises(NotImplementedError):
        xbmcgui.ListItem("a.jpg").setDateTime("2024-05-03T11:58:21Z")


@pytest.mark.parametrize("value", ["2024-05-03 11:58:21", "2024:05:03 11:58:21", ""])
def test_picture_info_tag_rejects_non_w3c_date_time(value: str) -> None:
    """Kodi parses the value as W3C; other forms silently lose the time, so the fake refuses.

    Args:
        value: A date-time string that is not W3C.
    """
    with pytest.raises(ValueError):
        xbmcgui.ListItem("a.jpg").getPictureInfoTag().setDateTimeTaken(value)


class _Manager(xbmcgui.WindowXMLDialog):
    """A window that records what Kodi calls on it."""

    def __init__(self, xml: str, path: str) -> None:
        """Create the window.

        Args:
            xml: The window XML file name.
            path: The addon path.
        """
        super().__init__(xml, path)
        self.calls: list[str] = []

    def onInit(self) -> None:
        """Record the call and focus the list."""
        self.calls.append("init")
        self.setFocusId(50)

    def onAction(self, action: xbmcgui.Action) -> None:
        """Record the action and close on back.

        Args:
            action: The action.
        """
        self.calls.append(f"action {action.getId()}")
        if action.getId() == xbmcgui.ACTION_NAV_BACK:
            self.close()

    def onClick(self, controlId: int) -> None:
        """Record the click.

        Args:
            controlId: The clicked control.
        """
        self.calls.append(f"click {controlId} focus {self.getFocusId()}")


def test_window_do_modal_runs_init_then_scripted_events_until_close() -> None:
    """``doModal`` calls ``onInit``, then delivers scripted input until the window closes."""
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList, 9001: xbmcgui.ControlButton}
    fakekodi.state.script_window(
        fakekodi.click(9001),
        fakekodi.press(xbmcgui.ACTION_NAV_BACK),
        fakekodi.press(xbmcgui.ACTION_PAUSE),
    )
    window = _Manager("w.xml", "/addon")

    window.doModal()

    assert window.calls == ["init", "click 9001 focus 9001", f"action {xbmcgui.ACTION_NAV_BACK}"]
    assert len(fakekodi.state.window_events) == 1
    assert fakekodi.state.windows == [window]


@pytest.mark.parametrize("action_id", [xbmcgui.ACTION_NAV_BACK, xbmcgui.ACTION_PREVIOUS_MENU])
def test_window_default_on_action_closes_on_back(action_id: int) -> None:
    """Without an ``onAction`` override, back and previous-menu close the window, as in Kodi.

    Args:
        action_id: A back-type action.
    """
    fakekodi.state.script_window(fakekodi.press(action_id))

    xbmcgui.WindowXMLDialog("w.xml", "/addon").doModal()

    assert len(fakekodi.state.window_events) == 0


def test_action_made_by_python_has_kodis_default_id_and_button_code() -> None:
    """``Action()`` has Kodi's defaults: ID -1 and button code 0 (``legacy/Window.h``)."""
    action = xbmcgui.Action()

    assert (action.getId(), action.getButtonCode()) == (-1, 0)


class _Keys(xbmcgui.WindowXMLDialog):
    """A window that notes the ID and the button code of each action, then closes."""

    def __init__(self, xml: str, path: str) -> None:
        """Create the window.

        Args:
            xml: The window XML file name.
            path: The addon path.
        """
        super().__init__(xml, path)
        self.seen: list[tuple[int, int]] = []

    def onAction(self, action: xbmcgui.Action) -> None:
        """Note the action and close.

        Args:
            action: The action.
        """
        self.seen.append((action.getId(), action.getButtonCode()))
        self.close()


def test_key_delivers_a_key_no_keymap_maps_as_no_action_with_its_button_code() -> None:
    """A key unmapped for the window reaches ``onAction`` as ``ACTION_NONE`` (0) with its code."""
    fakekodi.state.script_window(fakekodi.key(0xF087))
    window = _Keys("w.xml", "/addon")

    window.doModal()

    assert window.seen == [(0, 0xF087)]


def test_press_delivers_a_mapped_key_with_its_button_code() -> None:
    """A keymap action carries the key's code (``CAction(actionID, name, key)``, Action.cpp).

    The keyboard's Backspace is mapped to Back: ``ACTION_NAV_BACK`` with ``0xF008`` (T238).
    """
    fakekodi.state.script_window(fakekodi.press(xbmcgui.ACTION_NAV_BACK, button_code=0xF008))
    window = _Keys("w.xml", "/addon")

    window.doModal()

    assert window.seen == [(xbmcgui.ACTION_NAV_BACK, 0xF008)]


def test_press_without_a_button_code_delivers_code_zero() -> None:
    """An action without a key, such as a remote's, has button code 0 as before."""
    fakekodi.state.script_window(fakekodi.press(xbmcgui.ACTION_NAV_BACK))
    window = _Keys("w.xml", "/addon")

    window.doModal()

    assert window.seen == [(xbmcgui.ACTION_NAV_BACK, 0)]


def test_ok_key_clicks_the_focused_control_then_delivers_select() -> None:
    """Kodi gives a key's OK to the focused control (a click), then calls ``onAction`` (T179).

    ``CGUIBaseContainer::OnAction`` and ``CGUIButtonControl::OnAction`` turn ACTION_SELECT_ITEM
    into ``GUI_MSG_CLICKED`` (``onClick``); ``WindowXML::OnAction`` calls Python's ``onAction``
    after the window handled the action.
    """
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList, 9001: xbmcgui.ControlButton}
    fakekodi.state.script_window(
        fakekodi.press_ok(),
        fakekodi.click(9001),
        fakekodi.press_ok(),
        fakekodi.press(xbmcgui.ACTION_NAV_BACK),
    )
    window = _Manager("w.xml", "/addon")

    window.doModal()

    assert window.calls == [
        "init",
        "click 50 focus 50",
        f"action {xbmcgui.ACTION_SELECT_ITEM}",
        "click 9001 focus 9001",
        "click 9001 focus 9001",
        f"action {xbmcgui.ACTION_SELECT_ITEM}",
        f"action {xbmcgui.ACTION_NAV_BACK}",
    ]


def test_ok_key_without_focus_only_focuses_the_default_control() -> None:
    """With no control focused, ``CGUIWindow::OnAction`` focuses the default control and drops OK.

    Python's ``onAction`` still runs; ``onClick`` does not. The next OK reaches the list. Here the
    list (the default control) lost the focus while it was empty and has an item again.
    """
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList}
    fakekodi.state.window_default_controls["w.xml"] = 50
    fakekodi.state.script_window(
        lambda window: xbmcgui.ListItem("a").setLabel("b"),
        lambda window: _list_50(window).addItem("a"),
        fakekodi.press_ok(),
        fakekodi.press_ok(),
        fakekodi.press(xbmcgui.ACTION_NAV_BACK),
    )
    window = _Manager("w.xml", "/addon")

    window.doModal()

    assert window.calls == [
        "init",
        f"action {xbmcgui.ACTION_SELECT_ITEM}",
        "click 50 focus 50",
        f"action {xbmcgui.ACTION_SELECT_ITEM}",
        f"action {xbmcgui.ACTION_NAV_BACK}",
    ]


def test_ok_key_without_focus_or_default_control_leaves_no_control_focused() -> None:
    """A window whose XML names no default control (Kodi's 0) still has no focus after OK.

    ``CGUIWindow::OnMessage`` ignores ``GUI_MSG_SETFOCUS`` for control 0; ``onAction`` still runs.
    """
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList}
    fakekodi.state.script_window(fakekodi.press_ok())
    window = _Keys("w.xml", "/addon")

    window.doModal()

    assert window.seen == [(xbmcgui.ACTION_SELECT_ITEM, 0)]
    with pytest.raises(RuntimeError):
        window.getFocusId()


def test_window_without_scripted_input_fails_instead_of_hanging() -> None:
    """A modal window with no input left would block forever in Kodi; the fake fails."""
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList}

    with pytest.raises(AssertionError, match=r"w\.xml"):
        _Manager("w.xml", "/addon").doModal()


def test_window_get_control_fails_for_unregistered_id() -> None:
    """``getControl`` raises ``RuntimeError`` for a control the layout lacks, as Kodi does."""
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList}

    with pytest.raises(RuntimeError, match="51"):
        xbmcgui.WindowXMLDialog("w.xml", "/addon").getControl(51)


def test_each_window_gets_fresh_controls() -> None:
    """Two windows from the same XML do not share control state."""
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList}
    first = xbmcgui.WindowXMLDialog("w.xml", "/addon")
    first_list = first.getControl(50)
    assert isinstance(first_list, xbmcgui.ControlList)
    first_list.addItem("a")

    second_list = xbmcgui.WindowXMLDialog("w.xml", "/addon").getControl(50)

    assert isinstance(second_list, xbmcgui.ControlList)
    assert (second_list.size(), second_list.getId()) == (0, 50)


def test_window_without_focus_fails_get_focus_id() -> None:
    """``getFocusId`` raises when no control has focus, as Kodi does."""
    with pytest.raises(RuntimeError):
        xbmcgui.WindowXMLDialog("w.xml", "/addon").getFocusId()


def test_control_list_selection_follows_items() -> None:
    """An empty list has no selection; adding selects the first; ``selectItem`` moves it."""
    control = xbmcgui.ControlList(0, 0, 400, 300)
    empty = (control.getSelectedPosition(), control.getSelectedItem())
    control.addItem("a")
    control.addItem(xbmcgui.ListItem("b"))
    first = control.getSelectedPosition()
    control.selectItem(1)
    selected = control.getSelectedItem()

    assert empty == (-1, None)
    assert first == 0
    assert selected is not None and selected.getLabel() == "b"
    assert control.getListItem(0).getLabel() == "a"


def test_control_list_reset_clears_items_and_selection() -> None:
    """``reset`` empties the list."""
    control = xbmcgui.ControlList(0, 0, 400, 300)
    control.addItem("a")

    control.reset()

    assert (control.size(), control.getSelectedPosition()) == (0, -1)


def test_control_list_get_list_item_out_of_range_fails() -> None:
    """Reading past the end raises, as Kodi does."""
    control = xbmcgui.ControlList(0, 0, 400, 300)
    control.addItem("a")

    with pytest.raises(RuntimeError):
        control.getListItem(1)


@pytest.mark.parametrize("kind", [xbmcgui.ControlLabel, xbmcgui.ControlButton])
def test_label_control_built_in_python_shows_its_constructor_label(
    kind: type[xbmcgui.ControlLabel | xbmcgui.ControlButton],
) -> None:
    """A label or button created with Kodi's arguments shows the label it was given.

    Args:
        kind: The control class.
    """
    assert kind(0, 0, 400, 40, "앨범 「가족」").getLabel() == "앨범 「가족」"


@pytest.mark.parametrize(
    ("kind", "shown"),
    [
        (xbmcgui.ControlButton, "서울 Korea"),
        (xbmcgui.ControlRadioButton, "서울 Korea"),
        (xbmcgui.ControlLabel, ""),
    ],
    ids=["button", "radiobutton", "label"],
)
def test_empty_label_is_ignored_by_buttons_but_set_on_labels(
    kind: type[xbmcgui.ControlLabel | xbmcgui.ControlButton | xbmcgui.ControlRadioButton],
    shown: str,
) -> None:
    """``setLabel("")`` keeps a button's text, as Kodi 21.3 does; a label is emptied.

    ``ControlButton::setLabel`` and ``ControlRadioButton::setLabel`` set the text only for a
    non-empty label (xbmc/interfaces/legacy/Control.cpp, lines 256 and 648); ``ControlLabel``
    sets it always. A radio button has no ``getLabel``, so its label is read from the fake.

    Args:
        kind: The control class.
        shown: The text after the empty label.
    """
    control = kind(0, 0, 400, 40, "")
    control.setLabel("서울 Korea")

    control.setLabel("")

    assert control._label == shown


def test_image_control_built_in_python_shows_its_constructor_image() -> None:
    """An image control created with Kodi's arguments shows the image it was given."""
    assert xbmcgui.ControlImage(0, 0, 64, 64, "/m/사진.png").fake_image == "/m/사진.png"


def test_fade_label_cycles_through_the_labels_added_until_reset() -> None:
    """``addLabel`` adds a label the fade label cycles through; ``reset`` drops them all (T175)."""
    control = xbmcgui.ControlFadeLabel(0, 0, 660, 40)
    control.addLabel("/사진/2024")
    control.addLabel("smb://nas/pics")
    added = list(control.fake_labels)

    control.reset()

    assert (added, control.fake_labels) == (["/사진/2024", "smb://nas/pics"], [])


def test_window_builds_a_fade_label_with_no_labels() -> None:
    """A fade label of an XML window comes with no label and its ID, as the window built it."""
    fakekodi.state.window_layouts["w.xml"] = {33: xbmcgui.ControlFadeLabel}

    control = xbmcgui.WindowXMLDialog("w.xml", "/addon").getControl(33)

    assert isinstance(control, xbmcgui.ControlFadeLabel)
    assert (control.fake_labels, control.getId()) == ([], 33)


def test_control_list_add_items_appends_every_item_and_selects_the_first() -> None:
    """``addItems`` takes labels and items in one call, after the items already there (T179)."""
    control = xbmcgui.ControlList(0, 0, 400, 300)
    control.addItems([])
    after_none = (control.size(), control.getSelectedPosition())
    control.addItems(["a", xbmcgui.ListItem("앨범 「가족」")])
    control.addItems(["c"])

    labels = [control.getListItem(i).getLabel() for i in range(control.size())]
    assert (after_none, labels) == ((0, -1), ["a", "앨범 「가족」", "c"])
    assert control.getSelectedPosition() == 0


# --- focus and Kodi's main loop (T179) -----------------------------------------------------------
# A non-offscreen ``ListItem`` call takes Kodi's GUI lock, so a main-loop pass may run before it
# goes on; in it ``CGUIWindow::DoProcess`` takes the focus away from a focused list left empty.


def _note_focus(seen: list[int | None]) -> fakekodi.WindowEvent:
    """Make a window event that notes the focused control.

    Args:
        seen: Where to note it; ``None`` when no control has the focus.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused control.

        Args:
            window: The open window.
        """
        try:
            seen.append(window.getFocusId())
        except RuntimeError:
            seen.append(None)

    return event


def _list_50(window: xbmcgui.WindowXMLDialog) -> xbmcgui.ControlList:
    """Give the window's list, control 50.

    Args:
        window: The window.

    Returns:
        The list.
    """
    control = window.getControl(50)
    assert isinstance(control, xbmcgui.ControlList)
    return control


def _focus_after(
    *events: fakekodi.WindowEvent, items: int = 0, default: int = 50
) -> list[int | None]:
    """Open a window whose list (50) has the focus, run events in it, note the focus, close it.

    The window has the list and a button (9001).

    Args:
        *events: The events, run after the list took the focus.
        items: How many items the list holds before the events.
        default: The window's default control; 0 for none.

    Returns:
        The focused control after the events; ``None`` if none has it.
    """
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList, 9001: xbmcgui.ControlButton}
    if default:
        fakekodi.state.window_default_controls["w.xml"] = default
    seen: list[int | None] = []
    fakekodi.state.script_window(
        lambda window: _list_50(window).addItems(["x"] * items),
        lambda window: window.setFocusId(50),
        *events,
        _note_focus(seen),
        fakekodi.press(xbmcgui.ACTION_NAV_BACK),
    )
    xbmcgui.WindowXMLDialog("w.xml", "/addon").doModal()
    return seen


# Every ListItem method the fake has takes XBMCAddonUtils::GuiLock in Kodi 20.5 and 21.3
# (xbmc/interfaces/legacy/ListItem.cpp); the constructor does not.
_GUI_LOCKED_CALLS = {
    "getLabel": lambda item: item.getLabel(),
    "setLabel": lambda item: item.setLabel("b"),
    "getLabel2": lambda item: item.getLabel2(),
    "setLabel2": lambda item: item.setLabel2("b"),
    "getPath": lambda item: item.getPath(),
    "setPath": lambda item: item.setPath("/b"),
    "setArt": lambda item: item.setArt({"icon": "a.png"}),
    "getArt": lambda item: item.getArt("icon"),
    "setProperty": lambda item: item.setProperty("header", "true"),
    "getProperty": lambda item: item.getProperty("header"),
    "select": lambda item: item.select(True),
    "isSelected": lambda item: item.isSelected(),
    "getPictureInfoTag": lambda item: item.getPictureInfoTag(),
    "setInfo": lambda item: item.setInfo("pictures", {"size": "1"}),
}


@pytest.mark.parametrize("call", list(_GUI_LOCKED_CALLS.values()), ids=list(_GUI_LOCKED_CALLS))
def test_list_item_call_takes_the_focus_from_a_focused_empty_list(
    call: Callable[[xbmcgui.ListItem], object],
) -> None:
    """With the focused list empty, a ``ListItem`` call leaves the window without focus.

    ``CGUIBaseContainer::CanFocus`` is false without items, so ``CGUIWindow::DoProcess`` sends the
    focus to the default control: the list itself here, as in the album list window. The
    ``GUI_MSG_SETFOCUS`` handler unfocuses the list, then cannot focus it.

    Args:
        call: The ``ListItem`` call.
    """
    item = xbmcgui.ListItem("a")

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Make the call while the window shows.

        Args:
            window: The open window.
        """
        call(item)

    assert _focus_after(event) == [None]


@pytest.mark.parametrize(("default", "focused"), [(9001, 9001), (0, 50)], ids=["button", "none"])
def test_list_item_call_moves_the_lost_focus_to_the_default_control(
    default: int, focused: int
) -> None:
    """A default control that can take the focus gets it; without one (0) the list keeps it.

    ``CGUIWindow::OnMessage`` ignores ``GUI_MSG_SETFOCUS`` for control 0, unfocusing nothing.

    Args:
        default: The window's ``<defaultcontrol>``; 0 for none.
        focused: The focused control afterwards.
    """
    item = xbmcgui.ListItem("a")

    assert _focus_after(lambda window: item.setArt({}), default=default) == [focused]


@pytest.mark.parametrize(
    ("items", "offscreen"), [(1, False), (0, True)], ids=["list-with-items", "offscreen-item"]
)
def test_list_item_call_keeps_the_focus_of_a_list_with_items_or_from_an_offscreen_item(
    items: int, offscreen: bool
) -> None:
    """A list with items can keep the focus; an offscreen item takes no GUI lock in Kodi.

    Args:
        items: How many items the focused list holds.
        offscreen: Whether the item was created with ``offscreen=True``.
    """
    item = xbmcgui.ListItem("a", offscreen=offscreen)

    assert _focus_after(lambda window: item.setProperty("k", "v"), items=items) == [50]


def test_list_item_call_does_not_touch_a_window_that_is_not_shown() -> None:
    """Kodi processes only the windows it shows: a window not (or no longer) open keeps focus."""
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList}
    fakekodi.state.window_default_controls["w.xml"] = 50
    window = xbmcgui.WindowXMLDialog("w.xml", "/addon")
    window.setFocusId(50)

    xbmcgui.ListItem("a").select(True)

    assert window.getFocusId() == 50


@pytest.mark.parametrize("call", list(_GUI_LOCKED_CALLS.values()), ids=list(_GUI_LOCKED_CALLS))
def test_gui_locked_list_item_call_is_counted(call: Callable[[xbmcgui.ListItem], object]) -> None:
    """Each call of a ``ListItem`` that is not offscreen counts as one GUI lock (T182).

    Args:
        call: The ``ListItem`` call.
    """
    item = xbmcgui.ListItem("a")

    call(item)

    assert fakekodi.state.gui_lock_calls == 1


@pytest.mark.parametrize("call", list(_GUI_LOCKED_CALLS.values()), ids=list(_GUI_LOCKED_CALLS))
def test_offscreen_list_item_call_takes_no_gui_lock(
    call: Callable[[xbmcgui.ListItem], object],
) -> None:
    """An offscreen item takes no GUI lock in Kodi, so none of its calls is counted (T182).

    Args:
        call: The ``ListItem`` call.
    """
    item = xbmcgui.ListItem("a", offscreen=True)

    call(item)

    assert fakekodi.state.gui_lock_calls == 0


def test_creating_a_list_item_takes_no_gui_lock() -> None:
    """Kodi's ``ListItem`` constructor takes no GUI lock, offscreen or not (T182)."""
    xbmcgui.ListItem("a", "b", "/p")

    assert fakekodi.state.gui_lock_calls == 0


# --- the active window (Kodi's window manager) ---------------------------------------------------


def test_current_window_id_of_a_fresh_kodi_is_home() -> None:
    """A fresh fake Kodi shows the Home window (``WINDOW_HOME`` 10000)."""
    assert xbmcgui.getCurrentWindowId() == 10000


def test_current_window_id_is_the_window_the_test_made_active() -> None:
    """``getCurrentWindowId`` reads the active window a test sets, such as Pictures (10002)."""
    fakekodi.state.window_id = 10002

    assert xbmcgui.getCurrentWindowId() == 10002
