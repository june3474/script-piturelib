"""Clean library: delete the records of gone or excluded files and gone Sources (T127, PRD §7.4).

Clean is the settings action ``clean`` and runs as one ``clean`` write job (research R3 item 6),
so no other write changes the library between the check, the summary and the deletion; other
write requests wait in their "Waiting" window the whole time, the confirmation included.

1. **Checking validity** (:func:`plan_clean`, research R15): the folders holding registered
   pictures of the current Sources are listed, each once, with ``Files.GetDirectory``, in a
   modal, cancelable progress dialog counting folders checked of folders to check. Nothing is
   written, so cancel changes nothing. The targets (PRD §7.4.1):

   - *invalid*: a record whose file name, as stored, is not a file of its folder's listing, the
     folder reached through the record's own Source root. This is the final-stage rule of
     ``library.validity`` (PRD §7.9): a folder that cannot be listed while its root can (it was
     deleted) holds no file.
   - *orphaned*: a record whose owning Source (``source_root``) is no longer a Picture Source,
     whatever its file. Only that Source's records: the record of the same file under an outer
     Source stays (nested Sources, research R6).
   - *excluded*: a record of a current Source that matches the exclusion glob patterns set now
     (``library.exclusions``, as the scan matches: below the record's own Source root). The
     automatic update deletes them too, without asking if its confirmation is off (user decision
     2026-12-24). Matching needs no disk, so the exceptions below, which protect records whose
     files cannot be checked, do not apply. Exclusion paths and the video setting make no targets.
     A record that is already a target for another reason is not listed again.
   - A Source whose root cannot be opened (a network Source that is off) is not judged.
   - Records in a folder whose deepest containing Source root is restricted
     (``sources.restricted_roots``: a Source that does not allow sharing, or is locked) are not
     judged, whichever Source owns them: Kodi refuses to list such a folder although its files
     are there (T246). Roots contain the folder with ASCII case ignored, as Kodi matches them,
     and of equally deep ones any restricted one counts (``paths.kodi_refuses``, T250). A folder
     of an open Source nested in a restricted one is listed, as Kodi does
     (``CUtil::GetMatchingSource``), but only for the records of open owners: a restricted root's
     own records are never judged, and its access root is used for nothing but the root listing.
     A restricted root that cannot be listed is still named unreachable.
   - A Source whose root opens but lists nothing (an unmounted drive) is judged as having lost
     every file, but its records (*empty root*) are deleted only through the warning line of the
     summary: accepting the summary is the consent (PRD §7.4.1 "after a warning").

2. **Summary and confirmation**: vanished smart-album path conditions are checked after the
   folder listings, using the same cached Source-root state. The summary is a dry run of the real
   deletion
   (``deletion.plan_deletion``), so it names exactly the records, the standard albums losing
   members and, with "Delete empty albums" on, the albums deleted with them. It counts records
   (FR-019) and adds the orphaned count, the count of records only the patterns delete, the
   empty-root warning and the unreachable Sources. The progress dialog is closed first. The
   yes/no question never closes by itself; "No" or back changes nothing. With nothing to delete
   there is no question, only a notice (after one naming the unreachable Sources, if any).
3. **Deleting** (:func:`apply_clean`): every target in one transaction (``deletion.delete``:
   path conditions and bracket cleanup, records, their album members, emptied folder members,
   posters, the empty-album rule), with the job's ``succeeded`` status in the same transaction
   (research R3). Its progress counts records deleted of targets. The transaction cannot be
   interrupted, and Kodi's Python ``DialogProgress`` cannot hide its cancel button, so this stage
   is shown in a background dialog, which has none (user decision 2026-11-19). A failure rolls
   everything back.

Files are never touched (constitution I). ``PictureLib.LibraryVersion`` changes when records or
path conditions were deleted. Sources are shown by identity key, without credentials
(constitution III).
"""

from __future__ import annotations

from typing import NamedTuple

