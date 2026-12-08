"""The poster picker window (task T182): a choice list with a preview of the cursor's picture.

- :func:`pick` opens ``script-picturelib-poster.xml`` modally on a list of choices, each a label
  and the image the preview shows for it, with the cursor on the current choice. Kodi's own select
  dialog has no room for a preview, and a script cannot add controls to a skin's dialog.
- The preview follows the cursor in the skin alone: each item carries its image as ``thumb`` art,
  which the preview reads (``Container(50).ListItem.Art(thumb)``); no Python runs per cursor move.
- OK or a click on a row picks it; the Cancel button and back close without a choice.
- The items are built offscreen: an item that is not takes Kodi's GUI lock for its art, and Kodi
  may run a frame at each such call, too slow for thousands of choices. The list then gets them in
  one call and the focus last: Kodi focuses the default control as the window opens, while the
  list is still empty, which fails, and the first key would only focus it (T179, T180).
"""

from __future__ import annotations

from typing import NamedTuple, Sequence

from ..kodi import window
from . import common

XML_FILE = "script-picturelib-poster.xml"


class Choice(NamedTuple):
    """A row of the picker.

    Attributes:
        label: What the row shows.
        image: The absolute path or URL of the image the preview shows, without credentials.
    """

    label: str
    image: str


class PosterPickerWindow(window.Dialog):
    """The poster picker window.

    Attributes:
        chosen: The position of the picked choice; ``None`` if the user canceled. Read after the
            window closes.
    """

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        *,
        choices: Sequence[Choice],
        current: int,
    ) -> None:
        """Create the window; it is filled as it opens.

        Args:
            xmlFilename: The XML file name.
            scriptPath: The addon path.
            defaultSkin: The skin folder.
            defaultRes: The resolution folder.
            choices: The choices, in the order shown.
            current: The position of the choice the cursor starts on.
        """
        super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
        self._choices = choices
        self._current = current
        self.chosen: int | None = None

    def onInit(self) -> None:
        """List the choices with the cursor on the current one, and focus the list."""
        control = self.list_control(common.POSTER_LIST)
        items = [
            window.list_item(choice.label, art={"thumb": choice.image}, offscreen=True)
            for choice in self._choices
        ]
        control.addItems(items)
        control.selectItem(self._current)
        self.setFocusId(common.POSTER_LIST)

    def onClick(self, controlId: int) -> None:
        """Pick the clicked row, or close without a choice on Cancel.

        Args:
            controlId: The clicked control.
        """
        if controlId == common.POSTER_LIST:
            self.chosen = self.list_control(common.POSTER_LIST).getSelectedPosition()
            self.close()
        elif controlId == common.POSTER_CANCEL:
            self.close()


def pick(choices: Sequence[Choice], current: int) -> int | None:
    """Let the user pick one of the choices in the poster picker, modally.

    Args:
        choices: The choices, in the order shown.
        current: The position of the choice the cursor starts on.

    Returns:
        The position of the picked choice; ``None`` if the user canceled.
    """
    return window.show(PosterPickerWindow, XML_FILE, choices=choices, current=current).chosen
