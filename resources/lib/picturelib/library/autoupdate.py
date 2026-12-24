"""The library update, automatic at Kodi start or on request (tasks T128, T254, T256, PRD §7.4.3).

The service calls :func:`run` once when it starts. With the setting "Update library on startup"
off (the default) nothing happens: the library is not even opened. With it on, :func:`run` calls
:func:`update`. The script action ``update`` (``RunScript(script.picturelib,action=update)``, for
an external scheduler such as cron through ``kodi-send``) calls :func:`update` whatever the
setting says; its argument ``confirm=true`` or ``confirm=false`` replaces "Confirm before
deleting" for that run (T256; parsed by ``entry``, the setting itself is not changed). Both run
the same update:

1. **1/2 Scan**: every Picture Source root is scanned through its access path, as one ``scan``
   write job (``library.scan``, the exclusion rules applied, no scan notification). With no Source
   this part is skipped. If the scan ends without a result (cancelled while waiting, failed: the
   job runner has told the user) or Kodi is shutting down, the update stops there.
2. **2/2 Clean**: one ``auto_update`` write job plans the clean by PRD §7.4.1
   (``library.clean``), asks the manual clean's question with its summary if "Confirm before
   deleting" (or the action's ``confirm``) says so, and deletes in one transaction (research R3
   item 6). Records matching the exclusion glob patterns are targets as in the manual clean, so
   they are deleted without asking if no question is asked (user decision 2026-12-24). Unlike the
   manual clean, the records of a Source whose root lists nothing (maybe not mounted) are no
   targets unless such a pattern matches them, and the question closes itself after 60 s: nobody
   may be watching.
   "No", the timeout and a failing dialog delete nothing and store nothing, so the next update
   asks again.

Kodi shutting down stops the update at its next safe point (Tier 2, 2026-11-27): the scan
between batches and the validity check between folders, as a cancel would; the clean part neither
asks nor deletes once Kodi is shutting down, and a "yes" Kodi returns as it closes the question is
no answer. The log then says ``auto update: stopped, Kodi is shutting down``; no notification is
shown, since Kodi may no longer serve it. The update first makes sure the interpreter's monitor
exists (``kodi/monitor.py``): the service created it at its start, but a script run has none until
its first check, and Kodi's abort signal reaches only the monitors alive when it is sent.

One background progress dialog (no cancel button) shows both parts, each stage headed
``PictureLib: <part> — <stage>`` (research R15). At the end one notification gives the scan's
counts (files) and the records deleted that are not 0 (shown 8 s), then a notice (shown 15 s)
names the empty-root Sources, at every update until they list again; two localized warning lines
per such Source explain it in the log. The files of unreachable Sources are not judged, and these
Sources get no notice of their own.
The log tells each step's counts; Sources are logged and shown by identity key only
(constitution III).
"""

from __future__ import annotations

import functools
from typing import NamedTuple, Sequence

from ..kodi import log, monitor, session, settings, ui
from . import clean, scan, sources, writer

_AUTOCLOSE_MS = 60000  # research R3 item 6
_SCAN_PART = 30411
_CLEAN_PART = 30412
_AUTO_UPDATE = 30413
_DONE = 30414
_DONE_MS = 8000  # Kodi's default of 5 s was too short (user, 2026-11-28)
_EMPTY_ROOTS = 30415
_EMPTY_ROOTS_MS = 15000  # the notice scrolls on Estuary's one line (user, 2026-11-28)
_EMPTY_ROOT_CAUSE = 30437
_EMPTY_ROOT_ADVICE = 30438
_CLEAN_ACTION = 30611  # the settings button "Clean library"
_SOURCE_SEPARATOR = ", "
_NOTHING_SCANNED = scan.ScanResult(0, 0, 0, 0, [], [], False)
_SHUTTING_DOWN = "auto update: stopped, Kodi is shutting down"


class _Cleaned(NamedTuple):
    """What the clean part did.

    Attributes:
        deleted: The records deleted.
        dropped: The vanished path conditions removed.
        empty_root_sources: Identity keys of the roots that list nothing, whose records stayed
            unless an exclusion pattern matched them.
    """

    deleted: int
    dropped: int
    empty_root_sources: list[str]


def run() -> int | None:
    """Update the library at Kodi start if the setting asks for it (see the module).

    Returns:
        The records deleted; ``None`` if the setting is off or the update stopped before its end.
    """
    if not settings.autoupdate():
        return None
    return update()


def update(confirm: bool | None = None) -> int | None:
    """Update the library now, whatever the setting says: scan, then clean (see the module).

    Args:
        confirm: Whether to ask before deleting, for this run only; ``None`` follows the setting
            "Confirm before deleting".

    Returns:
        The records deleted; ``None`` if the update stopped before its end.
    """
    monitor.ensure()  # so that Kodi's abort reaches a script run from its start (see the module)
    roots = sources.load_sources().roots
    log.info(f"auto update: start, {len(roots)} sources")
    with ui.background_progress() as shown:
        scanned = _scan([root.access_root for root in roots], shown)
        if scanned is None:
            return None
        if monitor.aborted():
            log.info(_SHUTTING_DOWN)
            return None
        shown.part(_CLEAN_PART)
        job = functools.partial(_clean, progress=shown, confirm=confirm)
        cleaned = writer.run_write_job("auto_update", _AUTO_UPDATE, job, bump_version=False)
    if cleaned is None:
        if monitor.aborted():
            log.info(_SHUTTING_DOWN)
        else:
            log.info("auto update: stopped, the clean ended without a result")
        return None
    _report(scanned, cleaned)
    return cleaned.deleted


