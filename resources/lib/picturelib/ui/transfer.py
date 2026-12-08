"""The settings actions Export and Import (tasks T137, PRD §7.13, export-format.md §1, §3, §4).

Export (``action=export``): the user picks a folder in Kodi's folder browser, the library is
written in the modal progress dialog (``transfer.export``), and once that dialog is closed one OK
dialog gives the records and albums written, and the damaged albums left out if any. There is no
notification. Back in the browser or cancel in the progress dialog shows nothing more and leaves
no file. A write error is shown as a failure (FR-052) saying what to check, with its cause only
in the log. The export only reads, so it is not a write job and never waits for one.

Import (``action=import``): the user picks a ``.json`` file in Kodi's file browser and it is
checked in the modal progress dialog (``importer.load_and_validate``, nothing written). A rejected
file gets the approved message of its kind (export-format §3); an error before the job, such as a
broken ``sources.xml``, is a failure (FR-052), logged. Then one ``import`` write job, so no other
write changes the library between the preview and the merge; other writes wait meanwhile:

1. The preview (the merge rolled back) in the modal progress dialog, which closes before the
   yes/no question with its counts (export-format §4 "확인 창"): the heading "Import summary" at
   bullet level 2, the lines that apply at level 3, an empty line, then "Import?". The question
   never closes by itself and "No" is focused.
2. On "Yes", the backup and the merge in the modal progress dialog (``importer.apply_import``).
   A backup that cannot be written ends the job ``failed``, logged, and its approved message is
   shown after the job.

After the job, and only if something was merged, the library version changes once and one OK
dialog gives the result (export-format §4 "결과"): the counts at bullet level 2, then, if any, an
empty line and the items at level 3, the skipped and the new empty albums (the note on those
continuing the latter); a line an item's string breaks continues behind an invisible level-3
bullet. There is no notification. "No" and cancel show nothing more. The engine logs what the
import did.

Every text shown or logged goes through ``redact``: the picked folder may carry credentials.
"""

from __future__ import annotations

import traceback

from ..kodi import log, session, ui
from ..library import writer
from ..storage import backup, jobs
from ..transfer import export, importer
from ..transfer.importer import ImportPlan, ImportReport

_EXPORT = 30612
_TRY_AGAIN = 30008
_EXPORT_FOLDER = 30504
_EXPORTED = 30505
_DAMAGED = 30506
_NOT_WRITTEN = 30522
_CHECK_FOLDER = 30523
_IMPORT = 30613
_IMPORT_FILE = 30507
_JSON = ".json"
# The message of a file rejected before anything starts, by kind (export-format §3).
_REJECTED = {importer.NOT_EXPORT: 30508, importer.NEWER_VERSION: 30509, importer.INVALID: 30510}
_BACKUP_FAILED = 30511
_ADD = 30512
_UPDATE = 30513
_SKIP = 30514
_RENAME = 30515
_REGISTER = 30516
_CONFIRM = 30517
_IMPORTED = 30518
_SKIPPED = 30519
_EMPTY_ALBUMS = 30520
_EMPTY_NOTE = 30521
_PRESENT = 30524
_NO_SOURCE = 30525
_INACCESSIBLE = 30526
_SUMMARY = 30527
# The bullets of the preview and the result (user decision 2026-12-03, AGENTS.md).
_LEVEL_2 = "  \u2713 "  # ✓ CHECK MARK after 2 spaces
_LEVEL_3 = "    \u2022 "  # • BULLET after 4 spaces
# Level 3 with the bullet and its space in a transparent color: put after a break inside a
# level-3 item, the next line starts where the item's text does, which counting spaces cannot do
# in a proportional font.
_LEVEL_3_HIDDEN = "    [COLOR 00FFFFFF]\u2022 [/COLOR]"
_LINE_BREAK = "[CR]"
_SEPARATOR = ", "
_REASONS = ": "


def _report_failure(
    label_id: int, error: Exception, reason_id: int | None = None, action_id: int = _TRY_AGAIN
) -> None:
    """Log a failed action with its traceback and show the FR-052 failure.

    Args:
        label_id: The string ID of the action, as the settings name it.
        error: The exception.
        reason_id: The string ID of the reason shown; ``None`` shows the error's own text.
        action_id: The string ID of what the user can do.
    """
    label = ui.tr(label_id)
    trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    log.error(f"{label!r} failed:\n{trace}")
    reason = (str(error) or type(error).__name__) if reason_id is None else ui.tr(reason_id)
    ui.error_with_action(label, reason, action_id)


def run_export() -> None:
    """Export the library to a folder the user picks, then show what was written."""
    folder = ui.browse_folder(_EXPORT_FOLDER)
    if folder is None:
        return
    try:
        with ui.progress() as shown:
            result = export.export_library(folder, shown)
    except OSError as error:  # the user sees what to check; the cause is in the log
        _report_failure(_EXPORT, error, _NOT_WRITTEN, _CHECK_FOLDER)
        return
    if result is None:
        return
    lines: list[str] = [ui.tr(_EXPORTED).format(records=result.pictures, albums=result.albums)]
    if result.damaged:
        lines.append(ui.tr(_DAMAGED).format(count=result.damaged))
    ui.ok_lines(lines)


