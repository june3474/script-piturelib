"""The library scan: register the pictures below Source folders (tasks T060, PRD §7.3).

A scan is one ``scan`` write job (research R3) in two stages (research R15):

1. **Checking folders**: every folder below the targets is listed once with ``Files.GetDirectory``
   (research R5). Names are joined to the Source root again, since the listed paths lose their
   SMB credentials. A listed folder with the device and inode numbers of one of its ancestors
   from the Source root down (a link or junction leading back up, which Kodi lists as a folder) is
   a cycle: its entries are skipped with a warning, not counted as failed (T268). The exclusion
   rules apply here (PRD §7.3.3). The result is the in-memory list of pictures to process;
   nothing is written, so cancel changes nothing. The bar is hidden and the text counts the
   pictures found.
2. **Processing**: the list is processed in order, in batches of :data:`BATCH_SIZE`, each batch one
   transaction. Only a new file, a file whose listed ``lastmodified`` text changed, or a record
   whose ``location_state`` differs from the location settings is read (data-model §6.1); a
   record whose stored disk notation (``rel_path``) changed only gets the new path, unread, and a
   record processed with coordinates only gets the country and city of its stored coordinates,
   unread, once the conversion is on (PRD §7.14). Every write stores the listed size
   (``file_size``, T252): a record otherwise current whose stored size differs from the listed
   one (also an empty one, after the migration to schema version 3) gets the size alone, unread,
   counted as updated; a negative listed size is stored as unknown. Cancel
   keeps the committed batches; the current batch is dropped before it is written. The bar
   reaches 100 only after the last batch is committed.

``lastmodified`` is compared and stored as UTC text, converted from Kodi's local time when the
folder is listed, so a change of Kodi's time zone reads no file again and recomputes no video
capture time (spec FR-055, task T194). A library written before that holds Kodi's local text, so
the first scan after the update reads every file once.

Nested Sources (research R6): whichever folder is scanned, a found file gets a record under every
current Source containing it, its owning Sources, and the exclusion rules are decided for each of
them (glob patterns against the path below that root). A folder is listed once, through the
outermost Source containing the target, and the listing serves every owning Source. Records are
looked up by owning Source and file and never move to another Source. The summary counts files:
a file counts once, by the first of added, updated, failed, unchanged and excluded that happened
to one of its records.

A file that cannot be read counts as failed and is not recorded, so the next scan tries it again;
damaged EXIF is not a failure. A folder that cannot be listed counts as one failure; records are
never changed or deleted because their folder could not be read (constitution VI). Files are
only read, never written (constitution I). Paths in the log and on screen are identity keys, which
have no credentials (constitution III).

A scan that was not cancelled also records, for every folder it listed, the name of its
``folder.jpg`` and a fingerprint of its image files (:func:`_folder_art`, T275), after the last
batch: excluded files and folders count too, since ``/v2/`` shows a folder's own picture whatever
the patterns say (external-lookup §8.2). A folder that could not be listed, or a cycle, keeps its
row. :meth:`_Scan.add_file` records the file's folder. When the fingerprint of a known folder
changed, Kodi's cached picture of the folder is removed (T277).

``PictureLib.LibraryVersion`` changes when a batch was committed, also if the user then cancelled,
or a folder's row changed, and stays when the scan changed nothing.

When a target is listed through a network Source (a URL-shaped root such as ``smb://``, spec
FR-057), the first line of the scan's progress dialog says that it can take long, on every update
of that dialog, once per Kodi session. A scan whose targets are all local, or resolve to no Source,
neither shows nor uses up the notice.
"""

from __future__ import annotations

import collections
import contextlib
import functools
import hashlib
import posixpath
import time
from typing import Callable, ContextManager, Iterable, NamedTuple, Sequence

from ..domain import paths, times
from ..kodi import jsonrpc, log, perf, session, settings, ui, vfs
from ..media import exif, geocode, mp4
from ..storage import db, folder_art, pictures
from ..storage import exclusions as exclusion_paths
from . import exclusions, sources, writer

BATCH_SIZE = 200
IMAGE_EXTENSIONS = frozenset((".jpg", ".jpeg", ".png", ".gif", ".bmp"))
VIDEO_EXTENSIONS = frozenset((".mov", ".mp4", ".mkv"))
FOLDER_JPG = "folder.jpg"
GEONAMES = ("data", "geonames-cities15000.tsv.gz")

# What scan_file did with its file.
ADDED, UPDATED, UNCHANGED = "added", "updated", "unchanged"
EXCLUDED, OUTSIDE, FAILED = "excluded", "outside", "failed"
# A file's outcome when its records under several owning Sources had different ones: the first.
_PRIORITY = (ADDED, UPDATED, FAILED, UNCHANGED, EXCLUDED)

_MP4_EXTENSIONS = frozenset((".mov", ".mp4"))
_LOCATION_OFF, _COORDINATES, _COORDINATES_AND_PLACE = 0, 1, 2

_SCAN = 30100
_CHECKING_FOLDERS = 30101
_PROCESSING = 30102
_CANCELLED = 30436
_INVALID_GLOBS = 30105
_SKIPPED_SOURCES = 30106
_NETWORK_SCAN = 30134
_FILES = 30136
_NETWORK_NOTICE = "scan"


