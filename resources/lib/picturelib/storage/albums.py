"""The album repository: the ``album`` and ``album_member`` tables (tasks T092, data-model §3).

PRD §7.5, §7.7, §8, spec FR-021-FR-028, FR-054:

- :func:`create_standard`, :func:`create_smart` and :func:`update_album` write an album row. A
  name that compares equal to another album's (``name_key``: NFC, case-folded) violates the
  unique index; the violation is raised as :class:`DuplicateNameError`. A designated poster
  whose record is gone is stored as ``NULL`` (automatic).
- :func:`replace_members` overwrites a standard album's members with an edited list, stored in
  the edited order. Members already in that order keep their position; the others (new ones, or
  ones removed and added again) get ``max(position) + 1`` in the given order. Positions are never
  renumbered, so gaps are normal. Members pointing at pictures, folders or albums that are gone
  (deleted since the edit began) are left out and counted.
- :func:`dependency_edges` is the album dependency graph: standard album members and smart album
  "album" conditions, the input of ``domain.albums.find_cycle``.
- :func:`expand_standard` lists a standard album's pictures with ``domain.albums.expand``, one
  record per file of the current Sources (PRD §7.2): a picture member counts only if its record
  belongs to a current Source, and is listed by its file's representative record. A smart album
  member has no member rows: it expands to the result the hook registered with
  :func:`register_smart_result` gives (``library.albums`` registers it; this layer does not
  evaluate definitions).
- :func:`delete_albums` deletes albums; the foreign keys delete their members, the members that
  refer to them and the smart conditions on them, and the smart albums that lost a condition
  get their parentheses tidied (data-model §6.3). :func:`shrunk_since` names the albums that
  lost a member or a condition and stay, against :func:`reference_counts` taken before.
- :func:`user_album_names` names the user albums the empty-album cascade judges (T061, T119).

Every function runs in the caller's transaction and binds every value as a parameter.
"""

from __future__ import annotations

import sqlite3
from typing import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    NamedTuple,
    NoReturn,
    Sequence,
)

from ..domain import albums, names, paths, times
from ..domain.albums import Folder, Member, MemberAlbum, Picture
from . import representative, smart

SmartResult = Callable[[sqlite3.Connection, Collection[str], str], Sequence[int]]
"""Gives a smart album's database result: ``(conn, roots, public_id) -> picture IDs``.

The IDs are representative records of the current Sources, in the album's order, cut at its
``limit``; none for a damaged definition or an album reached again in a cycle.
"""

# The most values one statement binds: SQLite before 3.32 allows 999.
_MAX_BOUND = 900
_NAME_KEY_VIOLATION = "album.name_key"
_smart_result: SmartResult | None = None


class DuplicateNameError(Exception):
    """Another album has a name that compares equal (``name_key``, data-model §3)."""


def _raise_duplicate(error: sqlite3.IntegrityError, name: str) -> NoReturn:
    """Turn a ``name_key`` unique violation into :class:`DuplicateNameError`.

    Args:
        error: The violation SQLite raised.
        name: The name being written.

    Raises:
        DuplicateNameError: If the violation is of the ``name_key`` index.
        sqlite3.IntegrityError: Any other violation, unchanged.
    """
    if _NAME_KEY_VIOLATION in str(error):
        raise DuplicateNameError(name) from error
    raise error


def create_standard(
    conn: sqlite3.Connection, public_id: str, name: str, poster_id: int | None
) -> int:
    """Create a standard album without members.

    Args:
        conn: A library connection, in a transaction.
        public_id: Its new public ID, a lower-case UUID.
        name: The normalised name.
        poster_id: The designated poster; a picture that no longer exists is stored as none.

    Returns:
        The album's internal ID.

    Raises:
        DuplicateNameError: If another album's name compares equal.
    """
    return _create(conn, "standard", public_id, name, poster_id)


def create_smart(conn: sqlite3.Connection, public_id: str, name: str, poster_id: int | None) -> int:
    """Create a smart album row without a definition (``storage.smart.save_smart`` writes it).

    Args:
        conn: A library connection, in a transaction.
        public_id: Its new public ID, a lower-case UUID.
        name: The normalised name.
        poster_id: The designated poster; a picture that no longer exists is stored as none.

    Returns:
        The album's internal ID.

    Raises:
        DuplicateNameError: If another album's name compares equal.
    """
    return _create(conn, "smart", public_id, name, poster_id)