from ..domain import paths
from ..kodi import jsonrpc, log, session, settings, ui, vfs
from ..storage import db, jobs, pictures, smart
from . import deletion, exclusions, sources, writer

_CLEAN = 30400
_CHECKING = 30401
_DELETING = 30402
_FOLDERS = 30403
_RECORDS = 30404
_CONFIRM = 30405
_ORPHANED = 30406
_EMPTY_ROOTS = 30407
_UNREACHABLE = 30408
_NOTHING = 30409
_CLEANED = 30410
_PATH_CONDITIONS = 30439
_CLEANED_PATHS = 30440
_EXCLUDED = 30441
_LINE_BREAK = "[CR]"
_SOURCE_SEPARATOR = ", "

# What listing a Source root showed.
_LISTED, _EMPTY, _UNOPENED = "listed", "empty", "unopened"


class CleanPlan(NamedTuple):
    """What a clean deletes, and why (PRD §7.4.1).

    Attributes:
        invalid: Records of current, listed Sources whose file is not in its folder.
        orphaned: Records whose owning Source is no longer a Picture Source.
        empty_root: Records of the Sources whose root lists nothing.
        unreachable_sources: Identity keys of the roots that could not be opened, in
            ``sources.xml`` order; the files of their records are not judged.
        empty_root_sources: Identity keys of the roots that list nothing, in ``sources.xml`` order.
        dry_run: What deleting every target does: the record count and the albums it changes.
        vanished_paths: Distinct folder identity keys whose path conditions will be removed.
        excluded: Records of current Sources deleted only because an exclusion pattern matches
            them: none of them is in the other lists.
    """

    invalid: list[int]
    orphaned: list[int]
    empty_root: list[int]
    unreachable_sources: list[str]
    empty_root_sources: list[str]
    dry_run: deletion.DeletionPlan
    vanished_paths: list[str] = []
    excluded: list[int] = []

    def targets(self) -> list[int]:
        """List every record the clean deletes once the user accepts.

        Returns:
            The invalid, orphaned, empty-root and excluded records, in that order.
        """
        return self.invalid + self.orphaned + self.empty_root + self.excluded


class _Folder(NamedTuple):
    """The registered pictures of one folder below one current Source root.

    Attributes:
        root: The owning Source root.
        rel: The folder below the root, ``/``-separated in disk notation; ``""`` for the root.
        records: ``(record ID, file name as stored)`` of its pictures.
    """

    root: sources.SourceRoot
    rel: str
    records: list[tuple[int, str]]

    def access(self) -> str:
        """Build the folder's path for Kodi now, credentials included (never show it).

        Returns:
            The access path, ending with a separator.
        """
        return paths.access_path(self.root.access_root, self.rel + "/" if self.rel else "")

    def key(self) -> str:
        """Give the folder's identity key.

        Returns:
            The key, without credentials.
        """
        return paths.identity_key(f"{self.root.identity_root}/{self.rel}")

    def name(self) -> str:
        """Give the folder name the progress dialog shows.

        Returns:
            The last segment of the folder's identity key (no credentials).
        """
        return self.key().rsplit("/", 1)[-1]


def _folders(conn: db.Connection, roots: list[sources.SourceRoot]) -> list[_Folder]:
    """Group the records of the current Sources by folder.

    Args:
        conn: The job's connection.
        roots: The current Source roots.

    Returns:
        The folders holding records, by root in ``sources.xml`` order, then by first record.
        A folder below nested Sources appears once per owning root.
    """
    folders: list[_Folder] = []
    for root in roots:
        by_rel: dict[str, list[tuple[int, str]]] = {}
        for record in pictures.iter_by_source(conn, root.identity_root):
            rel, _, name = record.rel_path.rpartition("/")
            by_rel.setdefault(rel, []).append((record.id, name))
        folders.extend(_Folder(root, rel, records) for rel, records in by_rel.items())
    return folders


