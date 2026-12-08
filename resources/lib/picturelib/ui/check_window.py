"""The smart album manager's Check result window (tasks T121, album-manager-ui.md §4).

- :func:`confirm` opens ``script-picturelib-check.xml`` modally on a check's result: its title is
  the result count with its unit, as the album list counts (``Result: 9,500 items``), and the list
  shows immediate subfolders first and then result pictures, each picture's file name and folder.
  A result of 0 items is shown too.
- OK accepts (the focus starts on it); Cancel and back close without accepting.
- The list shows at most :data:`LISTED` rows, folders and pictures together, the first ones; the
  note then says so and the title keeps the full count. Building ten thousand rows would cost
  seconds and show nothing more useful. The rows are built offscreen and added in one call (T179,
  T182).
- Picture parent folders are identity keys, which carry no credentials, and go through ``redact``.
"""

from __future__ import annotations

from typing import NamedTuple, Sequence, cast

from ..domain.redact import redact
from ..kodi import ui, window
from ..library import albums
from ..storage import db, readmodels
from . import common

XML_FILE = "script-picturelib-check.xml"

# How many result pictures the list shows at most.
LISTED = 1000
_FOLDER_ICON = "DefaultFolder.png"

_RESULT = 30360
_FIRST_SHOWN = 30361


class _Row(NamedTuple):
    """A row of the result list.

    Attributes:
        name: The file name.
        detail: The folder holding a picture without credentials, or a folder's item count.
        is_folder: Whether this is a subfolder row.
    """

    name: str
    detail: str
    is_folder: bool


def _rows(listing: albums.CheckListing) -> list[_Row]:
    """Read the rows to list, folders first, within the shared :data:`LISTED` cap.

    Args:
        listing: The checked folder and picture items.

    Returns:
        Folder rows then picture rows; a picture deleted meanwhile is left out.
    """
    folders = [
        _Row(folder.name, common.count_text(folder.picture_count), True)
        for folder in listing.folders[:LISTED]
    ]
    picture_cap = LISTED - len(folders)
    conn = db.open_library()
    try:
        rows = readmodels.picture_rows(
            conn, listing.picture_ids[:picture_cap], readmodels.LocationMode.OFF
        )
    finally:
        conn.close()
    pictures = [_Row(row.file_name, redact(row.parent_key), False) for row in rows]
    return folders + pictures


class CheckWindow(window.Dialog):
    """The Check result window.

    Attributes:
        accepted: Whether the user pressed OK; read after the window closes.
    """

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        *,
        count: int,
        rows: Sequence[_Row],
    ) -> None:
        """Create the window; it is filled as it opens.

        Args:
            xmlFilename: The XML file name.
            scriptPath: The addon path.
            defaultSkin: The skin folder.
            defaultRes: The resolution folder.
            count: How many pictures the result holds.
            rows: The rows to list, in result order.
        """
        super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
        self._count = count
        self._rows = rows
        self.accepted = False

    def onInit(self) -> None:
        """Show the count, the rows and the note; focus OK."""
        self._label(common.CHECK_HEADING).setLabel(
            ui.tr(_RESULT).format(count=common.count_text(self._count))
        )
        new_items = [
            window.list_item(
                row.name,
                row.detail,
                art={"icon": _FOLDER_ICON} if row.is_folder else None,
                properties={"folder": "true"} if row.is_folder else None,
                offscreen=True,
            )
            for row in self._rows
        ]
        self.list_control(common.CHECK_LIST).addItems(new_items)
        note = ""
        if self._count > len(self._rows):
            note = ui.tr(_FIRST_SHOWN).format(shown=f"{len(self._rows):,}")
        self._label(common.CHECK_NOTE).setLabel(note)
        self.setFocusId(common.CHECK_OK)

    def onClick(self, controlId: int) -> None:
        """Accept on OK, or close without accepting on Cancel.

        Args:
            controlId: The clicked control.
        """
        if controlId == common.CHECK_OK:
            self.accepted = True
            self.close()
        elif controlId == common.CHECK_CANCEL:
            self.close()

    def _label(self, control_id: int) -> window.ControlLabel:
        """Give a label control.

        Args:
            control_id: The control.

        Returns:
            The control.
        """
        return cast(window.ControlLabel, self.getControl(control_id))


def confirm(listing: albums.CheckListing) -> bool:
    """Show a check's folder and picture results, modally, for the user to accept.

    Args:
        listing: The checked folder and picture items, and their full count.

    Returns:
        True if the user pressed OK.
    """
    rows = _rows(listing)
    shown = window.show(CheckWindow, XML_FILE, count=listing.count, rows=rows)
    return shown.accepted