def _create(
    conn: sqlite3.Connection, album_type: str, public_id: str, name: str, poster_id: int | None
) -> int:
    """Create a user album row.

    Args:
        conn: A library connection, in a transaction.
        album_type: ``standard`` or ``smart``.
        public_id: Its new public ID, a lower-case UUID.
        name: The normalised name.
        poster_id: The designated poster; a picture that no longer exists is stored as none.

    Returns:
        The album's internal ID.

    Raises:
        DuplicateNameError: If another album's name compares equal.
    """
    now = times.now_local()
    try:
        cursor = conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at,"
            " poster_picture_id) VALUES (?, ?, ?, ?, ?, ?,"
            " (SELECT id FROM picture WHERE id = ?))",
            (public_id, album_type, name, names.cmp_key(name), now, now, poster_id),
        )
    except sqlite3.IntegrityError as error:
        _raise_duplicate(error, name)
    return int(cursor.lastrowid or 0)


def create_imported(
    conn: sqlite3.Connection,
    album_type: str,
    public_id: str,
    name: str,
    created_at: str,
    modified_at: str,
) -> int:
    """Create an imported user album with its own times, without poster or members.

    Args:
        conn: A library connection, in a transaction.
        album_type: ``standard`` or ``smart``.
        public_id: Its public ID, a lower-case UUID that no album has.
        name: The normalised name, which no album's compares equal to.
        created_at: When it was created, as the export file says.
        modified_at: When it was last changed, as the export file says.

    Returns:
        The album's internal ID.
    """
    cursor = conn.execute(
        "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (public_id, album_type, name, names.cmp_key(name), created_at, modified_at),
    )
    return int(cursor.lastrowid or 0)


def set_poster(conn: sqlite3.Connection, album_id: int, poster_id: int) -> None:
    """Set a user album's poster without changing anything else.

    Args:
        conn: A library connection, in a transaction.
        album_id: The album.
        poster_id: The poster's record.
    """
    conn.execute("UPDATE album SET poster_picture_id = ? WHERE id = ?", (poster_id, album_id))


def append_members(conn: sqlite3.Connection, album_id: int, added: Sequence[Member]) -> None:
    """Add members after a standard album's last one, in the given order.

    Args:
        conn: A library connection, in a transaction.
        album_id: The standard album.
        added: Members it does not have yet, each once.
    """
    (last,) = conn.execute(
        "SELECT COALESCE(MAX(position), 0) FROM album_member WHERE album_id = ?", (album_id,)
    ).fetchone()
    for position, member in enumerate(added, start=int(last) + 1):
        column, value = _column(member)
        conn.execute(
            f"INSERT INTO album_member (album_id, position, {column}) VALUES (?, ?, ?)",
            (album_id, position, value),
        )


def update_album(conn: sqlite3.Connection, album_id: int, name: str, poster_id: int | None) -> None:
    """Rename a user album and set its poster; the public ID stays (FR-023).

    Args:
        conn: A library connection, in a transaction.
        album_id: The album.
        name: The normalised name.
        poster_id: The designated poster; a picture that no longer exists is stored as none.

    Raises:
        DuplicateNameError: If another album's name compares equal.
    """
    try:
        conn.execute(
            "UPDATE album SET name = ?, name_key = ?, modified_at = ?,"
            " poster_picture_id = (SELECT id FROM picture WHERE id = ?) WHERE id = ?",
            (name, names.cmp_key(name), times.now_local(), poster_id, album_id),
        )
    except sqlite3.IntegrityError as error:
        _raise_duplicate(error, name)


def album_type(conn: sqlite3.Connection, album_id: int) -> str | None:
    """Give the type of an album.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        ``system``, ``standard`` or ``smart``; ``None`` if there is no such album.
    """
    row = conn.execute("SELECT type FROM album WHERE id = ?", (album_id,)).fetchone()
    return None if row is None else str(row[0])


