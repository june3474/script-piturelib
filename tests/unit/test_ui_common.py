"""Tests for the helpers shared by the management windows, ``ui/common.py`` (tasks T094).

album-manager-ui.md §1 and research R14: the selection toggle keys, multiple selection shown with
``ListItem.select`` and kept in the order the user selected, the "discard your changes?"
confirmation, and the save notification with the FR-054 count. Run against the fake ``xbmcgui``;
every expected value is a hand-written literal.
"""

from __future__ import annotations

import fakekodi
import pytest
import xbmcgui
from picturelib.ui import common


def _list(*labels: str) -> xbmcgui.ControlList:
    """Build a filled list control, its first item focused.

    Args:
        *labels: The item labels.

    Returns:
        The list.
    """
    control = xbmcgui.ControlList(0, 0, 400, 300)
    for label in labels:
        control.addItem(xbmcgui.ListItem(label))
    return control


def _selected(control: xbmcgui.ControlList) -> list[str]:
    """List the labels of the items shown selected (``ListItem.IsSelected``).

    Args:
        control: The list.

    Returns:
        The labels, in list order.
    """
    items = (control.getListItem(i) for i in range(control.size()))
    return [item.getLabel() for item in items if item.isSelected()]


def _toggle_at(selection: common.Selection, control: xbmcgui.ControlList, *where: int) -> None:
    """Focus positions one after another and toggle each.

    Args:
        selection: The selection.
        control: The list.
        *where: The positions, in order.
    """
    for position in where:
        control.selectItem(position)
        selection.toggle(control)


# --- toggle keys (research R14) --------------------------------------------------------------


@pytest.mark.parametrize(
    ("action_id", "toggles"),
    [
        (8, True),  # ACTION_HIGHLIGHT_ITEM
        (12, True),  # ACTION_PAUSE: Space in the global keymap
        (58, True),  # REMOTE_0: remote 0 in the global keymap
        (7, False),  # ACTION_SELECT_ITEM: OK opens or runs
        (117, False),  # ACTION_CONTEXT_MENU: the menu, which offers the toggle
        (10, False),  # ACTION_PREVIOUS_MENU
        (92, False),  # ACTION_NAV_BACK
        (59, False),  # REMOTE_1
        (0, False),
    ],
)
def test_toggle_keys_are_highlight_space_and_remote_zero(action_id: int, toggles: bool) -> None:
    """Only the three R14 actions toggle the selection.

    Args:
        action_id: A Kodi action ID.
        toggles: Whether it toggles.
    """
    assert common.is_toggle(action_id) is toggles


def test_context_menu_toggle_entry_is_select_deselect(kodi: fakekodi.State) -> None:
    """The context menu entry that toggles is shown as "Select/Deselect".

    Args:
        kodi: The fake Kodi state.
    """
    kodi.script_dialog("contextmenu", -1)

    common.ask_menu_toggle()

    assert kodi.dialog_calls[-1].args["list"] == ["Select/Deselect"]


@pytest.mark.parametrize(("response", "toggles"), [(0, True), (-1, False)])
def test_context_menu_toggles_only_when_the_entry_is_picked(
    kodi: fakekodi.State, response: int, toggles: bool
) -> None:
    """Picking the entry asks for a toggle; back does not.

    Args:
        kodi: The fake Kodi state.
        response: The menu answer.
        toggles: Whether the caller should toggle.
    """
    kodi.script_dialog("contextmenu", response)

    assert common.ask_menu_toggle() is toggles


# --- selection -------------------------------------------------------------------------------


def test_toggle_selects_the_focused_item_and_shows_it_selected() -> None:
    """The focused item becomes selected (``ListItem.select(True)``), and only it."""
    control = _list("가족", "여행", "바다")
    selection = common.Selection()

    _toggle_at(selection, control, 1)

    assert _selected(control) == ["여행"]
    assert selection.positions() == [1]


def test_toggle_again_deselects() -> None:
    """A second toggle on the same item deselects it."""
    control = _list("a", "b")
    selection = common.Selection()

    _toggle_at(selection, control, 0, 0)

    assert (_selected(control), selection.positions()) == ([], [])


