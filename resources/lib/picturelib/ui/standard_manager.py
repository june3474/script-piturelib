"""The standard album manager window (tasks T096, album-manager-ui.md §3, PRD §7.11.2, FR-038).

- :func:`edit_album` opens the window on a new album (named ``New Album``, localized) or on a
  stored standard album (its name, designated poster and members). An album that no longer
  exists is reported and not opened.
- The album panel lists the members in the order added; ``Delete``, the keyboard's Delete key
  (with the album panel focused) and the context menu entry "Remove" take out the selected
  members (else the focused one). There is no reordering. A folder or album shows its count with
  the unit, as the source panel does; it is the count when the window opened or the member was
  added, not refreshed. After a removal from the focused album panel it keeps the focus at the
  same position; emptied, it gives the focus to the source panel (T180).
- The source panel has two tabs. ``Folders/Files`` lists the registered items only, as a
  hierarchy from the Source roots (``storage.browse``: a nested Source is a root and a folder of
  its outer Source; folder counts are registered files at any depth, each file once). OK on a
  folder opens it, ``..`` and back go up the way the user came; back at the top level is
  ``Cancel``. ``Albums`` lists the user albums but the one being edited. The path bar shows the
  open folder's path; where there is none, "Picture Sources" (the top level) or "User Albums"
  (``Albums``). The active tab is the window property ``source_tab``, by which the skin sends ←
  and ↑ from the list to that tab (T177). Both panels are rebuilt in one go, so a focused list
  keeps the focus and the next key acts at once (T180).
- ``→`` appends the selected source items (else the focused one) in selection order. Members
  already in the album (a picture compared by its identity key) are skipped and counted; items
  deleted since they were listed are refused (``library.albums.check_members``) and counted.
- OK on the poster opens the poster picker (``poster_picker``) on "Auto (first picture)" and the
  images of the members as edited, expanded, with a preview of the cursor's picture. "Auto (first
  picture)" shows the add-on's ``poster_auto.png``. A removal that leaves the designated poster
  outside them goes back to "Auto (first picture)" at once, as the save would
  (``library.albums.poster_reached``).
- ``Save`` (labelled OK before T225; control ``STANDARD_OK``) checks the name rules that need no
  library, then refuses an album with no members ("The album is empty." in an OK dialog, the edit
  goes on, whatever the setting below; T188), then saves in an ``album_edit`` write job
  (the "Waiting" window shows behind another task): a duplicate name or a dependency cycle is
  reported with the names and nothing is saved; members deleted during the edit are left out and
  counted (FR-054); if that leaves no member, it says "The album is empty." as above, naming the
  members deleted meanwhile (five at most, then "and N more"), saves nothing (T258) and takes
  them out of the album panel (T259). A failed save shows the FR-052 error and the edit goes on.
  A save deletes no album, whatever "Delete empty albums automatically" says (T258).
- ``Cancel`` and back ask "Discard your changes?" only if the name, poster or members differ
  from how the window opened.
- Paths carry no credentials: identity keys have none, shown paths go through ``redact`` and the
  poster path and the poster picker's previews are stripped. Originals are never touched.
"""

from __future__ import annotations

import contextlib
import functools
from typing import Callable, Iterator, Mapping, NamedTuple, Sequence, Tuple, Union, cast

from ..domain import names
from ..domain.albums import Folder, Member, MemberAlbum, Picture
from ..domain.redact import redact
from ..kodi import session, ui, window
from ..library import albums, sources, writer
from ..lookup import items
from ..storage import albums as album_repo
from ..storage import browse, db, readmodels
from ..storage.readmodels import FolderView, PictureRow
from . import common, poster_picker

XML_FILE = "script-picturelib-standard.xml"