def _matching_patterns(folders: list[_Folder]) -> list[int]:
    """Find the records the exclusion glob patterns match, as a scan would exclude their files.

    Args:
        folders: The folders holding records of the current Sources.

    Returns:
        The record IDs, in folder order. Invalid patterns are ignored, with a log warning.
    """
    case_sensitive = settings.exclude_case_sensitive()
    globs, invalid_file = exclusions.compile_globs(settings.exclude_file_globs(), case_sensitive)
    folder_globs, invalid_path = exclusions.compile_path_globs(
        settings.exclude_path_globs(), case_sensitive
    )
    # Only logged: the scan already shows a notice for the same patterns.
    if invalid_file or invalid_path:
        patterns = " | ".join(invalid_file + invalid_path)
        log.warning(f"clean: invalid exclusion patterns ignored: {patterns}")
    # The folder is relative to the record's own Source root, so with nested Sources only the
    # record of the Source the pattern fits matches. No exclusion path is passed (and so no
    # identity key is needed): only the patterns make targets.
    return [
        record_id
        for folder in folders
        for record_id, name in folder.records
        if exclusions.is_excluded(
            f"{folder.rel}/{name}" if folder.rel else name, name, "", globs, set(), folder_globs
        )
    ]


class _Check:
    """The folder listings and findings of one validity check; each folder is listed once."""

    def __init__(self, restricted: frozenset[str], roots: list[str]) -> None:
        """Start with nothing listed.

        Args:
            restricted: The identity keys of the restricted Source roots (T246).
            roots: The identity keys of every current Source root.
        """
        self._restricted = restricted
        self._roots = roots
        self._entries: dict[str, list[jsonrpc.DirEntry] | None] = {}
        self._states: dict[str, str] = {}
        self.invalid: list[int] = []
        self.empty_root: list[int] = []

    def folder(self, folder: _Folder) -> None:
        """Judge the records of one folder by the state of its root and the folder's listing.

        A folder is not judged when one of its deepest containing roots, ASCII case ignored as
        Kodi matches them, is restricted (``paths.kodi_refuses``, T250): Kodi refuses to list it,
        which says nothing about its files. Nor are the records a restricted root owns. Their
        root is still listed, so that an unreachable root is reported as before (T246).

        Args:
            folder: The folder.
        """
        state = self._root_state(folder.root)
        if folder.root.identity_root in self._restricted:
            return
        if paths.kodi_refuses(self._restricted, self._roots, folder.key()):
            return
        if state == _EMPTY:
            self.empty_root.extend(record_id for record_id, _ in folder.records)
        elif state == _LISTED:
            entries = self._list(folder.access()) or []
            files = {entry.name for entry in entries if not entry.is_dir}
            self.invalid.extend(i for i, name in folder.records if name not in files)

    def roots(self, state: str) -> list[str]:
        """List the roots found in a state.

        Args:
            state: ``_EMPTY`` or ``_UNOPENED``.

        Returns:
            Their identity keys, in the order they were first listed.
        """
        return [root for root, found in self._states.items() if found == state]

    def vanished_path(self, value: str, roots: list[sources.SourceRoot]) -> bool:
        """Tell whether a path condition's folder is known to have vanished.

        Args:
            value: The condition's folder identity key.
            roots: Every current Source root, in ``sources.xml`` order.

        Returns:
            True when outside every Source, or absent below a listed, unrestricted deepest root.
            Unopened, empty, or restricted roots are not judged.
        """
        folded = paths.without_ascii_case(value)
        containing = [
            root
            for root in roots
            if paths.containing_roots([paths.without_ascii_case(root.identity_root)], folded)
        ]
        if not containing:
            return True
        deepest_length = max(len(root.identity_root) for root in containing)
        deepest = [root for root in containing if len(root.identity_root) == deepest_length]
        if paths.kodi_refuses(self._restricted, self._roots, value):
            return False
        if any(self._root_state(root) != _LISTED for root in deepest):
            return False
        root = deepest[0]
        if paths.without_ascii_case(root.identity_root) == folded:
            return False
        relative = value[len(root.identity_root) + 1 :]
        access = paths.access_path(root.access_root, relative + "/")
        return not vfs.exists(access)

    def _root_state(self, root: sources.SourceRoot) -> str:
        """Find whether a Source root opens and lists anything, listing it on first use.

        Args:
            root: The root.

        Returns:
            ``_UNOPENED``, ``_EMPTY`` (no file and no folder) or ``_LISTED``.
        """
        state = self._states.get(root.identity_root)
        if state is None:
            entries = self._list(paths.access_path(root.access_root, ""))
            state = _UNOPENED if entries is None else _LISTED if entries else _EMPTY
            self._states[root.identity_root] = state
        return state

    def _list(self, access: str) -> list[jsonrpc.DirEntry] | None:
        """List a folder once per check.

        Args:
            access: The folder's access path.

        Returns:
            Its entries, or ``None`` if Kodi cannot list it.
        """
        if access not in self._entries:
            try:
                self._entries[access] = jsonrpc.get_directory(access)
            except jsonrpc.DirectoryUnavailable as error:
                log.debug(f"clean: {error}")
                self._entries[access] = None
        return self._entries[access]