def _member(
    picture_id: int | None, folder_path: str | None, member_album_id: int | None, key: str | None
) -> Member:
    """Build a member from its stored columns.

    Args:
        picture_id: The picture member's record.
        folder_path: The folder member's identity key.
        member_album_id: The member album.
        key: The picture record's identity key.

    Returns:
        The member of the one column that is set.
    """
    if picture_id is not None:
        return Picture(int(picture_id), str(key))
    if folder_path is not None:
        return Folder(str(folder_path))
    return MemberAlbum(int(member_album_id or 0))


def members(conn: sqlite3.Connection, album_id: int) -> list[Member]:
    """Read a standard album's members in the order added.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        The members; a picture member carries its own record's identity key.
    """
    rows = conn.execute(
        "SELECT m.picture_id, m.folder_path, m.member_album_id, p.identity_key"
        " FROM album_member AS m LEFT JOIN picture AS p ON p.id = m.picture_id"
        " WHERE m.album_id = ? ORDER BY m.position",
        (album_id,),
    )
    return [_member(*row) for row in rows]


def _column(member: Member) -> tuple[str, int | str]:
    """Give the ``album_member`` column a member is stored in, and its value.

    Args:
        member: The member.

    Returns:
        The column name (an identifier, never user input) and the value.
    """
    if isinstance(member, Picture):
        return "picture_id", member.picture_id
    if isinstance(member, Folder):
        return "folder_path", member.path
    return "member_album_id", member.album_id


def _registered(conn: sqlite3.Connection, member: Member) -> bool:
    """Tell whether a member points at something that can be a member (PRD §7.7).

    Args:
        conn: A library connection.
        member: The member.

    Returns:
        A picture record that exists with the member's identity key (record IDs are reused), a
        folder with a record below it, or a user album.
    """
    values: tuple[object, ...]
    if isinstance(member, Picture):
        query = "SELECT 1 FROM picture WHERE id = ? AND identity_key = ?"
        values = (member.picture_id, member.identity_key)
    elif isinstance(member, Folder):
        query = "SELECT 1 FROM picture WHERE identity_key >= ? AND identity_key < ? LIMIT 1"
        values = paths.folder_range(member.path)
    else:
        query, values = "SELECT 1 FROM album WHERE id = ? AND type <> 'system'", (member.album_id,)
    return conn.execute(query, values).fetchone() is not None


def unregistered(conn: sqlite3.Connection, candidates: Iterable[Member]) -> list[Member]:
    """List the members that cannot be members: gone or never registered, or system albums.

    Args:
        conn: A library connection.
        candidates: The members.

    Returns:
        Those not registered, in the given order.
    """
    return [member for member in candidates if not _registered(conn, member)]


def _stored_positions(conn: sqlite3.Connection, album_id: int) -> dict[tuple[str, int | str], int]:
    """Give the position of each stored member of an album.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        By the member's column and value (see :func:`_column`), its position.
    """
    rows = conn.execute(
        "SELECT picture_id, folder_path, member_album_id, position FROM album_member"
        " WHERE album_id = ?",
        (album_id,),
    )
    # The identity key does not decide the column, so none is read.
    return {_column(_member(p, f, a, None)): int(position) for p, f, a, position in rows}


def _place(
    conn: sqlite3.Connection,
    album_id: int,
    kept: Sequence[tuple[str, int | str]],
    stored: dict[tuple[str, int | str], int],
    last: int,
) -> None:
    """Give the kept members positions in their edited order, writing only where needed.

    A stored member placed after the previous one keeps its position; any other member (new,
    or stored before the previous one) is moved or added after the last position.

    Args:
        conn: A library connection, in a transaction, with the left-out members deleted.
        album_id: The standard album.
        kept: The members' columns and values, in the edited order, each once.
        stored: The stored members' positions, from :func:`_stored_positions`.
        last: The highest stored position left, 0 if none.
    """
    previous = 0
    for column, value in kept:
        position = stored.get((column, value))
        if position is not None and position > previous:
            previous = position
            continue
        last += 1
        previous = last
        if position is None:
            conn.execute(
                f"INSERT INTO album_member (album_id, position, {column}) VALUES (?, ?, ?)",
                (album_id, last, value),
            )
        else:
            conn.execute(
                f"UPDATE album_member SET position = ? WHERE album_id = ? AND {column} = ?",
                (last, album_id, value),
            )


