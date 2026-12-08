"""The deletion of picture records and its summary, shared by remove, clean and update (tasks T061).

PRD §7.3.2, §7.4.1, §7.4.2, data-model §6.1, research R3 item 6:

- :func:`delete` is the one deletion path: vanished path conditions and bracket cleanup,
  ``storage.pictures.delete_pictures`` (records, their picture members, emptied folder members,
  posters), then every registered post-delete hook when either kind changed, all in the caller's
  transaction.
- :func:`plan_deletion` runs exactly that path in a transaction and rolls it back, so the summary
  the user confirms is what the deletion then does. It runs inside the caller's write job, so no
  other writer can change the library between the summary and the deletion.
- Hooks are registered with :func:`register_post_delete`. "Delete empty albums" is registered by
  ``library.albums`` (tasks T093) when it is imported, as every entry point does.
"""

from __future__ import annotations

from typing import Callable, List, Mapping, NamedTuple, Sequence

from ..kodi import ui
from ..storage import albums, db, pictures, smart

_RECORDS = 30119
_SHRINKING = 30120
_DELETED = 30121
_LINE_BREAK = "[CR]"


class Album(NamedTuple):
    """An album a deletion changes.

    Attributes:
        id: The internal album ID.
        name: The album name.
    """

    id: int
    name: str


class DeletionPlan(NamedTuple):
    """What a deletion does (or did).

    Attributes:
        record_count: The picture records deleted.
        affected_albums: The user albums that lose members (or a condition) and stay, by name:
            over the whole operation, cascade included (an album losing a member album a
            post-delete hook deletes is one).
        albums_to_delete: The user albums the post-delete hooks delete, in hook order.
        path_conditions: Smart-album path conditions removed because their folders vanished.
    """

    record_count: int
    affected_albums: list[Album]
    albums_to_delete: list[Album]
    path_conditions: list[smart.PathCondition] = []


PostDeleteHook = Callable[[db.Connection, Mapping[int, int]], List[Album]]
"""Runs after records or vanished path conditions are deleted, in the same transaction.

It gets the connection and the removed member count by album ID, and returns the albums it
deleted (their names read before deleting them).
"""

_POST_DELETE: list[PostDeleteHook] = []


class _DryRun(Exception):
    """Raised inside the dry run's transaction to roll it back."""


def register_post_delete(hook: PostDeleteHook) -> None:
    """Run a hook after every deletion and dry run, after the hooks registered before it.

    Args:
        hook: The hook.
    """
    _POST_DELETE.append(hook)


def delete(
    conn: db.Connection, picture_ids: Sequence[int], path_values: Sequence[str] = ()
) -> DeletionPlan:
    """Drop vanished path conditions, delete records, then run post-delete hooks.

    Args:
        conn: A library connection, in a transaction.
        picture_ids: The record IDs; unknown IDs are ignored.
        path_values: Folder identity keys whose path conditions must be removed.

    Returns:
        What was deleted.
    """
    before = pictures.count(conn)
    counted = albums.reference_counts(conn)
    dropped = smart.delete_path_conditions(conn, path_values)
    removed = pictures.delete_pictures(conn, picture_ids)
    record_count = before - pictures.count(conn)
    hooks = _POST_DELETE if record_count or dropped else []
    deleted = [album for hook in hooks for album in hook(conn, removed)]
    shrinking = [Album(*album) for album in albums.shrunk_since(conn, counted)]
    return DeletionPlan(record_count, shrinking, deleted, dropped)


def plan_deletion(
    conn: db.Connection, picture_ids: Sequence[int], path_values: Sequence[str] = ()
) -> DeletionPlan:
    """Find what dropping conditions and deleting records does, then roll it back.

    The transaction takes the write lock at its start: :func:`delete` reads before it writes, and
    another interpreter queuing a job in between would make its first write fail (T242).

    Args:
        conn: A library connection, not in a transaction.
        picture_ids: The record IDs.
        path_values: Folder identity keys whose path conditions would be removed.

    Returns:
        What :func:`delete` would do now; the library is unchanged.
    """
    plans: list[DeletionPlan] = []
    try:
        with db.transaction(conn, immediate=True):
            plans.append(delete(conn, picture_ids, path_values))
            raise _DryRun
    except _DryRun:
        pass
    return plans[0]


def format_summary(plan: DeletionPlan) -> str:
    """Write the summary a deletion confirmation shows (PRD §7.4.2).

    Args:
        plan: The plan.

    Returns:
        The record count, then the albums losing members and the albums to be deleted, each on
        its own line and only if there are any.
    """
    lines = [ui.tr(_RECORDS).format(count=f"{plan.record_count:,}")]
    for string_id, listed in (
        (_SHRINKING, plan.affected_albums),
        (_DELETED, plan.albums_to_delete),
    ):
        if listed:
            lines.append(ui.tr(string_id).format(albums=", ".join(a.name for a in listed)))
    return _LINE_BREAK.join(lines)