def _skip_line(report: ImportReport) -> str:
    """Write the preview's skip line: the counts, then the reasons that apply (user, 2026-12-03).

    Args:
        report: What the import would do.

    Returns:
        The records and albums skipped, both shown even at 0; then ``: `` and each reason whose
        count is above 0 (already present, no picture source, inaccessible), separated by ``, ``.
        With no record skipped the line ends after the counts.
    """
    counts = ui.tr(_SKIP).format(records=report.records_skipped, albums=report.albums_skipped)
    reasons = [
        ui.tr(reason_id).format(count=count)
        for reason_id, count in (
            (_PRESENT, report.records_unchanged),
            (_NO_SOURCE, report.records_no_source),
            (_INACCESSIBLE, report.records_inaccessible),
        )
        if count
    ]
    return counts + _REASONS + _SEPARATOR.join(reasons) if reasons else counts


def _preview_text(report: ImportReport) -> str:
    """Write the preview above the question (export-format §4 "확인 창", user layout 2026-12-03).

    Args:
        report: What the import would do.

    Returns:
        The heading at bullet level 2, then at level 3 the new records and albums and each other
        line only if one of its numbers is above 0 (updated, skipped, renamed or losing,
        unregistered Sources), ``[CR]`` between them. The empty line and the question are in
        its string.
    """
    lines = [ui.tr(_ADD).format(records=report.records_added, albums=report.albums_added)]
    if report.records_filled or report.albums_changed:
        filled, changed = report.records_filled, report.albums_changed
        lines.append(ui.tr(_UPDATE).format(records=filled, albums=changed))
    if report.records_skipped or report.albums_skipped:
        lines.append(_skip_line(report))
    if report.renamed or report.albums_with_left_out:
        renamed, losing = len(report.renamed), report.albums_with_left_out
        lines.append(ui.tr(_RENAME).format(renamed=renamed, albums=losing))
    if report.missing_roots:
        lines.append(ui.tr(_REGISTER).format(sources=_SEPARATOR.join(report.missing_roots)))
    heading = _LEVEL_2 + ui.tr(_SUMMARY)
    return _LINE_BREAK.join([heading, *(_LEVEL_3 + line for line in lines)])


def _result_lines(report: ImportReport) -> list[str]:
    """Write the lines of the result dialog (export-format §4 "결과", user layout 2026-12-03).

    Args:
        report: What the import did.

    Returns:
        N and M at bullet level 2. Then, only if any item follows, an empty line and the items
        at level 3: K and L if either is above 0; the new empty albums if there are any,
        continued by the note on deleting them. Where a string breaks its line, the next line
        starts behind an invisible level-3 bullet, lined up with the item's text.
    """
    records, albums = report.records_imported, report.albums_imported
    items: list[str] = []
    if report.records_skipped or report.albums_skipped:
        skipped = ui.tr(_SKIPPED)
        items.append(skipped.format(records=report.records_skipped, albums=report.albums_skipped))
    if report.empty_albums:
        empty = _SEPARATOR.join(report.empty_albums)
        count = len(report.empty_albums)
        created = ui.tr(_EMPTY_ALBUMS).format(count=count, albums=empty)
        items.append(_LINE_BREAK.join([created, ui.tr(_EMPTY_NOTE)]))
    first = _LEVEL_2 + ui.tr(_IMPORTED).format(records=records, albums=albums)
    if not items:
        return [first]
    continued = _LINE_BREAK + _LEVEL_3_HIDDEN
    return [first, "", *(_LEVEL_3 + item.replace(_LINE_BREAK, continued) for item in items)]


def _import(job: writer.WriteJob, plan: ImportPlan) -> ImportReport | backup.BackupError | None:
    """Preview, ask, and merge, inside the ``import`` job.

    Args:
        job: The running job.
        plan: The checked file.

    Returns:
        What the import did; the backup's error if it could not be written (the job has ended
        ``failed``, nothing merged); ``None`` if the user cancelled or answered no.
    """
    with ui.progress() as shown:
        report = importer.preview(job.conn, plan, shown)
    if report is None or not ui.yes_no(_CONFIRM, summary=_preview_text(report)):
        return None
    try:
        with ui.progress() as shown:
            return importer.apply_import(job, plan, shown)
    except backup.BackupError as error:
        log.error(f"import: nothing imported: {error}")
        jobs.finish(job.conn, job.id, "failed", str(error))
        return error


def _load(path: str) -> ImportPlan | None:
    """Read and check a file in the modal progress dialog, showing why if it cannot be imported.

    Args:
        path: The file; it may carry credentials.

    Returns:
        The plan; ``None`` if the user cancelled, the file was rejected, or the check failed.
    """
    try:
        with ui.progress() as shown:
            return importer.load_and_validate(path, shown)
    except importer.ImportRejected as rejection:
        ui.ok(_REJECTED[rejection.kind])
    except Exception as error:  # such as a broken sources.xml: a failure, not a traceback
        _report_failure(_IMPORT, error)
    return None


def run_import() -> None:
    """Import a file the user picks, after showing what it would do; then show what it did."""
    path = ui.browse_file(_IMPORT_FILE, _JSON)
    if path is None:
        return
    plan = _load(path)
    if plan is None:
        return
    done = writer.run_write_job(
        "import", _IMPORT, lambda job: _import(job, plan), bump_version=False
    )
    if isinstance(done, backup.BackupError):
        ui.ok(_BACKUP_FAILED)
    elif done is not None:
        # N and M count every write of the merge: records added or filled in, albums added
        # (empty ones too) or changed by members or a poster.
        if done.records_imported or done.albums_imported:
            session.bump_library_version()
        ui.ok_lines(_result_lines(done))