class ScanResult(NamedTuple):
    """What a scan did, in files: a file below several Sources counts once (see the module).

    After a cancel, ``added`` and ``updated`` count only records of the committed batches.

    Attributes:
        added: Files that got a new record.
        updated: Files whose record was read again, or got a new path, place or size unread.
        excluded: Pictures left out by a glob pattern, an exclusion path or the video setting.
        failed: Files that could not be read, folders that could not be listed, and targets
            outside every Picture Source.
        invalid_globs: The glob patterns ignored as invalid, as the user wrote them.
        skipped_sources: The virtual-path targets that were not scanned, without credentials.
        cancelled: Whether the user cancelled.
    """

    added: int
    updated: int
    excluded: int
    failed: int
    invalid_globs: list[str]
    skipped_sources: list[str]
    cancelled: bool


class AddResult(NamedTuple):
    """What adding one file did.

    Attributes:
        outcome: What happened to the file: :data:`ADDED` and the others.
        changed: Whether the library changed. An excluded ``folder.jpg`` gets no record, but the
            row of its folder changes, and skins must then reload.
    """

    outcome: str
    changed: bool


class _Folder(NamedTuple):
    """A folder to list.

    Attributes:
        walk_root: The Source root it is listed through: the outermost one containing the target,
            so every owning Source of the folder's files is this root or below it.
        key: Its identity key.
        walk_rel: Its path below ``walk_root`` in disk notation; empty for the root itself.
        ancestors: The identities (:func:`vfs.folder_identity`) of the folders from
            ``walk_root`` down to its parent, those that have one; ``None`` for a target, whose
            ancestors are read once it was listed.
    """

    walk_root: sources.SourceRoot
    key: str
    walk_rel: str
    ancestors: frozenset[tuple[int, int]] | None = None


class _Found(NamedTuple):
    """A picture the folder check found and did not exclude, under one of its owning Sources.

    Attributes:
        identity_key: Its identity key.
        root: The owning Source root of this record.
        rel_path: Its path below ``root`` in disk notation.
        extension: Its extension, lower-case with the dot.
        lastmodified: The listed modification time as UTC text, compared as text.
        size: The listed size in bytes, as Kodi gave it (see :func:`_stored_size`).
        folder_name: The name of the folder holding it, for the progress text.
    """

    identity_key: str
    root: sources.SourceRoot
    rel_path: str
    extension: str
    lastmodified: str
    size: int
    folder_name: str


class _Write(NamedTuple):
    """One record change of a batch, applied when the batch is committed.

    Attributes:
        identity_key: The file's identity key.
        outcome: :data:`ADDED` or :data:`UPDATED`.
        apply: Writes the change through the connection it is given.
    """

    identity_key: str
    outcome: str
    apply: Callable[[db.Connection], None]


class _Unreadable(Exception):
    """A listed file could be opened but gave no bytes."""


class _NoProgress(ui.Progress):
    """The progress of a one-file add, which has nothing to show."""

    def _show(self, percent: int, detail: str | None) -> None:
        """Show nothing.

        Args:
            percent: Ignored.
            detail: Ignored.
        """


def _location_state() -> int:
    """Give the ``location_state`` the current settings ask for (PRD §7.14).

    Returns:
        0 when locations are off, 1 for coordinates only, 2 for coordinates and country/city.
    """
    if not settings.location_enabled():
        return _LOCATION_OFF
    return _COORDINATES_AND_PLACE if settings.location_geocode() else _COORDINATES


def _media_type(extension: str) -> str | None:
    """Tell the media type of an extension (PRD §4.2).

    Args:
        extension: Lower-case, with the dot.

    Returns:
        ``image``, ``video``, or ``None`` if it is not a picture.
    """
    if extension in IMAGE_EXTENSIONS:
        return "image"
    return "video" if extension in VIDEO_EXTENSIONS else None


def _stored_size(size: int) -> int | None:
    """Give the ``file_size`` to store for a listed size.

    Args:
        size: The size Kodi listed, in bytes.

    Returns:
        The size; ``None`` (unknown) for a negative one, which the column refuses.
    """
    return size if size >= 0 else None


def _folder_art(entries: Iterable[jsonrpc.DirEntry]) -> folder_art.FolderArt:
    """Sum up the picture files directly in a listed folder (T275, data-model §3).

    The exclusion rules do not apply: Kodi uses a folder's ``folder.jpg`` and builds its picture of
    the folder from every image file, whatever the library leaves out.

    Args:
        entries: The folder's listing.

    Returns:
        The name of its ``folder.jpg``, in any case as an SMB server finds it (that very name
        first), and the SHA-1 of its image files' names, times and sizes in name order, which
        changes with any change of the listing. The listed names are used as they are: they may
        hold bytes that are no UTF-8, hence ``surrogatepass``.
    """
    files = [entry for entry in entries if not entry.is_dir]
    # The exact name sorts last: capitals come before small letters.
    jpgs = sorted(entry.name for entry in files if entry.name.lower() == FOLDER_JPG)
    images = sorted(
        f"{entry.name}\0{entry.lastmodified}\0{entry.size}\n"
        for entry in files
        if posixpath.splitext(entry.name)[1].lower() in IMAGE_EXTENSIONS
    )
    digest = hashlib.sha1("".join(images).encode("utf-8", "surrogatepass")).hexdigest()
    return folder_art.FolderArt(jpgs[-1] if jpgs else None, digest)


