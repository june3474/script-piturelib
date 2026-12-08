"""The smart album manager's folder selection window (task T263b, spec FR-065, PRD §7.11.3).

- :func:`choose_folder` opens ``script-picturelib-folder.xml`` modally from the path row's value
  button (album-manager-ui.md §4) and gives the chosen folder's identity key, or ``None``.
- The window starts at the Picture Source roots, whatever the row holds (user decision
  2026-12-07): the current ``sources.xml`` roots that own registered pictures, read from the
  library as the standard album manager's Folders/Files tab reads them (``storage.browse``).
  Restricted Sources are listed too: the restriction applies to the external lookup and the
  slideshow only, not to the management windows (FR-060).
- Folders only, never picture files, each with the folder icon and its item count. OK on a folder
  enters it: ``..`` then its subfolders. OK on ``..`` goes up one level.
- ``Select`` gives the open folder; it is disabled at the Source list, where no folder is open.
  ``Cancel`` and back close without a choice.
- The location under the title is "Picture Sources", or the open folder's path without
  credentials (identity keys carry none; it goes through ``redact`` all the same), its front cut
  so its end stays visible.
- The rows are built offscreen and added in one call, then the list is focused (T179, T180,
  T182); an empty list cannot take the focus, which then goes to ``Cancel``.
"""

from __future__ import annotations

from typing import Collection, NamedTuple, Sequence, cast

from ..domain.redact import redact
from ..kodi import ui, window
from ..library import sources
from ..storage import browse, db
from . import common, smart_edit

XML_FILE = "script-picturelib-folder.xml"

# The display columns of the location label: 1120 px of font13 at about 12 px a column (measured in
# Kodi 21.3 Estuary, 2026-12-07: 100 columns would run past the label and lose the path's end).
LOCATION_COLUMNS = 88
_PICTURE_SOURCES = 30243
_FOLDER_ICON = "DefaultFolder.png"
_UP_ICON = "DefaultFolderBack.png"


class _Row(NamedTuple):
    """A row of the folder list.

    Attributes:
        key: The folder's identity key; ``None`` for ``..``.
        name: What the row shows.
        count_label: The folder's item count with its unit; empty for ``..``.
        icon: The row's icon.
    """

    key: str | None
    name: str
    count_label: str
    icon: str


_UP = _Row(None, "..", "", _UP_ICON)


def _rows(roots: Collection[str], folder: str | None) -> list[_Row]:
    """Read the rows of a level from the library.

    Args:
        roots: The identity keys of the current Source roots.
        folder: The open folder's identity key; ``None`` for the Source list.

    Returns:
        The Source roots; or ``..`` then the open folder's subfolders.
    """
    conn = db.open_library()
    try:
        if folder is None:
            views = browse.source_root_folders(conn, roots)
        else:
            views = browse.child_folders(conn, roots, folder)
    finally:
        conn.close()
    rows = [_Row(v.key, v.name, common.count_text(v.picture_count), _FOLDER_ICON) for v in views]
    return rows if folder is None else [_UP, *rows]


class FolderPickerWindow(window.Dialog):
    """The folder selection window.

    Attributes:
        chosen: The chosen folder's identity key; ``None`` if the user canceled. Read after the
            window closes.
    """

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        *,
        roots: Collection[str],
    ) -> None:
        """Create the window; it is filled as it opens.

        Args:
            xmlFilename: The XML file name.
            scriptPath: The addon path.
            defaultSkin: The skin folder.
            defaultRes: The resolution folder.
            roots: The identity keys of the current Source roots.
        """
        super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
        self._roots = roots
        self._trail: list[str] = []
        self._shown: Sequence[_Row] = []
        self.chosen: str | None = None

    def onInit(self) -> None:
        """List the Source roots."""
        self._fill()

    def onClick(self, controlId: int) -> None:
        """Open the clicked row, pick the open folder, or close without a choice.

        Args:
            controlId: The clicked control.
        """
        if controlId == common.FOLDER_LIST:
            self._open_row()
        elif controlId == common.FOLDER_SELECT and self._trail:
            self.chosen = self._trail[-1]
            self.close()
        elif controlId == common.FOLDER_CANCEL:
            self.close()

    def _open_row(self) -> None:
        """Enter the cursor's folder, or go up one level on ``..``.

        An empty list takes neither the focus nor a click, so the cursor is on a row.
        """
        position = self.list_control(common.FOLDER_LIST).getSelectedPosition()
        key = self._shown[position].key
        if key is None:
            self._trail.pop()
        else:
            self._trail.append(key)
        self._fill()

    def _fill(self) -> None:
        """Show the open level: its rows, the location, ``Select``'s state, then the focus."""
        folder = self._trail[-1] if self._trail else None
        self._shown = _rows(self._roots, folder)
        items = [
            window.list_item(row.name, row.count_label, art={"icon": row.icon}, offscreen=True)
            for row in self._shown
        ]
        control = self.list_control(common.FOLDER_LIST)
        # Back to back: an empty focused list would lose the focus for good (T180).
        control.reset()
        control.addItems(items)
        location = cast(window.ControlLabel, self.getControl(common.FOLDER_LOCATION))
        if folder is None:
            location.setLabel(ui.tr(_PICTURE_SOURCES))
        else:
            location.setLabel(smart_edit.path_label(redact(folder), LOCATION_COLUMNS))
        self.getControl(common.FOLDER_SELECT).setEnabled(folder is not None)
        self.setFocusId(common.FOLDER_LIST if items else common.FOLDER_CANCEL)


def choose_folder(current: str | None) -> str | None:
    """Let the user choose a folder in the folder selection window, modally.

    Args:
        current: The path row's current folder identity key, or ``None``. Unused: the window
            always starts at the Source list (user decision 2026-12-07).

    Returns:
        The chosen folder's identity key; ``None`` if the user canceled.
    """
    roots = [root.identity_root for root in sources.load_sources().roots]
    return window.show(FolderPickerWindow, XML_FILE, roots=roots).chosen
