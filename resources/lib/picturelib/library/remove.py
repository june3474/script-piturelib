"""Adding one picture and removing pictures or folders (tasks T061, PRD §7.3.2).

- :func:`add_picture` registers one file as an ``add`` write job, with the scan's exclusion rules
  and reading (``scan.scan_file``), and says what happened.
- :func:`remove_paths` is one ``remove`` write job (research R3 item 6): the deletion summary (a
  dry run, ``deletion.plan_deletion``), the confirmation, then the deletion. The confirmation
  never closes by itself; its buttons read [Remove][Remove, never add again][Cancel], Cancel
  focused (T191). "Remove, never add again" adds the removed paths to the exclusion paths in the
  deletion's transaction (PRD §7.3.3).

Only records change; files are never touched (constitution I). ``PictureLib.LibraryVersion``
changes only when records, or what the library knows of the added file's folder (T275), changed.
Names shown are the last segment of identity keys, which have no credentials (constitution III).
"""

from __future__ import annotations

import functools
from typing import NamedTuple, Sequence

from ..domain import paths
from ..kodi import session, ui, vfs
from ..storage import db, pictures
from ..storage import exclusions as exclusion_paths
from . import deletion, scan, writer

_ADD = 30108
_REMOVE = 30109
_ADD_NOTICES = {
    scan.OUTSIDE: 30111,
    scan.ADDED: 30112,
    scan.UPDATED: 30113,
    scan.UNCHANGED: 30114,
    scan.EXCLUDED: 30115,
    scan.FAILED: 30116,
}
_NOTHING_TO_REMOVE = 30117
_CONFIRM = 30118
_REMOVE_BUTTON = 30122
_NEVER_ADD_BUTTON = 30123
_REMOVED = 30124
_CANCEL_BUTTON = 30002
# The confirmation's answers. Estuary's DialogConfirm.xml lays the buttons out left to right as
# yes, no, custom and a script cannot reorder them, so the labels go into the slots that read
# [Remove][Remove, never add again][Cancel] (T191): "no" is "Remove, never add again" and
# "custom" is "Cancel", which is also focused at first, so a stray OK removes nothing.
_ANSWER_REMOVE = ui.YES
_ANSWER_NEVER_ADD = ui.NO
_ANSWER_CANCEL = ui.CUSTOM


class _Target(NamedTuple):
    """One path to remove.

    Attributes:
        key: Its identity key.
        kind: ``file`` for a registered picture, ``folder`` otherwise (its exclusion kind).
        ids: The records it removes.
    """

    key: str
    kind: str
    ids: list[int]


def _name(key: str) -> str:
    """Give the name shown for a path.

    Args:
        key: An identity key.

    Returns:
        Its last segment.
    """
    return key.rsplit("/", 1)[-1]


def add_picture(path: str) -> str | None:
    """Register or update one picture as an ``add`` write job, then say what happened.

    Args:
        path: The file path in any notation Kodi uses, credentials allowed.

    Returns:
        A ``scan`` outcome (``scan.ADDED`` ...), or ``None`` if the job was canceled or failed.
    """
    result = writer.run_write_job(
        "add", _ADD, lambda job: scan.scan_file(job.conn, path), bump_version=False
    )
    if result is None:
        return None
    # Not decided by the outcome: an excluded ``folder.jpg`` changes its folder's art (T275).
    if result.changed:
        session.bump_library_version()
    ui.notify(_ADD_NOTICES[result.outcome], name=_name(paths.identity_key(vfs.translate(path))))
    return result.outcome


def _targets(conn: db.Connection, keys: Sequence[str]) -> list[_Target]:
    """Find the records each path removes.

    Args:
        conn: The job's connection.
        keys: Identity keys of pictures or folders.

    Returns:
        One target per key: a registered picture (its record under every owning Source), or the
        records at any depth below a folder, of every owning Source (research R6).
    """
    targets = []
    for key in keys:
        stored = pictures.get_by_key(conn, key)
        if stored:
            targets.append(_Target(key, "file", [record.id for record in stored]))
        else:
            below = pictures.keys_under(conn, key).values()
            targets.append(_Target(key, "folder", [record.id for record in below]))
    return targets


def _remove(job: writer.WriteJob, keys: Sequence[str]) -> int:
    """Summarize, confirm and delete, inside the ``remove`` job.

    The deletion's transaction takes the write lock at its start: it reads before it writes, and
    another interpreter queuing a job in between would make its first write fail (T242).

    Args:
        job: The running job.
        keys: The identity keys to remove.

    Returns:
        The records deleted; ``0`` if there was nothing to remove or the user chose Cancel or
        Back.
    """
    targets = _targets(job.conn, keys)
    ids = sorted({record_id for target in targets for record_id in target.ids})
    if not ids:
        ui.notify(_NOTHING_TO_REMOVE, name=", ".join(_name(key) for key in keys))
        return 0
    summary = deletion.format_summary(deletion.plan_deletion(job.conn, ids))
    answer = ui.yes_no_custom(
        _CONFIRM,
        _CANCEL_BUTTON,
        no_id=_NEVER_ADD_BUTTON,
        yes_id=_REMOVE_BUTTON,
        focus=_ANSWER_CANCEL,
        summary=summary,
    )
    if answer not in (_ANSWER_REMOVE, _ANSWER_NEVER_ADD):
        return 0
    with db.transaction(job.conn, immediate=True):
        done = deletion.delete(job.conn, ids)
        if answer == _ANSWER_NEVER_ADD:
            for target in targets:
                exclusion_paths.add(job.conn, target.key, target.kind)
    return done.record_count


def remove_paths(keys: Sequence[str]) -> int | None:
    """Remove pictures or folders from the library after the user confirms (PRD §7.3.2).

    Args:
        keys: Identity keys of registered pictures or of folders (records below them go).

    Returns:
        The records deleted, ``0`` if nothing was removed; ``None`` if the job was canceled
        while waiting, or failed (nothing changed then either).
    """
    removed = writer.run_write_job(
        "remove", _REMOVE, functools.partial(_remove, keys=keys), bump_version=False
    )
    if removed:
        session.bump_library_version()
        ui.notify(_REMOVED, count=removed)
    return removed