_TOGGLE_ENTRY = 30213
_NEW_ALBUM = 30222
_ALBUM_NAME = 30225
_AUTO = 30228
_REMOVE_ENTRY = 30229
_NAME_ERRORS = {names.NAME_EMPTY: 30230, names.NAME_TOO_WIDE: 30232}
_DUPLICATE = 30231
_CYCLE = 30233
_ALREADY = 30234
_NOT_REGISTERED = 30235
_SAVE_JOB = 30236
_GONE = 30237
# What the path bar shows where there is no path: the top level of Folders/Files, the Albums tab.
_PICTURE_SOURCES = 30243
_USER_ALBUMS = 30244
_EMPTY_ALBUM = 30247
_DELETED_MEANWHILE = 30249
_AND_MORE = 30258
# How many names of members deleted meanwhile the empty album dialog lists before "and N more".
_NAMED_AT_MOST = 5
_CYCLE_SEPARATOR = " > "
# The entries of the album panel's context menu, by index.
_MENU_TOGGLE, _MENU_REMOVE = 0, 1

_FOLDER_ICON = "DefaultFolder.png"
_MEDIA_ICONS = {"image": "DefaultPicture.png", "video": "DefaultVideo.png"}
_ALBUM_ICONS = {"standard": "DefaultSets.png", "smart": "DefaultPlaylist.png"}
# What the poster shows for "Auto (first picture)": the add-on's own icon (media folder).
_AUTO_POSTER_ICON = "poster_auto.png"
_BACK = (window.NAV_BACK, window.PREVIOUS_MENU)
_OFF = readmodels.LocationMode.OFF

_MemberKey = Tuple[str, Union[str, int]]


class _Entry(NamedTuple):
    """An item of the album or the source panel.

    Attributes:
        member: What adding it adds; ``None`` for the source panel's ``..``.
        label: The name shown.
        label2: The count shown with its unit (folders and albums); empty for pictures and ``..``.
        icon: The icon.
    """

    member: Member | None
    label: str
    label2: str
    icon: str


_PARENT = _Entry(None, "..", "", "DefaultFolderBack.png")


def _key(member: Member) -> _MemberKey:
    """Give what makes two members the same member.

    Args:
        member: The member.

    Returns:
        A picture's identity key (one file whatever its record), a folder's path, an album's ID.
    """
    if isinstance(member, Picture):
        return "picture", member.identity_key
    if isinstance(member, Folder):
        return "folder", member.path
    return "album", member.album_id


@contextlib.contextmanager
def _library() -> Iterator[db.Connection]:
    """Open a library connection for reading.

    Yields:
        The connection; closed when the block ends.
    """
    conn = db.open_library()
    try:
        yield conn
    finally:
        conn.close()


def _picture_entry(row: PictureRow) -> _Entry:
    """Build the item of a picture.

    Args:
        row: The picture.

    Returns:
        Its file name and media icon.
    """
    return _Entry(
        Picture(row.id, row.identity_key), row.file_name, "", _MEDIA_ICONS[row.media_type]
    )


def _folder_entry(view: FolderView) -> _Entry:
    """Build the source panel item of a folder.

    Args:
        view: The folder.

    Returns:
        Its name and registered file count.
    """
    return _Entry(Folder(view.key), view.name, common.count_text(view.picture_count), _FOLDER_ICON)


def _source_folders(
    conn: db.Connection, roots: Mapping[str, str], folder: str | None
) -> list[_Entry]:
    """List the ``Folders/Files`` tab.

    Args:
        conn: A library connection.
        roots: The access roots of the current Sources by identity key.
        folder: The open folder's identity key; ``None`` for the top level.

    Returns:
        The Source roots with registered files; or ``..``, the subfolders, then the files.
    """
    if folder is None:
        return [_folder_entry(view) for view in browse.source_root_folders(conn, roots)]
    folders = [_folder_entry(view) for view in browse.child_folders(conn, roots, folder)]
    rows = readmodels.picture_rows(conn, browse.pictures_in(conn, roots, folder), _OFF)
    return [_PARENT, *folders, *(_picture_entry(row) for row in rows)]