def _depth(root: str, key: str) -> int:
    """Count the segments of a path below a root.

    Args:
        root: The root's identity key.
        key: An identity key at or below it.

    Returns:
        ``0`` for the root itself.
    """
    return 0 if key == root else len(paths.relative_path(root, key).split("/"))


def _last_segment(key: str) -> str:
    """Give the name of the last segment of an identity key.

    Args:
        key: The identity key.

    Returns:
        The text after the last ``/``.
    """
    return key.rsplit("/", 1)[-1]


def _found(
    folder: _Folder, owner: tuple[sources.SourceRoot, str], entry: jsonrpc.DirEntry
) -> _Found:
    """Describe a listed file of a folder under one of its owning Sources.

    Args:
        folder: The listed folder.
        owner: An owning Source of the folder's files and the folder's path below its root.
        entry: The file's listing entry.

    Returns:
        The file, its paths in disk notation.
    """
    root, owner_rel = owner
    rel_path = f"{owner_rel}/{entry.name}" if owner_rel else entry.name
    return _Found(
        paths.identity_key(f"{folder.key}/{entry.name}"), root, rel_path,
        posixpath.splitext(entry.name)[1].lower(), entry.lastmodified, entry.size,
        _last_segment(folder.key),
    )  # fmt: skip


def _folder_access(walk_root: sources.SourceRoot, walk_rel: str) -> str:
    """Give the path to open a folder below a Source root, credentials included.

    Args:
        walk_root: The Source root.
        walk_rel: The folder's path below it in disk notation; empty for the root.

    Returns:
        The access path, ending with ``/``.
    """
    return paths.access_path(walk_root.access_root, walk_rel + "/" if walk_rel else "")


def _walk_root(roots: Iterable[str], key: str) -> str | None:
    """Pick the Source root a folder is listed through: the outermost one containing it.

    Every other root containing the folder, or a folder below it, lies below this one, so one
    listing gives the path below each of them (research R6).

    Args:
        roots: Identity keys of the Source roots.
        key: Identity key of the folder; a root contains itself.

    Returns:
        The shortest containing root, or ``None`` when no root contains the folder.
    """
    containing = paths.containing_roots(roots, key)
    return min(containing, key=len) if containing else None


def _without_nested_targets(folders: list[_Folder]) -> list[_Folder]:
    """Drop the targets that another target already contains, so no folder is listed twice.

    Args:
        folders: The resolved targets.

    Returns:
        The outermost targets, shortest first.
    """
    kept: list[_Folder] = []
    for folder in sorted(folders, key=lambda folder: len(folder.key)):
        if not any(k.key == folder.key or paths.is_under(k.key, folder.key) for k in kept):
            kept.append(folder)
    return kept


