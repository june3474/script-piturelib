"""The album list window (tasks T095, album-manager-ui.md §2, PRD §7.11.1, FR-037).

- Every album is listed with its name, database result count with the unit "items" (``label2``,
  such as ``9,500 items``; "items" since the result can hold video clips) and type
  (``album_type`` property): under the heading "System" the system albums, under "User" the user
  albums by name (:func:`~..library.albums.album_list`); both headings show even when no album
  follows (T176). A heading is an item with the ``header`` property, which the skin draws as a
  group heading; its label is its name with its group's album count, such as "System (5)" (T178).
- A heading folds and unfolds its group (T178): OK on it (a click on the list) rebuilds the list
  without, or again with, the group's albums, and the cursor stays on the heading. The list is
  rebuilt in one go, so it keeps the focus and the next OK acts at once (T179). The count stays
  the group's total while it is folded. A group without albums does not fold. The skin draws a
  chevron from the heading's properties: ``foldable`` if the group has albums, ``collapsed``
  while it is folded. Each run starts with System folded and User unfolded; the folded groups are
  then kept while the script runs, across the windows :func:`run` opens and the list's
  refreshes, and forgotten when it ends.
- The cursor rests on headings as on albums (T178; T176 moved it off them); no command but OK
  acts on a heading, and the selection keys and the context menu do nothing there. The window
  opens on the first album shown, else on the first heading.
- The list shows no poster; an item's only art is its ``icon``, the same for every album type
  (user decisions 2026-11-17): the add-on's white album icon :data:`_ALBUM_ICON`, given as an
  absolute path (:func:`~..kodi.window.media_path`), since Kodi does not resolve list item art
  in the add-on's media folder.
- OK on an album closes the list, which would cover the Pictures window, and opens
  ``/v1/albums?id=`` there. The script then follows that window: when the user backs out of it
  to the window that was under the list, the list opens again; if they leave it for another
  window (such as Home), or Kodi shuts down, the script ends. A picture or video shown full screen
  from it still counts as in it. If it never opens (the listing failed), the list opens again
  after :data:`_OPEN_TIMEOUT` seconds. When the window under the list is Pictures itself, Kodi
  loads the album into it instead of opening a new one, and Back there shows its Sources list: the
  album then counts as open while Pictures shows its URL (``Container.FolderPath``), and "never
  opens" includes Pictures never showing it, which a debug log line records with the folder Kodi
  showed (Tier 2, 2026-11-24). An album whose result count is 0 is not opened; a notice says it
  may be empty or its Source unreachable.
- Selection (research R14, :mod:`.common`): a hint under the list names Space and 0, the keys that
  select and deselect albums. Folding a group deselects its albums; the albums still shown stay
  selected, in their selection order (T178). ``New`` asks for the type: standard opens the
  standard manager, smart the smart manager. ``Edit`` opens the cursor album in the manager of
  its type: the one the cursor last rested on in the list (the skin shows it while the buttons
  have the focus), whatever is selected (T176). ``Delete`` deletes the selected albums in
  selection order, else the cursor album, after a confirmation that names them and the albums
  losing members (PRD §8). With the ``delete_empty_albums`` setting on, it also deletes the albums
  the deletion leaves empty, named after the selected ones; they are not among those losing
  members (T189). System albums are never edited or deleted.
- The list is read again after a save or a deletion, with nothing selected; the cursor stays at
  its position, and the folded groups stay folded.
- Album nodes (PRD §7.6.1, §7.11.1): after the five system albums, the System group shows a row
  per node shown (``library.album_nodes``; Albums by places only while places are shown, read
  from the location settings as the lookup reads them), in the nodes' order, with the number of
  entries its list shows as its count. A node row looks like a system album row (the album icon,
  ``album_type`` ``system``, which the skin greys) and counts in the System heading. ``Edit`` and
  ``Delete`` refuse it as they refuse a system album. OK opens the node's lookup URL
  (``items.node_url``) in Pictures, even with no entries (the empty-album notice speaks of
  pictures). A node leads one level deeper than an album (album folders, years and cities hold
  pictures), so over Pictures it counts as open while Pictures shows any folder below
  ``plugin://script.picturelib/v1/``, not only its URL; an album row keeps its exact rule.
"""

from __future__ import annotations

import collections
import functools
from typing import Callable, Collection, NamedTuple, Sequence, Union

from ..kodi import log, monitor, plugin, session, settings, ui, window
from ..library import album_nodes, albums, sources, writer
from ..lookup import items
from ..storage import db, readmodels
from ..storage.readmodels import AlbumView
from . import common, smart_manager, standard_manager