def _source_albums(
    conn: db.Connection, roots: Mapping[str, str], edited: str | None
) -> list[_Entry]:
    """List the ``Albums`` tab.

    Args:
        conn: A library connection.
        roots: The access roots of the current Sources by identity key.
        edited: The public ID of the album being edited; ``None`` for a new album.

    Returns:
        The user albums but the edited one, by name, with their result counts.
    """
    return [
        _Entry(
            MemberAlbum(a.id), str(a.name), common.count_text(a.picture_count), _ALBUM_ICONS[a.type]
        )
        for a in albums.album_list(conn, roots)
        if a.type != "system" and a.public_id != edited
    ]


def _member_entries(
    conn: db.Connection, roots: Mapping[str, str], members: Sequence[Member]
) -> list[_Entry]:
    """Build the album panel items of stored members.

    Args:
        conn: A library connection.
        roots: The access roots of the current Sources by identity key.
        members: The members, in the order added.

    Returns:
        Their items: file name, folder name or album name, with the matching icon; a folder with
        its registered files at any depth, an album with its result count, as the source panel.
    """
    picture_ids = [member.picture_id for member in members if isinstance(member, Picture)]
    pictures = {row.id: row for row in readmodels.picture_rows(conn, picture_ids, _OFF)}
    folders = [member.path for member in members if isinstance(member, Folder)]
    counts = {
        view.key: view.picture_count for view in readmodels.folder_views(conn, roots, folders)
    }
    by_id = {row.id: row for row in readmodels.album_rows(conn)}
    entries: list[_Entry] = []
    for member in members:
        if isinstance(member, Picture):
            entries.append(_picture_entry(pictures[member.picture_id]))
        elif isinstance(member, Folder):
            count = common.count_text(counts.get(member.path, 0))
            entries.append(_Entry(member, member.path.rsplit("/", 1)[-1], count, _FOLDER_ICON))
        else:
            album = by_id[member.album_id]
            # A user album's count ignores the configured count, which only system albums have.
            count = common.count_text(readmodels.album_view(conn, roots, album, 0).picture_count)
            entries.append(_Entry(member, str(album.name), count, _ALBUM_ICONS[album.type]))
    return entries


def _poster_path(conn: db.Connection, roots: Mapping[str, str], poster_id: int | None) -> str:
    """Give the path the poster control shows.

    Args:
        conn: A library connection.
        roots: The access roots of the current Sources by identity key.
        poster_id: The designated poster, or ``None`` for the first picture.

    Returns:
        The designated picture's path without credentials; empty for none, or if its Source is
        gone (the window then shows the automatic poster's icon).
    """
    if poster_id is None:
        return ""
    rows = readmodels.picture_rows(conn, [poster_id], _OFF)
    if not rows or rows[0].source_root not in roots:
        return ""
    return items.picture_path(rows[0], roots)


class _Edit:
    """The album as edited, and whether it differs from how the window opened.

    Attributes:
        public_id: The album being edited, or ``None`` for a new one.
        name: The name as typed.
        poster_id: The designated poster, or ``None`` for the first picture.
        members: The album panel items, in the order added.
    """

    def __init__(
        self, public_id: str | None, name: str, poster_id: int | None, members: list[_Entry]
    ) -> None:
        """Start the edit.

        Args:
            public_id: The album, or ``None`` for a new one.
            name: Its name.
            poster_id: Its designated poster.
            members: Its member items.
        """
        self.public_id = public_id
        self.name = name
        self.poster_id = poster_id
        self.members = members
        self._initial = self._state()

    def _state(self) -> tuple[str, int | None, list[_MemberKey]]:
        """Capture what a save would write.

        Returns:
            The name, the poster and the member keys in order.
        """
        return self.name, self.poster_id, [_key(member) for member in self.member_list()]

    def changed(self) -> bool:
        """Tell whether anything differs from how the window opened.

        Returns:
            True if the name, the poster or the members differ.
        """
        return self._state() != self._initial

    def member_list(self) -> list[Member]:
        """Give the members.

        Returns:
            The members, in the order added.
        """
        return [entry.member for entry in self.members if entry.member is not None]

    def missing(self, picked: Sequence[_Entry]) -> list[_Entry]:
        """Leave out of source items those already in the album.

        Args:
            picked: Source items that are members, in order.

        Returns:
            The others, in order.
        """
        present = {_key(member) for member in self.member_list()}
        return [e for e in picked if e.member is not None and _key(e.member) not in present]

    def append(self, added: Sequence[_Entry]) -> None:
        """Add source items at the end of the album, with the counts they were listed with.

        Args:
            added: The items, in order.
        """
        self.members += added

    def remove(self, positions: Sequence[int]) -> None:
        """Take members out of the album.

        Args:
            positions: Their positions in the album panel.
        """
        gone = set(positions)
        self.members = [entry for i, entry in enumerate(self.members) if i not in gone]