def replace_members(conn: sqlite3.Connection, album_id: int, edited: Sequence[Member]) -> int:
    """Overwrite a standard album's members with an edited list (FR-054).

    The stored order is the edited order, so the order the album manager showed (PRD §3.2: it
    has no reordering, but a member removed and added again goes last). A member given twice is
    stored once, at its first place. Positions are never renumbered: members already in order
    keep theirs, the others go after the last one, so gaps are normal.

    Args:
        conn: A library connection, in a transaction.
        album_id: The standard album.
        edited: The members as edited; system albums must already be refused.

    Returns:
        How many distinct members were left out because what they point at is gone.
    """
    wanted = list(dict.fromkeys(_column(member) for member in edited))
    gone = {_column(member) for member in unregistered(conn, edited)}
    kept = [column for column in wanted if column not in gone]
    stored = _stored_positions(conn, album_id)
    for column, value in set(stored).difference(kept):
        conn.execute(
            f"DELETE FROM album_member WHERE album_id = ? AND {column} = ?", (album_id, value)
        )
    (last,) = conn.execute(
        "SELECT COALESCE(MAX(position), 0) FROM album_member WHERE album_id = ?", (album_id,)
    ).fetchone()
    _place(conn, album_id, kept, stored, int(last))
    return len(wanted) - len(kept)


def dependency_edges(conn: sqlite3.Connection) -> dict[int, list[int]]:
    """Read the album dependency graph (data-model §5).

    Args:
        conn: A library connection.

    Returns:
        For each album, the albums it depends on: its member albums by position, then the
        albums its smart "album" conditions refer to.
    """
    edges: dict[int, list[int]] = {}
    for query in (
        "SELECT album_id, member_album_id FROM album_member WHERE member_album_id IS NOT NULL"
        " ORDER BY album_id, position",
        "SELECT album_id, ref_album_id FROM smart_condition WHERE ref_album_id IS NOT NULL"
        " ORDER BY album_id, seq, id",
    ):
        for holder, target in conn.execute(query):
            edges.setdefault(int(holder), []).append(int(target))
    return edges


def _chunks(ids: Sequence[int]) -> Iterator[Sequence[int]]:
    """Split IDs so a statement binds at most :data:`_MAX_BOUND` of them.

    Args:
        ids: The IDs.

    Yields:
        Consecutive slices.
    """
    for start in range(0, len(ids), _MAX_BOUND):
        yield ids[start : start + _MAX_BOUND]


def _representatives(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, Picture]:
    """Find the representative record of the file of each picture record of a current Source.

    Args:
        conn: A library connection with the current Source roots loaded.
        ids: Picture record IDs.

    Returns:
        By record ID, its file's representative record; records of other Sources are absent.
    """
    shown: dict[int, Picture] = {}
    for chunk in _chunks(ids):
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT member.id, picture.id, picture.identity_key FROM picture AS member"
            " JOIN picture ON picture.identity_key = member.identity_key"
            f" AND {representative.visible(conn)}"
            f" WHERE member.id IN ({marks}) AND member.source_root IN temp.current_root",
            chunk,
        )
        shown.update({int(member): Picture(int(i), str(key)) for member, i, key in rows})
    return shown


def _shown(conn: sqlite3.Connection, listed: Sequence[Member]) -> list[Member]:
    """Replace picture members by their representative records, leaving out other Sources'.

    Args:
        conn: A library connection with the current Source roots loaded.
        listed: The members.

    Returns:
        The members as listed.
    """
    shown = _representatives(conn, [m.picture_id for m in listed if isinstance(m, Picture)])
    return [
        shown[m.picture_id] if isinstance(m, Picture) else m
        for m in listed
        if not isinstance(m, Picture) or m.picture_id in shown
    ]


