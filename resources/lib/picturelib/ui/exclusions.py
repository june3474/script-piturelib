"""The setting "Manage excluded paths" (tasks T063, T192, PRD §7.3.3, spec FR-021).

The exclusion paths ("never add again", PRD §7.3.2) are listed in the add-on's own window,
``script-picturelib-exclusions.xml``, folders with a trailing ``/``. Enter (a click on the list),
Space and 0 (``common.is_toggle``) select or deselect the cursor's path; a hint under the list says
so. Kodi's own multiselect dialog toggles with Enter only, and a script cannot add keys or a hint
to it (T192). OK releases the selected paths in one ``exclusion_edit`` write job; the next scan
registers them again. OK with nothing selected, Cancel and back release nothing. No picture
changes, so ``PictureLib.LibraryVersion`` stays. The paths are identity keys, which have no
credentials (constitution III).

The rows are built offscreen and added in one call, and the list takes the focus last, so the first
key is not lost (T179, T180, T182).
"""

from __future__ import annotations

from typing import Sequence

from ..kodi import ui, window
from ..library import writer
from ..storage import db
from ..storage import exclusions as exclusion_paths
from . import common

XML_FILE = "script-picturelib-exclusions.xml"
_LABEL = 30607
_NONE = 30126
_RELEASED = 30127


class ExclusionsWindow(window.Dialog):
    """The excluded paths picker.

    Attributes:
        picked: The positions of the paths to release, in the order selected; empty if the user
            canceled or selected none. Read after the window closes.
    """

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        *,
        paths: Sequence[str],
    ) -> None:
        """Create the window; it is filled as it opens.

        Args:
            xmlFilename: The XML file name.
            scriptPath: The addon path.
            defaultSkin: The skin folder.
            defaultRes: The resolution folder.
            paths: The paths as shown, in order.
        """
        super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
        self._paths = paths
        self._selection = common.Selection()
        self.picked: list[int] = []

    def onInit(self) -> None:
        """List the paths, and focus the list."""
        items = [window.list_item(path, offscreen=True) for path in self._paths]
        self._list().addItems(items)
        self.setFocusId(common.EXCLUSIONS_LIST)

    def onAction(self, action: window.Action) -> None:
        """Toggle the cursor's path with Space or 0 on the list; back closes the window.

        Args:
            action: The action.
        """
        on_list = self.getFocusId() == common.EXCLUSIONS_LIST
        if on_list and common.is_toggle(action.getId()):
            self._selection.toggle(self._list())
        else:
            super().onAction(action)

    def onClick(self, controlId: int) -> None:
        """Toggle the clicked path (Enter); OK keeps the selection and closes; Cancel closes.

        Args:
            controlId: The clicked control.
        """
        if controlId == common.EXCLUSIONS_LIST:
            self._selection.toggle(self._list())
        elif controlId == common.EXCLUSIONS_OK:
            self.picked = self._selection.positions()
            self.close()
        elif controlId == common.EXCLUSIONS_CANCEL:
            self.close()

    def _list(self) -> window.ControlList:
        """Give the path list control.

        Returns:
            The list.
        """
        return self.list_control(common.EXCLUSIONS_LIST)


def _release(job: writer.WriteJob, keys: Sequence[str]) -> int:
    """Release exclusion paths in one transaction, inside the job.

    Args:
        job: The running job.
        keys: The identity keys to release.

    Returns:
        How many were released.
    """
    with db.transaction(job.conn):
        for key in keys:
            exclusion_paths.remove(job.conn, key)
    return len(keys)


def run() -> None:
    """Show the exclusion paths and release the ones the user selects."""
    conn = db.open_library()
    try:
        listed = exclusion_paths.list_all(conn)
    finally:
        conn.close()
    if not listed:
        ui.notify(_NONE)
        return
    shown = [e.identity_key + ("/" if e.kind == "folder" else "") for e in listed]
    picked = window.show(ExclusionsWindow, XML_FILE, paths=shown).picked
    if not picked:
        return
    keys = [listed[index].identity_key for index in picked]
    released = writer.run_write_job(
        "exclusion_edit", _LABEL, lambda job: _release(job, keys), bump_version=False
    )
    if released is not None:
        ui.notify(_RELEASED, count=released)