def _load(conn: db.Connection, roots: Mapping[str, str], public_id: str | None) -> _Edit | None:
    """Read the album to edit.

    The album and its members are read in one transaction, so they are one snapshot: a member
    another interpreter deletes meanwhile is shown as it was, not missing from a later read.

    Args:
        conn: A library connection, not in a transaction.
        roots: The access roots of the current Sources by identity key.
        public_id: The standard album, or ``None`` for a new one.

    Returns:
        The edit; ``None`` if no standard album has this public ID.
    """
    if public_id is None:
        return _Edit(None, ui.tr(_NEW_ALBUM), None, [])
    with db.transaction(conn):
        album = readmodels.album_row(conn, public_id)
        if album is None or album.type != "standard":
            return None
        members = _member_entries(conn, roots, album_repo.members(conn, album.id))
    return _Edit(public_id, str(album.name), album.poster_id, members)


class _SourcePanel:
    """What the source panel lists: the tab, and the way into the folders.

    Attributes:
        albums_tab: Whether the ``Albums`` tab is on.
        entries: The listed items.
    """

    def __init__(self, roots: Mapping[str, str], edited: str | None) -> None:
        """Start on the ``Folders/Files`` tab at the top level, with nothing listed yet.

        Args:
            roots: The access roots of the current Sources by identity key.
            edited: The public ID of the album being edited; ``None`` for a new album.
        """
        self._roots = roots
        self._edited = edited
        self._trail: list[str] = []
        self.albums_tab = False
        self.entries: list[_Entry] = []

    def load(self) -> None:
        """Read the items of the tab, or of the open folder."""
        with _library() as conn:
            if self.albums_tab:
                self.entries = _source_albums(conn, self._roots, self._edited)
            else:
                folder = self._trail[-1] if self._trail else None
                self.entries = _source_folders(conn, self._roots, folder)

    def path(self) -> str:
        """Give the current path to show.

        Returns:
            The open folder's identity key; empty at the top level and on the ``Albums`` tab.
        """
        return self._trail[-1] if self._trail and not self.albums_tab else ""

    def can_go_up(self) -> bool:
        """Tell whether back goes up a folder.

        Returns:
            True on the ``Folders/Files`` tab inside a folder.
        """
        return bool(self._trail) and not self.albums_tab

    def enter(self, folder: str) -> None:
        """Open a folder.

        Args:
            folder: Its identity key.
        """
        self._trail.append(folder)

    def go_up(self) -> None:
        """Go back to where the open folder was opened from."""
        self._trail.pop()

    def path_text(self) -> str:
        """Give what the path bar shows.

        Returns:
            The open folder's path without credentials; where there is no path, the name of what
            is listed: "Picture Sources" at the top level, "User Albums" on the ``Albums`` tab.
        """
        path = self.path()
        if path:
            return redact(path)
        return ui.tr(_USER_ALBUMS if self.albums_tab else _PICTURE_SOURCES)


_SaveOutcome = Union[
    albums.SaveResult,
    albums.DuplicateNameError,
    albums.AlbumCycleError,
    albums.EmptyAlbumError,
    LookupError,
]


def _save_job(job: writer.WriteJob, edit: _Edit) -> _SaveOutcome:
    """Save the edit, inside the ``album_edit`` job.

    Args:
        job: The running job.
        edit: The edit.

    Returns:
        What was saved; or why nothing was: a duplicate name, a cycle, no member left once those
        deleted meanwhile are left out, or the album is gone.
    """
    args = (job.conn, edit.public_id, edit.name, edit.poster_id, edit.member_list())
    try:
        return albums.save_standard(*args)
    except (
        albums.DuplicateNameError,
        albums.AlbumCycleError,
        albums.EmptyAlbumError,
        albums.UnknownAlbumError,
    ) as error:
        return error