def test_selection_keeps_the_order_the_user_selected() -> None:
    """Positions come back in selection order, not list order; a deselected one leaves it."""
    control = _list("a", "b", "c", "d")
    selection = common.Selection()

    _toggle_at(selection, control, 3, 0, 2, 0)

    assert selection.positions() == [3, 2]
    assert _selected(control) == ["c", "d"]


def test_changing_the_given_positions_leaves_the_selection_as_it_is() -> None:
    """The caller gets a copy: sorting or extending it selects nothing."""
    control = _list("a", "b", "c")
    selection = common.Selection()
    _toggle_at(selection, control, 2, 0)

    selection.positions().sort()
    selection.targets(control).append(1)

    assert selection.positions() == [2, 0]


def test_toggle_on_an_empty_list_does_nothing() -> None:
    """An empty list has no focused item to toggle."""
    control = _list()
    selection = common.Selection()

    selection.toggle(control)

    assert selection.positions() == []


@pytest.mark.parametrize(
    ("toggled", "focused", "targets"),
    [
        ((), 2, [2]),  # nothing selected: the focused item
        ((3, 1), 0, [3, 1]),  # the selection, in selection order, whatever has the focus
    ],
    ids=["focused", "selected"],
)
def test_targets_are_the_selection_or_else_the_focused_item(
    toggled: tuple[int, ...], focused: int, targets: list[int]
) -> None:
    """Commands act on the selected items, or on the focused one when none is selected.

    Args:
        toggled: Positions toggled first.
        focused: The position focused afterwards.
        targets: The expected positions.
    """
    control = _list("a", "b", "c", "d")
    selection = common.Selection()
    _toggle_at(selection, control, *toggled)
    control.selectItem(focused)

    assert selection.targets(control) == targets


def test_targets_of_an_empty_list_are_none() -> None:
    """With no item at all there is nothing to act on."""
    assert common.Selection().targets(_list()) == []


def test_clear_deselects_every_item_and_forgets_them() -> None:
    """After clearing, nothing shows selected and the focused item is the target again."""
    control = _list("a", "b", "c")
    selection = common.Selection()
    _toggle_at(selection, control, 0, 2)
    control.selectItem(1)

    selection.clear(control)

    assert (_selected(control), selection.positions()) == ([], [])
    assert selection.targets(control) == [1]


def test_restore_selects_positions_of_a_refilled_list_in_the_order_given() -> None:
    """After a refill, the given positions show selected and are the targets in that order (T178).

    What was selected before is forgotten: the caller cleared it before the refill.
    """
    control = _list("a", "b", "c", "d")
    selection = common.Selection()
    _toggle_at(selection, control, 0)
    selection.clear(control)

    selection.restore(control, [3, 1])

    assert (_selected(control), selection.targets(control)) == (["b", "d"], [3, 1])


def test_restore_of_no_position_leaves_the_focused_item_the_target() -> None:
    """Nothing to restore: nothing shows selected and commands act on the focused item."""
    control = _list("a", "b")
    selection = common.Selection()
    control.selectItem(1)

    selection.restore(control, [])

    assert (_selected(control), selection.targets(control)) == ([], [1])


# --- confirmations and notices ---------------------------------------------------------------


@pytest.mark.parametrize("answer", [True, False])
def test_discard_confirmation_asks_and_returns_the_answer(
    kodi: fakekodi.State, answer: bool
) -> None:
    """Leaving with changes asks "Discard your changes?" (album-manager-ui.md §1).

    Args:
        kodi: The fake Kodi state.
        answer: The user's answer.
    """
    kodi.script_dialog("yesno", answer)

    assert common.confirm_discard() is answer
    assert kodi.dialog_calls[-1].args["message"] == "Discard your changes?"


@pytest.mark.parametrize(
    ("dropped", "shown"),
    [
        (0, "Album saved."),
        (1, "Album saved. Deleted items left out: 1"),
        (12, "Album saved. Deleted items left out: 12"),
    ],
)
def test_save_notice_counts_members_left_out(
    kodi: fakekodi.State, dropped: int, shown: str
) -> None:
    """The save notice says how many deleted members were left out, if any (FR-054).

    Args:
        kodi: The fake Kodi state.
        dropped: The count of :class:`~picturelib.library.albums.SaveResult`.
        shown: The notification text.
    """
    common.notify_saved(dropped)

    assert [(c.method, c.args["message"]) for c in kodi.dialog_calls] == [("notification", shown)]