def _scan(targets: Sequence[str], progress: ui.Progress) -> scan.ScanResult | None:
    """Scan the Source roots as the first part.

    Args:
        targets: The roots' access paths, credentials included (never logged or shown).
        progress: The update's background dialog.

    Returns:
        What the scan did (nothing without a target); ``None`` if it ended without a result.
    """
    if not targets:
        log.info("auto update: no source to scan")
        return _NOTHING_SCANNED
    progress.part(_SCAN_PART)
    result = scan.scan(targets, progress, notify=False)
    if result is None:
        log.info("auto update: stopped, the scan ended without a result")
        return None
    log.info(
        f"auto update: scan added {result.added} files, updated {result.updated} files,"
        f" excluded {result.excluded} files, failed {result.failed} items"
    )
    return result


def _clean(job: writer.WriteJob, progress: ui.Progress, confirm: bool | None) -> _Cleaned | None:
    """Plan, confirm if asked to, and delete, inside the ``auto_update`` job.

    Args:
        job: The running job.
        progress: The update's background dialog.
        confirm: Whether to ask before deleting; ``None`` follows the setting.

    Returns:
        What the clean did; ``None`` if Kodi started shutting down before the deletion.
    """
    plan = clean.plan_clean(job.conn, progress, delete_empty_roots=False)
    if plan is None:  # the background dialog has no cancel button: Kodi is shutting down
        return None
    # The excluded count is logged because these may be deleted without a question naming them.
    log.info(
        f"auto update: clean found {len(plan.invalid)} invalid, {len(plan.orphaned)} orphaned"
        f" and {len(plan.excluded)} excluded records, {len(plan.empty_root_sources)} empty-root and"
        f" {len(plan.unreachable_sources)} unreachable sources"
    )
    if monitor.aborted():  # neither ask nor delete while Kodi shuts down
        return None
    if not plan.targets() and not plan.dry_run.path_conditions:
        log.info("auto update: nothing to delete")
        return _Cleaned(0, 0, plan.empty_root_sources)
    if not _confirmed(plan, confirm):  # a "yes" given while Kodi shuts down comes back as no
        return None if monitor.aborted() else _Cleaned(0, 0, plan.empty_root_sources)
    done = clean.apply_clean(job, plan, progress)
    if done.path_conditions:
        log.info(
            f"auto update: deleted {done.record_count} records and removed"
            f" {len(done.path_conditions)} vanished path conditions"
        )
    else:
        log.info(f"auto update: deleted {done.record_count} records")
    return _Cleaned(done.record_count, len(done.path_conditions), plan.empty_root_sources)


def _confirmed(plan: clean.CleanPlan, confirm: bool | None) -> bool:
    """Ask before deleting if told to, else if the setting says so; the question closes itself.

    Args:
        plan: The plan, something to delete in it.
        confirm: Whether to ask; ``None`` follows the setting.

    Returns:
        Whether to delete: not asking, or the user answered yes in time.
    """
    count = plan.dry_run.record_count
    if confirm is None:
        confirm = settings.autoupdate_confirm_delete()
    if not confirm:
        log.info(f"auto update: deleting {count} records without asking")
        return True
    answer = clean.confirm(plan, autoclose=_AUTOCLOSE_MS)
    answered = "yes" if answer else "no"
    log.info(f"auto update: asked before deleting {count} records, answer {answered}")
    return answer


def _report(scanned: scan.ScanResult, cleaned: _Cleaned) -> None:
    """Signal a library change, show the result, then log and name the empty-root Sources.

    Once Kodi is shutting down nothing is shown, only logged: a dialog Kodi no longer serves
    could hold up its exit.

    Args:
        scanned: What the scan did.
        cleaned: What the clean did.
    """
    if cleaned.deleted or cleaned.dropped:
        session.bump_library_version()
    shown = not monitor.aborted()
    parts = [
        (ui.ADDED_FILES, scanned.added),
        (ui.UPDATED_FILES, scanned.updated),
        (ui.FAILED_ITEMS, scanned.failed),
        (ui.DELETED_RECORDS, cleaned.deleted),
    ]
    if shown:
        if cleaned.dropped and not any(count for _, count in parts):
            ui.notify(30440, time_ms=_DONE_MS, count=cleaned.dropped)
        else:
            ui.notify_counts(parts, prefix_id=_DONE, time_ms=_DONE_MS)
    if cleaned.empty_root_sources:
        for source in cleaned.empty_root_sources:
            log.warning(ui.tr(_EMPTY_ROOT_CAUSE).format(source=source))
            log.warning(ui.tr(_EMPTY_ROOT_ADVICE).format(action=ui.tr(_CLEAN_ACTION)))
        sources = _SOURCE_SEPARATOR.join(cleaned.empty_root_sources)
        if shown:
            ui.notify(_EMPTY_ROOTS, time_ms=_EMPTY_ROOTS_MS, sources=sources)
    log.info("auto update: end")