XML_FILE = "script-picturelib-albums.xml"

# The icon of every album, in the add-on's media folder: white, to show on the dark panels.
_ALBUM_ICON = "album_white.png"
_LOSING_MEMBERS = 30120
_TO_DELETE = 30121
_DELETE = 30208
_TYPE_HEADING = 30210
_STANDARD = 30211
_SMART = 30212
_CANNOT_EDIT = 30214
_CANNOT_DELETE = 30215
_CONFIRM_DELETE = 30216
_DELETE_OTHERS = 30217
_EMPTY = 30218
_SYSTEM_HEADING = 30240
_USER_HEADING = 30241
_HEADING_COUNT = 30245
_LINE_BREAK = "[CR]"
# The groups of the list, in list order, with their headings' names.
_SYSTEM, _USER = "system", "user"
_HEADINGS = {_SYSTEM: _SYSTEM_HEADING, _USER: _USER_HEADING}
# The groups folded as a run starts (user decision 2026-11-21): System; User shows its albums.
_FOLDED_AT_START = frozenset({_SYSTEM})
# The choices of "New", by index.
_NEW_STANDARD, _NEW_SMART = 0, 1
# Kodi windows (by name) in which the user is still looking at an opened album.
_FULL_SCREEN_WINDOWS = ("slideshow", "fullscreenvideo")
_ALBUM_WINDOWS = ("pictures",) + _FULL_SCREEN_WINDOWS
# Seconds between two looks at Kodi's active window, and the longest wait for Pictures to open.
_POLL = 0.25
_OPEN_TIMEOUT = 8.0


class _Node(NamedTuple):
    """An album node's row (PRD §7.6.1).

    Attributes:
        node: The node, such as ``all``.
        entries: How many entries its list shows.
    """

    node: str
    entries: int


# A row's entry: an album or an album node.
_Entry = Union[AlbumView, _Node]


def _is_system(entry: _Entry) -> bool:
    """Tell whether a row is listed, shown and refused as a system album.

    Args:
        entry: The album or node.

    Returns:
        True for a system album or an album node.
    """
    return isinstance(entry, _Node) or entry.type == "system"


def _key(entry: _Entry) -> str:
    """Give the key the selection finds a row by after the list is rebuilt.

    Args:
        entry: The album or node.

    Returns:
        An album's public ID; ``node/<node>`` for a node (no public ID has a ``/``).
    """
    return f"node/{entry.node}" if isinstance(entry, _Node) else entry.public_id


def _item(entry: _Entry) -> window.ListItem:
    """Build the list item of an album or a node.

    Args:
        entry: The album or node.

    Returns:
        The item, with the album icon as its only art; a node's ``album_type`` is ``system``.
    """
    if isinstance(entry, _Node):
        label, count, album_type = album_nodes.name(entry.node), entry.entries, "system"
    else:
        label, count, album_type = albums.display_name(entry), entry.picture_count, entry.type
    return window.list_item(
        label,
        common.count_text(count),
        art={"icon": window.media_path(_ALBUM_ICON)},
        properties={"album_type": album_type},
    )


def _heading(group: str, count: int, folded: bool) -> window.ListItem:
    """Build a heading row: its name with its group's album count, and the ``header`` property.

    Args:
        group: The group.
        count: How many albums the group holds, shown or folded.
        folded: Whether the group is folded.

    Returns:
        The item; ``foldable`` is set if the group has albums, ``collapsed`` too while it is folded.
    """
    properties = {"header": "true"}
    if count:
        properties["foldable"] = "true"
        if folded:
            properties["collapsed"] = "true"
    label = ui.tr(_HEADING_COUNT).format(name=ui.tr(_HEADINGS[group]), count=count)
    return window.list_item(label, properties=properties)


class _Row(NamedTuple):
    """A row of the list.

    Attributes:
        group: The group it is in.
        album: The album or node; ``None`` for the group's heading.
    """

    group: str
    album: _Entry | None


def _group(album: _Entry) -> str:
    """Give the group an album or node is listed in.

    Args:
        album: The album or node.

    Returns:
        :data:`_SYSTEM` for a system album or a node, else :data:`_USER`.
    """
    return _SYSTEM if _is_system(album) else _USER


def _read() -> list[_Entry]:
    """Read every album and the nodes shown: system albums, nodes, then user albums by name.

    The node counts take three queries (``album_nodes.counts``) besides the album list.

    Returns:
        The albums and nodes, in list order.
    """
    roots = {root.identity_root: root.access_root for root in sources.load_sources().roots}
    mode = readmodels.location_mode(settings.location_enabled(), settings.location_geocode())
    conn = db.open_library()
    try:
        listed = albums.album_list(conn, roots)
        counts = album_nodes.counts(conn, roots, mode)
    finally:
        conn.close()
    nodes: list[_Entry] = [_Node(node, counts[node]) for node in album_nodes.shown(mode)]
    system: list[_Entry] = [album for album in listed if album.type == "system"]
    return system + nodes + [album for album in listed if album.type != "system"]