class _Scan:
    """One run of the scan inside its write job.

    Attributes:
        changed: Whether a batch with record changes, or a folder's changed row, was committed.
    """

    def __init__(self, conn: db.Connection, progress: ui.Progress) -> None:
        """Read the Sources and the exclusion rules once for the whole scan.

        Args:
            conn: The write job's connection.
            progress: Where to report progress and ask for cancel.
        """
        self._conn = conn
        self._progress = progress
        loaded = sources.load_sources()
        self._roots = {root.identity_root: root for root in loaded.roots}
        self._virtual = loaded.skipped
        case_sensitive = settings.exclude_case_sensitive()
        self._globs, invalid_file = exclusions.compile_globs(
            settings.exclude_file_globs(), case_sensitive
        )
        self._folder_globs, invalid_path = exclusions.compile_path_globs(
            settings.exclude_path_globs(), case_sensitive
        )
        self._invalid_globs = invalid_file + invalid_path
        self._exclusion_keys = exclusion_paths.all_keys(conn)
        self._exclude_videos = settings.scan_exclude_videos()
        self._location_state = _location_state()
        self._geocoder: geocode.Geocoder | None = None
        self._existing: dict[tuple[str, str], pictures.StoredPicture] = {}
        self._registered: set[str] = set()
        self._skipped: list[str] = []
        self._outcomes: collections.defaultdict[str, set[str]] = collections.defaultdict(set)
        self._failed_paths = 0
        self._listed = 0
        self._folder_art: dict[str, folder_art.FolderArt] = {}
        self.changed = False

    def run(self, targets: Sequence[str]) -> ScanResult:
        """Scan the targets: check the folders, then process what was found.

        Args:
            targets: Folder paths in any notation Kodi uses (credentials, case of the scheme,
                NFD, trailing ``/``).

        Returns:
            What the scan did.
        """
        start = time.time()
        perf.log("scan.start", None, targets=len(targets))
        if self._invalid_globs:
            ui.notify(_INVALID_GLOBS, patterns=" | ".join(self._invalid_globs))
        folders = self._resolve_targets(targets)
        if self._skipped:
            ui.notify(_SKIPPED_SOURCES, sources=", ".join(self._skipped))
        self._note_network(folders)
        for folder in folders:
            self._remember(pictures.keys_under(self._conn, folder.key).values())
        found = self._check_folders(folders)
        cancelled = found is None or self._process(found)
        # Not after a cancel: the next scan then still finds every folder that differs. After the
        # records, so that a failure among them leaves the rows for the next scan as well.
        if not cancelled:
            self._store_folder_art()
        result = self._result(cancelled)
        self._log_total(start, result, len({picture.identity_key for picture in found or ()}))
        return result

    def _note_network(self, folders: Iterable[_Folder]) -> None:
        """Show the "can take long" progress line when a folder is listed through a network Source.

        Shown once per Kodi session (spec FR-057); the line is claimed only when it is shown, so a
        progress that shows no note (the automatic update's background dialog) leaves it for a
        later scan. Called before the first stage, which sends it.

        Args:
            folders: The resolved targets.
        """
        network = any(paths.is_network(folder.walk_root.access_root) for folder in folders)
        if network and self._progress.shows_notes and session.claim_notice(_NETWORK_NOTICE):
            self._progress.note(_NETWORK_SCAN)

    def _log_total(self, start: float, result: ScanResult, found: int) -> None:
        """Log the measurement of the whole scan (``scan.total``, ``kodi.perf``).

        Args:
            start: When the scan started, from ``time.time()``.
            result: What the scan did.
            found: How many files the folder check found, each once however many Sources own
                it.
        """
        perf.log(
            "scan.total", perf.elapsed_ms(start), folders=self._listed, pictures=found,
            added=result.added, updated=result.updated, excluded=result.excluded,
            failed=result.failed, cancelled=int(result.cancelled),
        )  # fmt: skip

    def _result(self, cancelled: bool) -> ScanResult:
        """Assemble the result: each file counted once by its outcome, and the failed paths.

        Args:
            cancelled: Whether the user cancelled.

        Returns:
            The result.
        """
        counts = collections.Counter(self._outcome(key) for key in self._outcomes)
        return ScanResult(
            counts[ADDED],
            counts[UPDATED],
            counts[EXCLUDED],
            counts[FAILED] + self._failed_paths,
            list(self._invalid_globs),
            list(self._skipped),
            cancelled,
        )

    def _outcome(self, key: str) -> str:
        """Give a file's outcome: the first in :data:`_PRIORITY` that one of its records had.

        Args:
            key: The file's identity key.

        Returns:
            The outcome; :data:`FAILED` if no record had one (the file is not a picture).
        """
        outcomes = self._outcomes.get(key, set())
        return next((outcome for outcome in _PRIORITY if outcome in outcomes), FAILED)

    # --- targets ----------------------------------------------------------------------------

    def _resolve_targets(self, targets: Sequence[str]) -> list[_Folder]:
        """Turn the targets into the folders to start listing from.

        Args:
            targets: The target paths.

        Returns:
            One folder per target inside a Picture Source, nested targets dropped.
        """
        folders = []
        for target in targets:
            folder = self._resolve(target)
            if folder is not None:
                folders.append(folder)
        return _without_nested_targets(folders)

    def _resolve(self, target: str) -> _Folder | None:
        """Find a target's owning Source and its path below it in disk notation.

        Args:
            target: The target path.

        Returns:
            The folder; ``None`` for a virtual Source (noted as skipped) or a path outside every
            Source (counted as failed).
        """
        translated = vfs.translate(target)
        key = paths.identity_key(translated)
        root_key = _walk_root(self._roots, key)
        if root_key is None:
            self._not_scannable(key)
            return None
        walk_rel = "/".join(paths.tail_segments(translated, _depth(root_key, key)))
        return _Folder(self._roots[root_key], key, walk_rel)

    def _not_scannable(self, key: str) -> None:
        """Note a target that no scannable root contains.

        Args:
            key: The target's identity key.
        """
        for virtual in self._virtual:
            virtual_key = paths.identity_key(virtual)
            if key == virtual_key or paths.is_under(virtual_key, key):
                self._skipped.append(virtual)
                return
        self._failed_paths += 1
        log.warning(f"scan: {key} is not inside a Picture Source")

    def _remember(self, records: Iterable[pictures.StoredPicture]) -> None:
        """Note registered records, to look them up by owning Source and file.

        Args:
            records: The records.
        """
        for record in records:
            self._existing[(record.source_root, record.identity_key)] = record
            self._registered.add(record.identity_key)

    # --- stage 1: checking folders ----------------------------------------------------------

    def _check_folders(self, targets: list[_Folder]) -> list[_Found] | None:
        """List every folder below the targets once and collect the pictures to process.

        Args:
            targets: The folders to start from.

        Returns:
            The pictures, folder by folder (breadth first, in listing order); ``None`` if the user
            cancelled.
        """
        self._progress.stage(_CHECKING_FOLDERS, unit_id=_FILES)
        queue = collections.deque(targets)
        found: list[_Found] = []
        while queue:
            if self._progress.cancelled():
                return None
            folder = queue.popleft()
            start = time.time()
            pictures_found = self._check_folder(folder, queue)
            scheme = perf.scheme(folder.walk_root.access_root)
            perf.log(
                "scan.folder", perf.elapsed_ms(start), scheme=scheme, pictures=len(pictures_found)
            )
            self._listed += 1
            found.extend(pictures_found)
            self._progress.advance(len(pictures_found), _last_segment(folder.key))
        return found

    def _check_folder(self, folder: _Folder, queue: collections.deque[_Folder]) -> list[_Found]:
        """List one folder: queue its subfolders and keep its pictures that are not excluded.

        Args:
            folder: The folder.
            queue: The folders still to list; the subfolders are added to it.

        Returns:
            The folder's pictures to process.
        """
        entries = self._list(folder)
        if entries is None:
            return []
        lineage = self._lineage(folder)
        if lineage is None:
            return []
        self._folder_art[folder.key] = _folder_art(entries)
        owners = self._owners(folder)
        found = []
        for entry in entries:
            if entry.is_dir:
                key = paths.identity_key(f"{folder.key}/{entry.name}")
                walk_rel = f"{folder.walk_rel}/{entry.name}" if folder.walk_rel else entry.name
                queue.append(_Folder(folder.walk_root, key, walk_rel, lineage))
                continue
            for owner in owners:
                picture = _found(folder, owner, entry)
                if self._wanted(picture, entry.name):
                    found.append(picture)
        return found

    def _list(self, folder: _Folder) -> list[jsonrpc.DirEntry] | None:
        """List a folder once (research R5), counting a folder that cannot be listed as failed.

        Args:
            folder: The folder.

        Returns:
            Its entries, or ``None`` if Kodi could not list it.
        """
        try:
            return jsonrpc.get_directory(_folder_access(folder.walk_root, folder.walk_rel))
        except jsonrpc.DirectoryUnavailable as error:
            self._failed_paths += 1
            log.warning(f"scan: cannot list {folder.key}: {error}")
            return None

    def _lineage(self, folder: _Folder) -> frozenset[tuple[int, int]] | None:
        """Check a listed folder for a cycle and give the ancestors of its subfolders (T268).

        Kodi lists a folder link (or a Windows junction) as a folder and does not detect cycles,
        so a link to a folder above it would be walked again and again. A folder with the
        identity of one of its ancestors is such a cycle: it is skipped with a warning and is not
        a failure. Identities are read only now, after the listing succeeded (see
        :func:`vfs.folder_identity`); a folder without one is never skipped.

        Args:
            folder: The folder, just listed.

        Returns:
            The identities of the folder and its ancestors; ``None`` if the folder is a cycle.
        """
        ancestors = folder.ancestors
        if ancestors is None:
            ancestors = self._target_ancestors(folder)
        identity = vfs.folder_identity(_folder_access(folder.walk_root, folder.walk_rel))
        if identity is None:
            return ancestors
        if identity in ancestors:
            log.warning(f"scan: skipped {folder.key}: it leads back to a folder above it")
            return None
        return ancestors | {identity}

    @staticmethod
    def _target_ancestors(target: _Folder) -> frozenset[tuple[int, int]]:
        """Read the identities of the folders from a target's walk root down to its parent.

        Called once the target was listed, so these folders exist.

        Args:
            target: A scan target.

        Returns:
            The identities that could be read.
        """
        segments = target.walk_rel.split("/") if target.walk_rel else []
        identities = (
            vfs.folder_identity(_folder_access(target.walk_root, "/".join(segments[:depth])))
            for depth in range(len(segments))
        )
        return frozenset(identity for identity in identities if identity is not None)

    def _owners(self, folder: _Folder) -> list[tuple[sources.SourceRoot, str]]:
        """Find the owning Sources of a folder's files: every current root containing the folder.

        Args:
            folder: The folder.

        Returns:
            Each root, in ``sources.xml`` order, with the folder's path below it in disk notation,
            taken from the listed path below the walk root.
        """
        walk_key = folder.walk_root.identity_root
        owners = []
        for root_key in paths.containing_roots(self._roots, folder.key):
            depth = _depth(walk_key, root_key)
            owners.append((self._roots[root_key], "/".join(folder.walk_rel.split("/")[depth:])))
        return owners

    def _wanted(self, picture: _Found, file_name: str) -> bool:
        """Tell whether a listed file is a picture to process, noting it if it is excluded.

        Glob patterns (file patterns on the file, path patterns on its folders) are decided below
        the record's own root. Exclusion paths and the video setting do not depend on the root: a
        video is new only if no Source has a record of it.

        Args:
            picture: The listed file under one of its owning Sources.
            file_name: Its name in disk notation.

        Returns:
            False for files that are not pictures and for excluded pictures.
        """
        media_type = _media_type(picture.extension)
        if media_type is None:
            return False
        if exclusions.is_excluded(
            picture.rel_path,
            file_name,
            picture.identity_key,
            self._globs,
            self._exclusion_keys,
            self._folder_globs,
        ) or (
            media_type == "video"
            and self._exclude_videos
            and picture.identity_key not in self._registered
        ):
            self._outcomes[picture.identity_key].add(EXCLUDED)
            return False
        return True

    def _store_folder_art(self) -> None:
        """Write the rows of the listed folders that differ from the stored ones (T275).

        Kodi's cached picture of a folder whose image files changed is removed after the commit:
        a scan that fails before leaves the old row, so the next one finds the difference again.
        """
        stored = folder_art.load(self._conn, list(self._folder_art))
        changed = {key: art for key, art in self._folder_art.items() if stored.get(key) != art}
        if not changed:
            return
        with db.transaction(self._conn):
            folder_art.store(self._conn, changed)
        # No record may have changed, but the lists' art did: skins must reload.
        self.changed = True
        for key in changed:
            # A new row removes nothing: the first scan of a library would ask Kodi per folder. A
            # changed one always has another fingerprint, which covers ``folder.jpg`` as well.
            if key in stored:
                self._forget_composite(key)

    def _forget_composite(self, folder_key: str) -> None:
        """Remove Kodi's cached picture of a folder, four of its pictures tiled (T277).

        Kodi never looks at the folder again once it has cached one. The URLs are built from the
        records as ``/v2/`` does, under every Source: which record it shows depends on the Sources
        that are open at that moment, and each may spell the path in another way.

        Args:
            folder_key: The folder's identity key.
        """
        urls = {
            paths.picturefolder_url(
                paths.folder_above(
                    paths.strip_credentials(
                        paths.access_path(self._roots[root].access_root, rel_path)
                    ),
                    1,
                )
            )
            for root, rel_path in pictures.direct_image_paths(self._conn, folder_key)
            if root in self._roots
        }
        try:
            for url in sorted(urls):
                for texture_id in jsonrpc.get_texture_ids(url):
                    jsonrpc.remove_texture(texture_id)
        except jsonrpc.RequestFailed as error:
            # An old picture in the cache is no reason to fail a scan that is already stored.
            log.warning(f"scan: cannot remove the cached picture of {folder_key}: {error}")

    # --- one file ---------------------------------------------------------------------------

    def add_file(self, path: str) -> str:
        """Register or update one file under every Source containing it, with the scan's rules.

        Only the file's folder is listed, once; the file is matched in it by identity key, so
        another normal form of its name still finds it. The records' changes are committed
        together.

        Args:
            path: The file path in any notation Kodi uses.

        Returns:
            One of :data:`ADDED`, :data:`UPDATED`, :data:`UNCHANGED`, :data:`EXCLUDED`,
            :data:`OUTSIDE` (in no Picture Source) or :data:`FAILED` (not listed, not read). With
            several owning Sources, the first of added, updated, failed, unchanged and excluded
            that happened to one of its records.
        """
        located = self._file_folder(path)
        if located is None:
            return OUTSIDE
        folder, key = located
        entry = self._listed_file(folder, key)
        if entry is None:
            return FAILED
        self._remember(pictures.get_by_key(self._conn, key))
        writes = []
        for owner in self._owners(folder):
            picture = _found(folder, owner, entry)
            write = self._prepare(picture) if self._wanted(picture, entry.name) else None
            if write is not None:
                writes.append(write)
        self._commit(writes)
        self._store_folder_art()
        return self._outcome(key)

    def _file_folder(self, path: str) -> tuple[_Folder, str] | None:
        """Find the folder holding a file, as a folder to list.

        Args:
            path: The file path.

        Returns:
            The folder and the file's identity key; ``None`` if no Picture Source holds the file.
        """
        translated = vfs.translate(path)
        key = paths.identity_key(translated)
        folder_key = key.rsplit("/", 1)[0]
        root_key = _walk_root(self._roots, folder_key)
        if root_key is None:
            return None
        walk_rel = paths.tail_segments(translated, _depth(root_key, key))[:-1]
        return _Folder(self._roots[root_key], folder_key, "/".join(walk_rel)), key

    def _listed_file(self, folder: _Folder, key: str) -> jsonrpc.DirEntry | None:
        """List a folder and find one file in it.

        Args:
            folder: The folder.
            key: The file's identity key.

        Returns:
            The file's entry, or ``None`` if the folder cannot be listed or does not hold it.
        """
        entries = self._list(folder)
        if entries is not None:
            # The listing holds the whole folder, so its row can be brought up to date as well.
            self._folder_art[folder.key] = _folder_art(entries)
        for entry in entries or []:
            if not entry.is_dir and paths.identity_key(f"{folder.key}/{entry.name}") == key:
                return entry
        if entries is not None:
            log.warning(f"add: {key} is not in its folder")
        return None

    # --- stage 2: processing ----------------------------------------------------------------

    def _process(self, found: list[_Found]) -> bool:
        """Process the found pictures in batches, one transaction per batch.

        The last picture is counted only after its batch is committed, so 100 means done.

        Args:
            found: The pictures from the folder check.

        Returns:
            Whether the user cancelled; the batch in progress is then dropped.
        """
        self._progress.stage(_PROCESSING, len(found), unit_id=_FILES)
        last = len(found) - 1
        for start in range(0, len(found), BATCH_SIZE):
            begun = time.time()
            writes = []
            batch = range(start, min(start + BATCH_SIZE, len(found)))
            for index in batch:
                if self._progress.cancelled():
                    return True
                write = self._prepare(found[index])
                if write is not None:
                    writes.append(write)
                if index != last:
                    self._progress.advance(1, found[index].folder_name)
            self._commit(writes)
            perf.log("scan.batch", perf.elapsed_ms(begun), files=len(batch), written=len(writes))
        if found:
            self._progress.advance(1, found[last].folder_name)
        return False

    def _commit(self, writes: list[_Write]) -> None:
        """Write one batch in one transaction, then note the outcome of each written record.

        Args:
            writes: The batch's record changes.
        """
        if not writes:
            return
        with db.transaction(self._conn):
            for write in writes:
                write.apply(self._conn)
        for write in writes:
            self._outcomes[write.identity_key].add(write.outcome)
        self.changed = True

    def _prepare(self, picture: _Found) -> _Write | None:
        """Decide what a picture needs and read it if it must be read (data-model §6.1).

        The record is the one of the picture's owning Source; the file's records under other
        Sources are not looked at. A record whose only changes are its disk path (a folder
        renamed to another normal form), its place or its listed size gets them without reading
        the file.

        Args:
            picture: The picture under one of its owning Sources.

        Returns:
            The record change, its outcome noted when committed; ``None`` if the record is
            current (noted as unchanged) or the file failed.
        """
        root = picture.root.identity_root
        stored = self._existing.get((root, picture.identity_key))
        if stored is not None and self._needs_place_only(stored, picture):
            return self._place_write(stored, _stored_size(picture.size))
        if (
            stored is None
            or stored.file_mtime != picture.lastmodified
            or stored.location_state != self._location_state
        ):
            record = self._read_or_fail(picture)
            if record is None:
                return None
            outcome = ADDED if stored is None else UPDATED
            write = functools.partial(pictures.upsert_picture, record=record)
            return _Write(picture.identity_key, outcome, write)
        return self._unread_write(stored, picture)

    def _unread_write(self, stored: pictures.StoredPicture, picture: _Found) -> _Write | None:
        """Bring a record read with the current listing time up to the listing, without a read.

        Args:
            stored: The picture's record under this owning Source.
            picture: The picture as listed now.

        Returns:
            The new disk path with the listed size, or the listed size alone, as an update;
            ``None`` if the record is current (noted as unchanged).
        """
        size = _stored_size(picture.size)
        if stored.rel_path != picture.rel_path:
            write = functools.partial(
                pictures.update_rel_path,
                source_root=stored.source_root,
                identity_key=stored.identity_key,
                rel_path=picture.rel_path,
                file_size=size,
            )
        elif stored.file_size != size:
            write = functools.partial(
                pictures.update_file_size,
                source_root=stored.source_root,
                identity_key=stored.identity_key,
                file_size=size,
            )
        else:
            self._outcomes[picture.identity_key].add(UNCHANGED)
            return None
        return _Write(picture.identity_key, UPDATED, write)

    def _needs_place_only(self, stored: pictures.StoredPicture, picture: _Found) -> bool:
        """Tell whether only the country/city conversion was turned on since the last processing.

        Such a record gets its country and city from its stored coordinates (PRD §7.14), unread.
        A changed file or disk path is read as usual.

        Args:
            stored: The picture's record under this owning Source.
            picture: The picture as listed now.

        Returns:
            Whether the record is current except for its country and city.
        """
        return (
            stored.location_state == _COORDINATES
            and self._location_state == _COORDINATES_AND_PLACE
            and stored.file_mtime == picture.lastmodified
            and stored.rel_path == picture.rel_path
        )

    def _place_write(self, stored: pictures.StoredPicture, file_size: int | None) -> _Write:
        """Find the country and city of a record's stored coordinates, to store without a read.

        Args:
            stored: The record, processed with coordinates only.
            file_size: The listed size to store with them, or ``None`` if unknown.

        Returns:
            The record change, an update.
        """
        _, _, country, city = self._location(stored.latitude, stored.longitude)
        write = functools.partial(
            pictures.update_place,
            source_root=stored.source_root,
            identity_key=stored.identity_key,
            country=country,
            city=city,
            location_state=self._location_state,
            file_size=file_size,
        )
        return _Write(stored.identity_key, UPDATED, write)

    def _read_or_fail(self, picture: _Found) -> pictures.PictureRecord | None:
        """Read a picture, noting and logging a failure instead of stopping the scan.

        Args:
            picture: The picture.

        Returns:
            The record, or ``None`` if the file could not be read.
        """
        try:
            return self._read(picture)
        except Exception as error:  # one file must not stop the scan (FR-013)
            self._outcomes[picture.identity_key].add(FAILED)
            log.warning(f"scan: cannot read {picture.identity_key}: {type(error).__name__} {error}")
            return None

    def _read(self, picture: _Found) -> pictures.PictureRecord:
        """Read a picture's metadata and build its record.

        Args:
            picture: The picture.

        Returns:
            The record.

        Raises:
            _Unreadable: If the file gave no bytes although it is not empty.
        """
        access = paths.access_path(picture.root.access_root, picture.rel_path)
        info = exif.ImageInfo(None, None, None, None, None, None)
        media_type = _media_type(picture.extension)
        if media_type == "image":
            info = self._read_image(access, picture)
        elif picture.extension in _MP4_EXTENSIONS:
            info = info._replace(taken_at=self._read_video_time(access, picture))
        latitude, longitude, country, city = self._location(info.latitude, info.longitude)
        return pictures.PictureRecord(
            picture.identity_key, picture.root.identity_root, picture.rel_path, str(media_type),
            times.now_local(), picture.lastmodified, info.taken_at, info.orientation, info.width,
            info.height, latitude, longitude, country, city, self._location_state,
            _stored_size(picture.size),
        )  # fmt: skip

    @staticmethod
    def _read_image(access: str, picture: _Found) -> exif.ImageInfo:
        """Read an image's EXIF and size from the start of the file (research R9).

        Args:
            access: The path to open, credentials included.
            picture: The picture.

        Returns:
            The metadata; fields are ``None`` where the file does not give them.

        Raises:
            _Unreadable: If the file gave no bytes although it is not empty.
        """
        head = vfs.read_head(access, exif.HEAD_SIZE)
        if not head and picture.size > 0:
            raise _Unreadable("no data")
        return exif.read_image_info(head, picture.extension)

    @staticmethod
    def _read_video_time(access: str, picture: _Found) -> str | None:
        """Read an MP4 or MOV creation time as local time (research R8).

        Args:
            access: The path to open, credentials included.
            picture: The picture.

        Returns:
            The capture time, or ``None``.

        Raises:
            _Unreadable: If the file gave no bytes although it is not empty.
        """
        with vfs.RangeReader(access) as reader:
            if reader.size == 0 and picture.size > 0:
                raise _Unreadable("no data")
            return mp4.read_creation_time(reader)

    def _location(
        self, latitude: float | None, longitude: float | None
    ) -> tuple[float | None, float | None, str | None, str | None]:
        """Keep as much of a position as the location settings allow (PRD §7.14).

        Args:
            latitude: The EXIF latitude, or ``None``.
            longitude: The EXIF longitude, or ``None``.

        Returns:
            Latitude, longitude, country and city to store.
        """
        if self._location_state == _LOCATION_OFF or latitude is None or longitude is None:
            return None, None, None, None
        if self._location_state == _COORDINATES:
            return latitude, longitude, None, None
        place = self._geocode().lookup(latitude, longitude)
        country, city = place if place is not None else (None, None)
        return latitude, longitude, country, city

    def _geocode(self) -> geocode.Geocoder:
        """Give the scan's geocoder; its data file is read at the first lookup.

        Returns:
            The geocoder.
        """
        if self._geocoder is None:
            self._geocoder = geocode.Geocoder.load(vfs.addon_resource(*GEONAMES))
        return self._geocoder