def _names(labels: Sequence[str]) -> str:
    """Join names for a dialog: five at most, then "and N more".

    Args:
        labels: The names, in order.

    Returns:
        The first five joined with ", ", followed by "and N more" if there are more.
    """
    shown = ", ".join(labels[:_NAMED_AT_MOST])
    rest = len(labels) - _NAMED_AT_MOST
    return f"{shown} {ui.tr(_AND_MORE).format(count=rest)}" if rest > 0 else shown


class StandardManagerWindow(window.Dialog):
    """The standard album manager window.

    Attributes:
        saved: Whether the album was saved; read after the window closes.
    """

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        *,
        edit: _Edit,
        roots: Mapping[str, str],
    ) -> None:
        """Create the window; it is filled as it opens.

        Args:
            xmlFilename: The XML file name.
            scriptPath: The addon path.
            defaultSkin: The skin folder.
            defaultRes: The resolution folder.
            edit: The album to edit.
            roots: The access roots of the current Sources by identity key.
        """
        super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
        self._edit = edit
        self._roots = roots
        self._source = _SourcePanel(roots, edit.public_id)
        self._source_selection = common.Selection()
        self._member_selection = common.Selection()
        self.saved = False

    # --- Kodi events ---------------------------------------------------------------------------

    def onInit(self) -> None:
        """Fill both panels; focus the source panel, or its first tab if it is empty."""
        self._show_name()
        self._show_poster()
        self._fill_members(0)
        self._fill_source()
        self._focus_source()

    def onAction(self, action: window.Action) -> None:
        """Handle back, the selection toggle keys, the context menu and the Delete key.

        Args:
            action: The action.
        """
        action_id = action.getId()
        if action_id in _BACK:
            self._back()
        elif common.is_toggle(action_id):
            self._toggle()
        elif action_id == window.CONTEXT_MENU:
            self._menu()
        elif action.getButtonCode() == window.DELETE_KEY:
            self._delete_key()
        else:
            super().onAction(action)

    def onClick(self, controlId: int) -> None:
        """Run what the clicked control does.

        Args:
            controlId: The clicked control.
        """
        handlers: dict[int, Callable[[], None]] = {
            common.STANDARD_NAME: self._rename,
            common.STANDARD_POSTER_CHANGE: self._change_poster,
            common.STANDARD_FOLDERS_TAB: functools.partial(self._show_tab, False),
            common.STANDARD_ALBUMS_TAB: functools.partial(self._show_tab, True),
            common.STANDARD_SOURCE: self._open_entry,
            common.STANDARD_ADD: self._add,
            common.STANDARD_REMOVE: self._remove,
            common.STANDARD_OK: self._save,
            common.STANDARD_CANCEL: self._cancel,
        }
        handler = handlers.get(controlId)
        if handler is not None:
            handler()

    # --- showing -------------------------------------------------------------------------------

    def _control(self, control_id: int) -> window.ControlLabel:
        """Give a control that has a label (labels, buttons, radio buttons).

        Args:
            control_id: The control.

        Returns:
            The control.
        """
        return cast(window.ControlLabel, self.getControl(control_id))

    def _show_name(self) -> None:
        """Show the name on the name button."""
        self._control(common.STANDARD_NAME).setLabel(self._edit.name)

    def _show_poster(self) -> None:
        """Show the designated poster; the auto icon for the automatic one or a poster gone."""
        with _library() as conn:
            path = _poster_path(conn, self._roots, self._edit.poster_id)
        image = path or window.media_path(_AUTO_POSTER_ICON)
        cast(window.ControlImage, self.getControl(common.STANDARD_POSTER)).setImage(image)

    def _fill_members(self, position: int) -> None:
        """List the members, with nothing selected.

        Every item is built before the list is emptied, which then gets them all in one call, so
        the list keeps the focus (T180).

        Args:
            position: The position to focus, moved to the last member if the list is shorter.
        """
        control = self.list_control(common.STANDARD_MEMBERS)
        self._member_selection.clear(control)
        new_items = [
            window.list_item(entry.label, entry.label2, art={"icon": entry.icon})
            for entry in self._edit.members
        ]
        # Back to back, with no GUI-locked call between: Kodi may run a frame at each such call
        # (building an item makes them), and a focused list it finds empty loses the focus, to the
        # default control (the source list) or for good (T180).
        control.reset()
        control.addItems(new_items)
        if self._edit.members:
            control.selectItem(min(position, len(self._edit.members) - 1))

    def _fill_source(self) -> None:
        """List the source panel's items, with nothing selected; show the path and the tab.

        The items are read and built before the list is emptied, which then gets them all in one
        call, so the list keeps the focus (T180). The active tab is also published as a window
        property, which the skin reads to send ← and ↑ from the list to that tab: Kodi has no
        infobool for a radio button's state.
        """
        control = self.list_control(common.STANDARD_SOURCE)
        self._source_selection.clear(control)
        self._source.load()
        new_items = [
            window.list_item(entry.label, entry.label2, art={"icon": entry.icon})
            for entry in self._source.entries
        ]
        # Back to back, as in _fill_members: an empty focused list would lose the focus for good,
        # and the next key would only focus it again (T180).
        control.reset()
        control.addItems(new_items)
        path = cast(window.ControlFadeLabel, self.getControl(common.STANDARD_PATH))
        path.reset()
        path.addLabel(self._source.path_text())
        tabs = {common.STANDARD_FOLDERS_TAB: False, common.STANDARD_ALBUMS_TAB: True}
        for tab, albums_tab in tabs.items():
            radio = cast(window.ControlRadioButton, self.getControl(tab))
            radio.setSelected(albums_tab == self._source.albums_tab)
        active = (
            common.STANDARD_TAB_ALBUMS if self._source.albums_tab else common.STANDARD_TAB_FOLDERS
        )
        self.setProperty(common.STANDARD_TAB_PROPERTY, active)

    # --- the source panel ----------------------------------------------------------------------

    def _focus_source(self) -> None:
        """Focus the source panel, or its first tab if it is empty (an empty list takes none)."""
        empty = not self._source.entries
        self.setFocusId(common.STANDARD_FOLDERS_TAB if empty else common.STANDARD_SOURCE)

    def _show_tab(self, albums_tab: bool) -> None:
        """Turn a tab on and list it.

        Args:
            albums_tab: True for ``Albums``, False for ``Folders/Files``.
        """
        self._source.albums_tab = albums_tab
        self._fill_source()

    def _focused_entry(self) -> _Entry | None:
        """Give the focused source panel item.

        Returns:
            The item, or ``None`` if the panel is empty.
        """
        position = self.list_control(common.STANDARD_SOURCE).getSelectedPosition()
        return self._source.entries[position] if position >= 0 else None

    def _open_entry(self) -> None:
        """Open the focused folder, or go up on ``..``; other items do nothing."""
        entry = self._focused_entry()
        if entry is _PARENT:
            self._go_up()
        elif entry is not None and isinstance(entry.member, Folder):
            self._source.enter(entry.member.path)
            self._fill_source()

    def _go_up(self) -> None:
        """List the folder the open one was opened from."""
        self._source.go_up()
        self._fill_source()

    def _toggle_source(self) -> None:
        """Toggle the focused source item; ``..`` is never selected."""
        entry = self._focused_entry()
        if entry is not None and entry.member is not None:
            self._source_selection.toggle(self.list_control(common.STANDARD_SOURCE))

    def _add(self) -> None:
        """Append the targeted source items to the album, telling what was skipped."""
        control = self.list_control(common.STANDARD_SOURCE)
        picked = [self._source.entries[p] for p in self._source_selection.targets(control)]
        new = self._edit.missing(picked)
        skipped = len([entry for entry in picked if entry.member is not None]) - len(new)
        refused = self._refused(new)
        self._edit.append([entry for entry in new if entry.member not in refused])
        self._source_selection.clear(control)
        self._fill_members(self.list_control(common.STANDARD_MEMBERS).getSelectedPosition())
        if skipped:
            ui.notify(_ALREADY, count=skipped)
        if refused:
            ui.notify(_NOT_REGISTERED, count=len(refused))

    def _refused(self, new: Sequence[_Entry]) -> list[Member]:
        """Find the source items that can no longer be added (deleted since listed).

        Args:
            new: The items to add.

        Returns:
            Their members that are not registered.
        """
        members = [entry.member for entry in new if entry.member is not None]
        with _library() as conn:
            try:
                albums.check_members(conn, members)
            except albums.InvalidMemberError as error:
                return error.members
        return []

    # --- the album panel -----------------------------------------------------------------------

    def _remove(self) -> None:
        """Take the targeted members out of the album.

        The album panel, if it had the focus, keeps it at the same position; once it is empty the
        focus goes to the source panel (T180). The ``Delete`` button keeps the focus it has.
        """
        control = self.list_control(common.STANDARD_MEMBERS)
        from_panel = self.getFocusId() == common.STANDARD_MEMBERS
        self._edit.remove(self._member_selection.targets(control))
        self._fill_members(control.getSelectedPosition())
        if from_panel and not self._edit.members:
            self._focus_source()
        if self._edit.poster_id is not None:
            self._drop_unreached_poster(self._edit.poster_id)

    def _drop_unreached_poster(self, poster_id: int) -> None:
        """Go back to the automatic poster if no member reaches the designated one any more.

        Args:
            poster_id: The designated poster.
        """
        members = self._edit.member_list()
        with _library() as conn:
            try:
                reached = albums.poster_reached(
                    conn, self._roots, self._edit.public_id, poster_id, members
                )
            except albums.UnknownAlbumError:
                self._gone()
                return
        if not reached:
            self._edit.poster_id = None
            self._show_poster()

    def _rename(self) -> None:
        """Let the user type the name; cancel keeps it."""
        typed = ui.text_input(_ALBUM_NAME, self._edit.name)
        if typed is not None:
            self._edit.name = typed
            self._show_name()

    def _change_poster(self) -> None:
        """Let the user pick the poster among the members' images, or the automatic one."""
        members = self._edit.member_list()
        with _library() as conn:
            try:
                ids = albums.poster_candidates(conn, self._roots, self._edit.public_id, members)
            except albums.UnknownAlbumError:
                self._gone()
                return
            rows = readmodels.picture_rows(conn, ids, _OFF)
        rows = [row for row in rows if row.media_type == "image"]
        current = next((i for i, row in enumerate(rows, 1) if row.id == self._edit.poster_id), 0)
        # Every candidate is of a current Source (albums.poster_candidates lists only those), so
        # each has a path; the preview shows it without credentials, as the poster control does.
        choices = [
            poster_picker.Choice(ui.tr(_AUTO), window.media_path(_AUTO_POSTER_ICON)),
            *(
                poster_picker.Choice(row.file_name, items.picture_path(row, self._roots))
                for row in rows
            ),
        ]
        choice = poster_picker.pick(choices, current)
        if choice is not None:
            self._edit.poster_id = rows[choice - 1].id if choice else None
            self._show_poster()

    # --- the selection keys --------------------------------------------------------------------

    def _toggle(self) -> None:
        """Toggle the focused item of the focused panel."""
        focus = self.getFocusId()
        if focus == common.STANDARD_SOURCE:
            self._toggle_source()
        elif focus == common.STANDARD_MEMBERS:
            self._member_selection.toggle(self.list_control(common.STANDARD_MEMBERS))

    def _delete_key(self) -> None:
        """Remove the targeted members if the album panel has the focus; elsewhere do nothing."""
        if self.getFocusId() == common.STANDARD_MEMBERS:
            self._remove()

    def _menu(self) -> None:
        """Show the focused panel's context menu."""
        focus = self.getFocusId()
        if focus == common.STANDARD_SOURCE:
            if common.ask_menu_toggle():
                self._toggle_source()
        elif focus == common.STANDARD_MEMBERS:
            choice = ui.context_menu([_TOGGLE_ENTRY, _REMOVE_ENTRY])
            if choice == _MENU_TOGGLE:
                self._member_selection.toggle(self.list_control(common.STANDARD_MEMBERS))
            elif choice == _MENU_REMOVE:
                self._remove()

    # --- leaving -------------------------------------------------------------------------------

    def _back(self) -> None:
        """Go up a folder on the source panel; elsewhere, or at the top level, cancel."""
        if self.getFocusId() == common.STANDARD_SOURCE and self._source.can_go_up():
            self._go_up()
        else:
            self._cancel()

    def _cancel(self) -> None:
        """Close, after the user agrees to discard the changes if there are any."""
        if not self._edit.changed() or common.confirm_discard():
            self.close()

    def _gone(self) -> None:
        """Say the album no longer exists and close."""
        ui.notify(_GONE)
        self.close()

    def _save(self) -> None:
        """Check the name, then the members, then save in a write job; close if it was saved.

        An album with no members is not saved, whatever the ``delete_empty_albums`` setting
        (T188): an OK dialog says it is empty and the edit goes on; so is one whose members were
        all deleted since the edit began (T258), which also names them and takes them out of the
        album panel (T259). Nothing is said when the job was canceled or
        failed (the job runner reported it): the edit goes on.
        """
        reason = names.validate_album_name(self._edit.name)
        if reason is not None:
            ui.notify(_NAME_ERRORS[reason])
            return
        if not self._edit.members:
            ui.ok(_EMPTY_ALBUM)
            return
        job = functools.partial(_save_job, edit=self._edit)
        outcome = writer.run_write_job("album_edit", _SAVE_JOB, job, bump_version=False)
        if isinstance(outcome, albums.SaveResult):
            self._saved(outcome)
        elif isinstance(outcome, albums.UnknownAlbumError):
            self._gone()
        elif isinstance(outcome, albums.EmptyAlbumError):
            self._refused_as_empty(outcome.members)
        elif isinstance(outcome, albums.AlbumCycleError):
            ui.notify(_CYCLE, albums=_CYCLE_SEPARATOR.join(outcome.names))
        elif outcome is not None:
            ui.notify(_DUPLICATE, name=names.normalize_name(self._edit.name))

    def _refused_as_empty(self, deleted: Sequence[Member]) -> None:
        """Take the members deleted meanwhile out of the album panel, then say so, naming them.

        Every member was deleted since the edit began (FR-054), so the album would be empty: "The
        album is empty." with the names the panel showed, up to five, then "and N more" (T259).

        Args:
            deleted: The members the save left out.
        """
        gone = {_key(member) for member in deleted}
        positions = [
            i
            for i, entry in enumerate(self._edit.members)
            if entry.member is not None and _key(entry.member) in gone
        ]
        labels = [self._edit.members[i].label for i in positions]
        self._edit.remove(positions)
        self._fill_members(0)
        ui.ok_lines([ui.tr(_EMPTY_ALBUM), ui.tr(_DELETED_MEANWHILE).format(names=_names(labels))])

    def _saved(self, outcome: albums.SaveResult) -> None:
        """Signal widgets and close as saved, saying so with the members left out (FR-054).

        Args:
            outcome: What the save did.
        """
        session.bump_library_version()
        common.notify_saved(outcome.dropped)
        self.saved = True
        self.close()


def edit_album(public_id: str | None) -> bool:
    """Open the standard album manager on an album, modally.

    Args:
        public_id: The public ID of the standard album to edit, or ``None`` to create one.

    Returns:
        True if the user saved the album; False if nothing was saved.
    """
    roots = {root.identity_root: root.access_root for root in sources.load_sources().roots}
    with _library() as conn:
        edit = _load(conn, roots, public_id)
    if edit is None:
        ui.notify(_GONE)
        return False
    return window.show(StandardManagerWindow, XML_FILE, edit=edit, roots=roots).saved