def _folder_pictures(conn: sqlite3.Connection, folder: str) -> list[Picture]:
    """List the representative records below a folder, at any depth.

    Args:
        conn: A library connection with the current Source roots loaded.
        folder: The folder's identity key.

    Returns:
        The pictures, in no particular order; none for a folder that is not there
        (``representative.folder_hidden``).
    """
    if representative.folder_hidden(conn, folder):
        return []
    rows = conn.execute(
        f"SELECT id, identity_key FROM picture WHERE {representative.visible(conn)}"
        " AND identity_key >= ? AND identity_key < ?",
        paths.folder_range(folder),
    )
    return [Picture(int(picture_id), str(key)) for picture_id, key in rows]


def register_smart_result(result: SmartResult) -> None:
    """Register what a smart album member of a standard album expands to.

    Args:
        result: The hook; a later registration replaces an earlier one.
    """
    global _smart_result
    _smart_result = result


def smart_public_id(conn: sqlite3.Connection, album_id: int) -> str | None:
    """Give the public ID of an album if it is a smart album.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        Its public ID; ``None`` for any other album or no album.
    """
    row = conn.execute(
        "SELECT public_id FROM album WHERE id = ? AND type = 'smart'", (album_id,)
    ).fetchone()
    return None if row is None else str(row[0])


def _as_pictures(conn: sqlite3.Connection, ids: Sequence[int]) -> list[Picture]:
    """Give picture records with their identity keys, in the given order.

    Args:
        conn: A library connection.
        ids: Picture record IDs; IDs without a record are left out.

    Returns:
        The pictures.
    """
    keys: dict[int, str] = {}
    for chunk in _chunks(ids):
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(f"SELECT id, identity_key FROM picture WHERE id IN ({marks})", chunk)
        keys.update((int(picture_id), str(key)) for picture_id, key in rows)
    return [Picture(picture_id, keys[picture_id]) for picture_id in ids if picture_id in keys]


def expand_standard(
    conn: sqlite3.Connection,
    roots: Collection[str],
    album_id: int,
    edited: Sequence[Member] | None = None,
    folder_cache: albums.FolderCache | None = None,
) -> list[int]:
    """List a standard album's pictures in album order (FR-026, FR-028, PRD §7.2).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album_id: The album; any unused ID (such as 0) for a new album with ``edited`` members.
        edited: The album's members as edited, instead of the stored ones.
        folder_cache: The caller's cache of folders' pictures for ``domain.albums.expand``,
            shared only by expansions of this ``conn`` and ``roots`` in one request; None reads
            every folder member again.

    Returns:
        The representative record IDs, each file once at its first position.
    """
    representative.use_roots(conn, roots)

    def members_of(target: int) -> Sequence[Member]:
        """Give the members an album lists.

        Args:
            target: The album.

        Returns:
            Its members, picture members by representative record; a smart album's result as
            picture members.
        """
        if target == album_id and edited is not None:
            return _shown(conn, edited)
        smart_id = None if _smart_result is None else smart_public_id(conn, target)
        if _smart_result is not None and smart_id is not None:
            return _as_pictures(conn, _smart_result(conn, roots, smart_id))
        return _shown(conn, members(conn, target))

    return albums.expand(
        album_id, members_of, lambda folder: _folder_pictures(conn, folder), folder_cache
    )