def plan_clean(
    conn: db.Connection, progress: ui.Progress, *, delete_empty_roots: bool = True
) -> CleanPlan | None:
    """Check validity and find what a clean deletes; the library is not changed.

    Args:
        conn: The running job's connection, not in a transaction.
        progress: Where to report the folders checked and ask for cancel.
        delete_empty_roots: Whether the records of the Sources whose root lists nothing are
            targets. ``False`` (the automatic update) leaves them out of the plan and its dry run,
            except those an exclusion pattern matches; the Sources are still named in
            ``empty_root_sources``.

    Returns:
        The plan, or ``None`` if the user cancelled or Kodi is shutting down.
    """
    roots = sources.load_sources().roots
    folders = _folders(conn, roots)
    progress.stage(_CHECKING, len(folders), unit_id=_FOLDERS)
    check = _Check(sources.restricted_roots(), [root.identity_root for root in roots])
    for folder in folders:
        if progress.cancelled():
            return None
        check.folder(folder)
        progress.advance(1, folder.name())
    gone = pictures.orphaned(conn, [root.identity_root for root in roots])
    orphaned = [record.id for record in gone]
    empty_root = check.empty_root if delete_empty_roots else []
    # A record already listed for another reason is left out, so that no count includes it twice.
    # Taken after ``empty_root`` is decided: the automatic update's empty-root records are no
    # targets themselves, but those matching a pattern are deleted like any other match.
    listed = set(check.invalid + orphaned + empty_root)
    excluded = [i for i in _matching_patterns(folders) if i not in listed]
    targets = check.invalid + orphaned + empty_root + excluded
    vanished_paths = []
    for value in dict.fromkeys(condition.value for condition in smart.path_conditions(conn)):
        if progress.cancelled():
            return None
        if check.vanished_path(value, roots):
            vanished_paths.append(value)
    return CleanPlan(
        check.invalid,
        orphaned,
        empty_root,
        check.roots(_UNOPENED),
        check.roots(_EMPTY),
        deletion.plan_deletion(conn, targets, vanished_paths),
        vanished_paths,
        excluded,
    )