def _rows(listed: Sequence[_Entry], folded: Collection[str]) -> list[_Row]:
    """Lay out the list: each group's heading, then its albums unless the group is folded.

    Args:
        listed: The albums and nodes, in list order.
        folded: The folded groups.

    Returns:
        The rows, in list order.
    """
    rows: list[_Row] = []
    for group in _HEADINGS:
        rows.append(_Row(group, None))
        if group not in folded:
            rows += [_Row(group, album) for album in listed if _group(album) == group]
    return rows


def _names(listed: Collection[str]) -> str:
    """Join album names for a message.

    Args:
        listed: The names.

    Returns:
        The names, separated by ``", "``.
    """
    return ", ".join(listed)


def _delete(job: writer.WriteJob, targets: Sequence[AlbumView], question_id: int) -> int:
    """Confirm and delete user albums, inside the ``album_delete`` job.

    The confirmation names the targets, then the albums the ``delete_empty_albums`` setting
    deletes with them (T189), and on a second line the other albums losing members that stay.

    Args:
        job: The running job.
        targets: The user albums to delete.
        question_id: The confirmation question.

    Returns:
        How many of the targets were deleted; 0 if the user declined. The caller only tells
        whether it is 0 (no message shows the number), so the albums deleted with them are not
        counted.
    """
    public_ids = [album.public_id for album in targets]
    plan = albums.plan_album_deletion(job.conn, public_ids)
    doomed = [str(a.name) for a in targets] + [a.name for a in plan.also_deleted]
    lines = [ui.tr(_TO_DELETE).format(albums=_names(doomed))]
    if plan.shrinking:
        lines.append(ui.tr(_LOSING_MEMBERS).format(albums=_names([a.name for a in plan.shrinking])))
    if not ui.yes_no(question_id, summary=_LINE_BREAK.join(lines)):
        return 0
    albums.delete_albums(job.conn, public_ids)
    return len(public_ids)