def _shown(progress: ui.Progress | None) -> ContextManager[ui.Progress]:
    """Give the progress to report to, opening the modal dialog if none was given.

    Args:
        progress: The caller's progress, or ``None``.

    Returns:
        A context manager yielding the progress.
    """
    return ui.progress() if progress is None else contextlib.nullcontext(progress)


def _notify(result: ScanResult) -> None:
    """Show the result notification (PRD §7.3.1).

    Args:
        result: The result.
    """
    parts = [
        (ui.ADDED_FILES, result.added),
        (ui.UPDATED_FILES, result.updated),
        (ui.EXCLUDED_FILES, result.excluded),
        (ui.FAILED_ITEMS, result.failed),
    ]
    if result.cancelled:
        ui.notify_counts(parts, prefix_id=_CANCELLED, say_no_changes=False)
    else:
        ui.notify_counts(parts)


def scan_file(conn: db.Connection, path: str) -> AddResult:
    """Register or update one file inside the caller's write job (PRD §7.3.2 "Add").

    The exclusion rules and the reading are the scan's (PRD §7.3.3, data-model §6.1); only the
    file's folder is listed. The change, if any, is committed here.

    Args:
        conn: The write job's connection.
        path: The file path in any notation Kodi uses (credentials, NFD, case of the scheme).

    Returns:
        The outcome (:data:`ADDED`, :data:`UPDATED`, :data:`UNCHANGED`, :data:`EXCLUDED`,
        :data:`OUTSIDE` or :data:`FAILED`) and whether the library changed.
    """
    run = _Scan(conn, _NoProgress())
    return AddResult(run.add_file(path), run.changed)


def scan(
    targets: Sequence[str], progress: ui.Progress | None = None, *, notify: bool = True
) -> ScanResult | None:
    """Scan folders recursively as a ``scan`` write job and show the result (PRD §7.3.1).

    Args:
        targets: Source roots or folders below them, in any notation Kodi uses.
        progress: Where to report, such as the automatic update's background dialog. If
            ``None``, the modal dialog opens once the job runs (not while it waits).
        notify: Whether to show the result notification; the automatic update shows its own.

    Returns:
        What the scan did; ``None`` if it was cancelled while waiting for another job, or failed.
    """
    runs: list[_Scan] = []

    def job(write_job: writer.WriteJob) -> ScanResult:
        """Run the scan inside the write job.

        Args:
            write_job: The running job.

        Returns:
            What the scan did.
        """
        with _shown(progress) as shown:
            runs.append(_Scan(write_job.conn, shown))
            return runs[0].run(targets)

    result = writer.run_write_job("scan", _SCAN, job, bump_version=False)
    if runs and runs[0].changed:
        session.bump_library_version()
    if result is not None and notify:
        _notify(result)
    return result