def _use_album_ids(conn: sqlite3.Connection, ids: Iterable[int]) -> None:
    """Put album IDs in the connection's temporary table ``album_ids``.

    Args:
        conn: A library connection.
        ids: The album IDs.
    """
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS album_ids (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM temp.album_ids")
    conn.executemany(
        "INSERT OR IGNORE INTO temp.album_ids (id) VALUES (?)", ((album_id,) for album_id in ids)
    )


def reference_counts(conn: sqlite3.Connection) -> dict[int, int]:
    """Count what each user album holds: its members and its "album" conditions.

    Args:
        conn: A library connection.

    Returns:
        By user album ID, its member rows plus its conditions referring to an album.
    """
    return {album_id: count for album_id, _, count in _references(conn)}


def shrunk_since(conn: sqlite3.Connection, counted: Mapping[int, int]) -> list[tuple[int, str]]:
    """Name the user albums that lost a member or a condition since they were counted (PRD §8).

    Args:
        conn: A library connection.
        counted: What :func:`reference_counts` gave before the change.

    Returns:
        ``(id, name)`` of the user albums that still exist and now hold less than counted,
        ordered by the case-folded name, then by ID.
    """
    return [(i, name) for i, name, count in _references(conn) if count < counted.get(i, 0)]


def _references(conn: sqlite3.Connection) -> list[tuple[int, str, int]]:
    """List the user albums with their member rows plus their conditions referring to an album.

    Args:
        conn: A library connection.

    Returns:
        ``(id, name, count)``, ordered by the case-folded name, then by ID.
    """
    rows = conn.execute(
        "SELECT id, name, (SELECT count(*) FROM album_member WHERE album_id = album.id)"
        " + (SELECT count(*) FROM smart_condition"
        " WHERE album_id = album.id AND ref_album_id IS NOT NULL)"
        " FROM album WHERE type <> 'system' ORDER BY name_key, id"
    ).fetchall()
    return [(int(album_id), str(name), int(count)) for album_id, name, count in rows]


def delete_albums(conn: sqlite3.Connection, ids: Collection[int]) -> None:
    """Delete user albums with their members and every reference to them (PRD §8).

    The smart albums that keep a condition on a deleted album lose it and get their
    parentheses tidied (data-model §6.3). Picture records and files are untouched.

    Args:
        conn: A library connection, in a transaction.
        ids: The user albums.
    """
    referring = smart.referencing_smart_albums(conn, ids)
    _use_album_ids(conn, ids)
    conn.execute("DELETE FROM album WHERE id IN temp.album_ids")
    deleted = set(ids)
    for album_id in referring:
        if album_id not in deleted:
            smart.cleanup_parens(conn, album_id)


class UserAlbum(NamedTuple):
    """A standard or smart album row, its poster by identity key (export-format §2).

    Attributes:
        id: The internal ID.
        public_id: The public ID, as stored (not checked).
        type: ``standard`` or ``smart``.
        name: The name.
        created_at: When it was created, local time.
        modified_at: When it was last changed, local time.
        poster: The identity key of the poster's record, or ``None``.
    """

    id: int
    public_id: str
    type: str
    name: str
    created_at: str
    modified_at: str
    poster: str | None


def user_albums(conn: sqlite3.Connection) -> list[UserAlbum]:
    """List the standard and smart albums; system albums are not included.

    Args:
        conn: A library connection.

    Returns:
        The albums by ``created_at``, then ``public_id``, in code point order.
    """
    rows = conn.execute(
        "SELECT album.id, album.public_id, album.type, album.name, album.created_at,"
        " album.modified_at, picture.identity_key"
        " FROM album LEFT JOIN picture ON picture.id = album.poster_picture_id"
        " WHERE album.type IN ('standard', 'smart') ORDER BY album.created_at, album.public_id"
    )
    return [UserAlbum(*row) for row in rows]


def user_album_names(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    """List the standard and smart albums by name.

    Args:
        conn: A library connection.

    Returns:
        ``(id, name)`` per user album, ordered by the case-folded name, then by ID.
    """
    rows = conn.execute(
        "SELECT id, name FROM album WHERE type IN ('standard', 'smart') ORDER BY name_key, id"
    ).fetchall()
    return [(int(album_id), str(name)) for album_id, name in rows]


def delete_empty_user_albums_cascade(
    conn: sqlite3.Connection, is_empty: Callable[[int], bool]
) -> list[tuple[int, str]]:
    """Delete the empty standard and smart albums, in chains (FR-021, PRD §7.4.1, §7.5).

    Every album is judged before any is deleted. A pass's deletion takes the album members and
    the ``album`` conditions that refer to the deleted albums, so an album that held only those
    is empty now (T258): every album left is judged again, until a pass deletes nothing.

    Args:
        conn: A library connection, in a transaction.
        is_empty: Tells whether an album is empty.

    Returns:
        ``(id, name)`` of the deleted albums, ordered by the case-folded name, then by ID.
    """
    listed = user_album_names(conn)
    deleted: set[int] = set()
    while True:
        empty = [
            album_id for album_id, _ in listed if album_id not in deleted and is_empty(album_id)
        ]
        if not empty:
            break
        delete_albums(conn, empty)
        deleted.update(empty)
    return [(album_id, name) for album_id, name in listed if album_id in deleted]