class AlbumListWindow(window.Dialog):
    """The album list window.

    Attributes:
        chosen_url: The lookup URL of the album or node the user chose to open; empty if none.
        chosen_node: Whether it is a node's, which leads to deeper folders.
    """

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        *,
        folded: set[str],
    ) -> None:
        """Create the window; the albums are read as it opens.

        Args:
            xmlFilename: The XML file name.
            scriptPath: The addon path.
            defaultSkin: The skin folder.
            defaultRes: The resolution folder.
            folded: The folded groups, changed in place as the user folds and unfolds them, so
                they outlast the window (:func:`run` owns them).
        """
        super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
        self._albums: list[_Entry] = []
        self._folded = folded
        self._rows: list[_Row] = []
        self._selection = common.Selection()
        self.chosen_url = ""
        self.chosen_node = False

    def onInit(self) -> None:
        """Fill the list, the cursor on the first album shown, else on the first heading.

        The list takes the focus if there is any album, shown or folded; else ``New`` does.
        """
        self._fill()
        shown = [position for position, row in enumerate(self._rows) if row.album is not None]
        self._list().selectItem(shown[0] if shown else 0)
        self.setFocusId(common.ALBUMS_LIST if self._albums else common.ALBUMS_NEW)

    def onAction(self, action: window.Action) -> None:
        """Toggle the selection of the cursor album on the list; back closes the window.

        Args:
            action: The action.
        """
        action_id = action.getId()
        on_album = self.getFocusId() == common.ALBUMS_LIST and self._cursor_album() is not None
        if on_album and common.is_toggle(action_id):
            self._selection.toggle(self._list())
        elif on_album and action_id == window.CONTEXT_MENU:
            if common.ask_menu_toggle():
                self._selection.toggle(self._list())
        else:
            super().onAction(action)

    def onClick(self, controlId: int) -> None:
        """Run what the clicked control does.

        Args:
            controlId: The clicked control.
        """
        handlers = {
            common.ALBUMS_LIST: self._activate,
            common.ALBUMS_NEW: self._new,
            common.ALBUMS_EDIT: self._edit,
            common.ALBUMS_DELETE: self._delete,
            common.ALBUMS_CLOSE: self.close,
        }
        handler = handlers.get(controlId)
        if handler is not None:
            handler()

    def _list(self) -> window.ControlList:
        """Give the album list control.

        Returns:
            The list.
        """
        return self.list_control(common.ALBUMS_LIST)

    def _fill(self) -> None:
        """Read the albums into the list, with nothing selected."""
        self._selection.clear(self._list())
        self._albums = _read()
        self._show()

    def _show(self) -> None:
        """Rebuild the list from the albums read; the albums still shown stay selected.

        :class:`~.common.Selection` keeps positions: the selected albums are found again by their
        public ID at their new positions, in the order they were selected. Every new item is built
        before the list is emptied, which then gets them all in one call (T179).
        """
        control = self._list()
        kept = [self._rows[position].album for position in self._selection.positions()]
        selected = [_key(album) for album in kept if album is not None]
        self._selection.clear(control)
        self._rows = _rows(self._albums, self._folded)
        counts = collections.Counter(_group(album) for album in self._albums)
        positions: dict[str, int] = {}
        new_items: list[window.ListItem] = []
        for position, (group, album) in enumerate(self._rows):
            if album is None:
                new_items.append(_heading(group, counts[group], group in self._folded))
            else:
                new_items.append(_item(album))
                positions[_key(album)] = position
        # Back to back, with no GUI-locked call between: Kodi may run a frame at each such call
        # (building an item makes them), and a focused list it finds empty loses the focus for
        # good, so the next key press is only spent focusing it again (T179).
        control.reset()
        control.addItems(new_items)
        self._selection.restore(control, [positions[i] for i in selected if i in positions])

    def _refresh(self) -> None:
        """Read the albums again, keeping the cursor's position (the last row if it is shorter)."""
        position = self._list().getSelectedPosition()
        self._fill()
        # Computed, not read back with getSelectedPosition right after selectItem and addItem.
        self._list().selectItem(min(position, len(self._rows) - 1))

    def _targets(self) -> list[_Entry]:
        """Give the albums and nodes a command acts on.

        Returns:
            The selected albums in selection order, else the cursor album; none on a heading.
        """
        rows = [self._rows[position] for position in self._selection.targets(self._list())]
        return [row.album for row in rows if row.album is not None]

    def _cursor_row(self) -> _Row:
        """Give the row under the list's cursor.

        Returns:
            The row.
        """
        return self._rows[self._list().getSelectedPosition()]

    def _cursor_album(self) -> _Entry | None:
        """Give the album or node under the list's cursor.

        Returns:
            The album or node; ``None`` on a heading.
        """
        return self._cursor_row().album

    def _activate(self) -> None:
        """Run OK on the list: fold or unfold a heading's group, or open an album or a node."""
        group, album = self._cursor_row()
        if album is None:
            self._toggle_group(group)
        elif isinstance(album, _Node):
            self._open_node(album)
        else:
            self._open_album(album)

    def _toggle_group(self, group: str) -> None:
        """Fold or unfold a group that has albums; the cursor stays on its heading.

        Args:
            group: The group.
        """
        if not any(_group(album) == group for album in self._albums):
            return
        self._folded.symmetric_difference_update({group})
        self._show()
        # Computed, not read back with getSelectedPosition right after the rebuild.
        self._list().selectItem(self._rows.index(_Row(group, None)))

    def _open_album(self, album: AlbumView) -> None:
        """Open an album's pictures in the Pictures window, unless it has none.

        Args:
            album: The album.
        """
        if not album.picture_count:
            ui.notify(_EMPTY)
            return
        self.chosen_url = items.lookup_url("albums", id=album.public_id)
        self.close()

    def _open_node(self, node: _Node) -> None:
        """Open a node's list in the Pictures window, even with no entries.

        Args:
            node: The node.
        """
        self.chosen_url = items.node_url(node.node)
        self.chosen_node = True
        self.close()

    def _new(self) -> None:
        """Ask for the album type and open its manager."""
        choice = ui.select(_TYPE_HEADING, [ui.tr(_STANDARD), ui.tr(_SMART)])
        if choice == _NEW_STANDARD:
            self._open_manager(standard_manager.edit_album, None)
        elif choice == _NEW_SMART:
            self._open_manager(smart_manager.edit_album, None)

    def _edit(self) -> None:
        """Open the cursor album in its manager; the selection does not count."""
        album = self._cursor_album()
        if album is None:
            return
        if isinstance(album, _Node) or album.type == "system":
            ui.notify(_CANNOT_EDIT)
        elif album.type == "smart":
            self._open_manager(smart_manager.edit_album, album.public_id)
        else:
            self._open_manager(standard_manager.edit_album, album.public_id)

    def _open_manager(self, edit: Callable[[str | None], bool], public_id: str | None) -> None:
        """Open an album manager; read the list again if it saved.

        Args:
            edit: The manager's ``edit_album``.
            public_id: The album to edit, or ``None`` for a new one.
        """
        if edit(public_id):
            self._refresh()

    def _delete(self) -> None:
        """Delete the targeted user albums after the user confirms."""
        targets = self._targets()
        if not targets:
            return
        user = [a for a in targets if isinstance(a, AlbumView) and a.type != "system"]
        if not user:
            ui.notify(_CANNOT_DELETE)
            return
        question = _DELETE_OTHERS if len(user) < len(targets) else _CONFIRM_DELETE
        job = functools.partial(_delete, targets=user, question_id=question)
        deleted = writer.run_write_job("album_delete", _DELETE, job, bump_version=False)
        if deleted:
            session.bump_library_version()
            self._refresh()