def _summary(plan: CleanPlan) -> str:
    """Write the confirmation's summary (PRD §7.4.2).

    Args:
        plan: The plan.

    Returns:
        The deletion summary, then the orphaned count, the count only the exclusion patterns
        add, the empty-root warning and the unreachable Sources, each on its own line and only if
        there are any.
    """
    lines = [deletion.format_summary(plan.dry_run)]
    if plan.dry_run.path_conditions:
        names = list(dict.fromkeys(item.album_name for item in plan.dry_run.path_conditions))
        lines.append(ui.tr(_PATH_CONDITIONS).format(albums=", ".join(names)))
    if plan.orphaned:
        lines.append(ui.tr(_ORPHANED).format(count=f"{len(plan.orphaned):,}"))
    # Their files may be there and valid, so the user must see that a pattern is the reason.
    if plan.excluded:
        lines.append(ui.tr(_EXCLUDED).format(count=f"{len(plan.excluded):,}"))
    if plan.empty_root:
        empty = _SOURCE_SEPARATOR.join(plan.empty_root_sources)
        lines.append(ui.tr(_EMPTY_ROOTS).format(count=f"{len(plan.empty_root):,}", sources=empty))
    if plan.unreachable_sources:
        unreachable = _SOURCE_SEPARATOR.join(plan.unreachable_sources)
        lines.append(ui.tr(_UNREACHABLE).format(sources=unreachable))
    return _LINE_BREAK.join(lines)


def confirm(plan: CleanPlan, *, autoclose: int = 0) -> bool:
    """Ask whether to delete what the plan names, with its summary (PRD §7.4.2).

    Args:
        plan: The plan.
        autoclose: Milliseconds after which the question closes itself answering no; ``0``
            (the manual clean) never.

    Returns:
        Whether the user answered yes.
    """
    return ui.yes_no(_CONFIRM, autoclose=autoclose, summary=_summary(plan))


def apply_clean(
    job: writer.WriteJob, plan: CleanPlan, progress: ui.Progress
) -> deletion.DeletionPlan:
    """Delete every target in one transaction that also ends the job ``succeeded``.

    Cancel is not asked: the transaction runs to its end, or fails and rolls back whole. It takes
    the write lock at its start: it reads before it writes, and another interpreter queuing a job
    in between would make its first write fail (T242).

    Args:
        job: The running ``clean`` job.
        plan: The plan the user accepted.
        progress: Where to report the records deleted; a dialog without a cancel button.

    Returns:
        The records and path conditions deleted, and the affected albums.
    """
    targets = plan.targets()
    progress.stage(_DELETING, len(targets), unit_id=_RECORDS)
    with db.transaction(job.conn, immediate=True):
        done = deletion.delete(job.conn, targets, plan.vanished_paths)
        jobs.finish(job.conn, job.id, "succeeded")
    progress.advance(len(targets))
    for condition in done.path_conditions:
        log.info(
            f"clean: removed vanished path condition from {condition.album_name}: {condition.value}"
        )
    return done


def _clean(job: writer.WriteJob) -> deletion.DeletionPlan:
    """Check, summarize, confirm and delete, inside the ``clean`` job.

    Args:
        job: The running job.

    Returns:
        What was deleted; an empty plan if cancelled, declined, or there was nothing to delete.
    """
    with ui.progress() as shown:
        plan = plan_clean(job.conn, shown)
    if plan is None:
        return deletion.DeletionPlan(0, [], [])
    if not plan.targets() and not plan.dry_run.path_conditions:
        if plan.unreachable_sources:
            ui.notify(_UNREACHABLE, sources=_SOURCE_SEPARATOR.join(plan.unreachable_sources))
        ui.notify(_NOTHING)
        return deletion.DeletionPlan(0, [], [])
    if not confirm(plan):
        return deletion.DeletionPlan(0, [], [])
    with ui.background_progress() as shown:
        return apply_clean(job, plan, shown)


def clean_library() -> int | None:
    """Clean the library after the user confirms (PRD §7.4.2), then show the result.

    Returns:
        The records deleted, ``0`` if nothing was deleted; ``None`` if the job was cancelled
        while waiting for another one, or failed (nothing changed then either).
    """
    done = writer.run_write_job("clean", _CLEAN, _clean, bump_version=False)
    if done is None:
        return None
    if done.record_count or done.path_conditions:
        session.bump_library_version()
        if done.record_count:
            ui.notify(_CLEANED, count=done.record_count)
        else:
            ui.notify(_CLEANED_PATHS, count=len(done.path_conditions))
    return done.record_count