def _shows(url: str, node: bool) -> bool:
    """Tell whether the Pictures window shows an opened album or node.

    Args:
        url: The album's or node's lookup URL.
        node: Whether it is a node's, whose folders lead deeper.

    Returns:
        Whether Pictures is active with ``Container.FolderPath`` at the URL (a trailing ``/``
        aside), or for a node anywhere below ``plugin://script.picturelib/v1/``.
    """
    if not window.is_active("pictures"):
        return False
    if node:
        return window.folder_path().startswith(items.BASE)
    return window.folder_path().rstrip("/") == url.rstrip("/")


def _in_album(url: str, below: int, node: bool) -> bool:
    """Tell whether Kodi shows an opened album: Pictures, or a picture or video full screen.

    Args:
        url: The album's or node's lookup URL.
        below: The window under the list as it opened. If it is Pictures, Kodi loaded the album
            into that window, which then counts only while it shows it (:func:`_shows`).
        node: Whether a node was opened.

    Returns:
        Whether one of :data:`_ALBUM_WINDOWS` is active, Pictures showing it if under the list.
    """
    if below != window.PICTURES:
        return any(window.is_active(name) for name in _ALBUM_WINDOWS)
    return any(window.is_active(name) for name in _FULL_SCREEN_WINDOWS) or _shows(url, node)


def _out_of_album(url: str, below: int, node: bool) -> bool:
    """Tell whether Kodi no longer shows an opened album.

    Args:
        url: The album's or node's lookup URL.
        below: The window under the list as it opened.
        node: Whether a node was opened.

    Returns:
        The opposite of :func:`_in_album`.
    """
    return not _in_album(url, below, node)


def _wait_until(condition: Callable[[], bool], limit: float) -> bool:
    """Wait until a condition holds, looking every :data:`_POLL` seconds.

    Args:
        condition: The condition.
        limit: How many seconds to wait at most.

    Returns:
        Whether it holds; false if the time ran out or Kodi is shutting down.
    """
    waited = 0.0
    while not condition():
        if waited >= limit or monitor.wait(_POLL):
            return False
        waited += _POLL
    return True


def _browse(url: str, node: bool = False) -> bool:
    """Open an album or a node in the Pictures window and wait until the user leaves it.

    Over Pictures, Kodi opens no second Pictures window: the album loads into the one under the
    list, and Back there shows its Sources list (``GUIMediaWindow.cpp`` ``GUI_MSG_WINDOW_INIT``),
    so the album is open while that window shows its URL, a node while it shows a lookup folder
    (:func:`_in_album`).

    Args:
        url: The album's or node's lookup URL.
        node: Whether it is a node's.

    Returns:
        Whether to open the list again: the user came back to the window under the list, or
        the album never opened; false if they went elsewhere or Kodi is shutting down.
    """
    below = window.current_window_id()
    plugin.run_builtin(f"ActivateWindow(Pictures,{url},return)")
    if not _wait_until(functools.partial(_in_album, url, below, node), _OPEN_TIMEOUT):
        if below == window.PICTURES:
            log.debug(f"album list: Pictures did not show {url}, but {window.folder_path()!r}")
        return not monitor.aborted()
    if not _wait_until(functools.partial(_out_of_album, url, below, node), float("inf")):
        return False
    return window.current_window_id() == below


def run() -> None:
    """Open the album list; again after each album or node the user comes back from; then return.

    The folded groups start as :data:`_FOLDED_AT_START` (a copy), are kept across those windows,
    and are forgotten when this returns.
    """
    folded = set(_FOLDED_AT_START)
    while True:
        shown = window.show(AlbumListWindow, XML_FILE, folded=folded)
        if not shown.chosen_url or not _browse(shown.chosen_url, shown.chosen_node):
            return
