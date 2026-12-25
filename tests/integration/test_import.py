"""Tests for importing an export file (T133, export-format.md §3-§4, AC 12, 24-26, FR-043-FR-045).

The import runs as the add-on will run it: the file is read and checked in the modal progress
dialog (``load_and_validate``), then previewed and merged inside an ``import`` write job
(``preview``, ``apply_import``), against the library in the fake ``addon_data`` and Sources of the
fake file system. Every expected value is a hand-written literal or a path of a fixture Source.

Rules (export-format §3, §4, PRD §7.13, research R15, R16):

- A file is rejected before anything starts if it is not a readable PictureLib export, has a
  newer format version, or breaks a format rule; the rejection names why and where. Unknown
  fields are ignored, except in a smart ``query``. ``system.*`` album rows are ignored.
- Records of Sources that are not current Sources are skipped and their roots named, each once;
  records whose file is not in its folder listing are skipped. Each Source root is listed first
  and once, each folder once; no picture is read, no exclusion rule applies.
- Existing records keep their values and get only their empty fields; location values follow the
  lower of the record's (or the file's) state and the current settings.
- Albums merge by public ID; members, conditions and posters resolve against the merged library;
  cycles are skipped in file order; new empty albums are created, named, and never deleted.
- Preview merges and rolls back; the import backs up first and merges in one transaction with the
  job's end status. Cancel before the merge changes nothing; cancel in the merge rolls it back.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any, Callable, Dict, Sequence

import fakekodi
import pytest
import xbmc
import xbmcvfs
from fakekodi import Source
from picturelib.domain.albums import Picture
from picturelib.domain.smart import SmartQuery
from picturelib.kodi import ui
from picturelib.library import albums as library_albums
from picturelib.library import writer
from picturelib.storage import db, jobs, pictures
from picturelib.storage import exclusions as exclusion_paths
from picturelib.storage import smart as smart_repo
from picturelib.transfer import importer
from picturelib.transfer.importer import ImportPlan, ImportRejected, ImportReport

from integration import library_builder
from integration.library_builder import record

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
NOW = "2023-11-14 22:13:20"
ID_A = "3f0c2a8e-6c2b-4f7e-9a51-2d6f1c9b7e40"
ID_B = "0b7d3c51-1e1f-4a8e-8d2a-9c4e5f6a7b8c"
ID_C = "7a1e9f30-0c4d-4b2a-8e6f-1d2c3b4a5f60"
ID_D = "c4d5e6f7-0a1b-4c2d-8e3f-a1b2c3d4e5f6"
CREATED = "2026-11-02 09:00:00"
MODIFIED = "2026-11-03 09:00:00"
ROOT = "/m/P"
DROP = object()  # A mutation that removes the field.

JsonObject = Dict[str, Any]
SourceBuilder = Callable[..., Source]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment; progress then updates on percent changes only.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


# --- file builders -------------------------------------------------------------------------------


def _picture(key: str, root: str = ROOT, **fields: object) -> JsonObject:
    """Build a picture entry with its required fields, the relative path being the rest of the key.

    Args:
        key: The identity key.
        root: The owning Source root.
        **fields: Other fields to set (optional ones, or overrides).

    Returns:
        The entry.
    """
    entry: JsonObject = {
        "key": key,
        "source_root": root,
        "rel_path": key[len(root) + 1 :],
        "media_type": "video" if key.endswith(".mp4") else "image",
        "added_at": "2026-11-01 10:00:00",
        "location_state": 2,
    }
    entry.update(fields)
    return entry


def _standard(
    public_id: str,
    name: str,
    members: Sequence[tuple[str, str]] = (),
    poster: str | None = None,
    created_at: str = CREATED,
    modified_at: str = MODIFIED,
) -> JsonObject:
    """Build a standard album entry.

    Args:
        public_id: The public ID.
        name: The name.
        members: ``(kind, ref)`` per member, in order.
        poster: The poster's identity key.
        created_at: When it was created.
        modified_at: When it was last changed.

    Returns:
        The entry.
    """
    return {
        "public_id": public_id,
        "type": "standard",
        "name": name,
        "created_at": created_at,
        "modified_at": modified_at,
        "poster": poster,
        "members": [{"kind": kind, "ref": ref} for kind, ref in members],
    }


def _condition(field: str, op: str, value: object, join: str | None = None) -> JsonObject:
    """Build a smart condition.

    Args:
        field: The field.
        op: The operator.
        value: The value.
        join: Its ``join``, written only if given.

    Returns:
        The condition.
    """
    condition: JsonObject = {"field": field, "op": op, "value": value}
    if join is not None:
        condition["join"] = join
    return condition


def _query(
    parens: dict[str, tuple[str, int, int]] | None = None, **conditions: list[JsonObject]
) -> JsonObject:
    """Build a smart definition (v2): categories joined by ``and`` without parentheses unless given.

    Args:
        parens: ``(join, open, close)`` of the categories that have other ones.
        **conditions: The conditions of each category that has any, by category name.

    Returns:
        The definition, sorted by path.
    """
    shapes = parens or {}
    categories = []
    for name in ("media", "date", "place", "folder", "album", "path"):
        join, opened, closed = shapes.get(name, ("and", 0, 0))
        categories.append(
            {
                "category": name,
                "join": join,
                "open": opened,
                "close": closed,
                "conditions": conditions.get(name, []),
            }
        )
    return {
        "version": 2,
        "categories": categories,
        "sort": {"field": "path", "direction": "asc"},
        "limit": None,
    }


def _smart(
    public_id: str,
    name: str,
    query: JsonObject,
    poster: str | None = None,
    created_at: str = CREATED,
    modified_at: str = MODIFIED,
) -> JsonObject:
    """Build a smart album entry.

    Args:
        public_id: The public ID.
        name: The name.
        query: The definition.
        poster: The poster's identity key.
        created_at: When it was created.
        modified_at: When it was last changed.

    Returns:
        The entry.
    """
    return {
        "public_id": public_id,
        "type": "smart",
        "name": name,
        "created_at": created_at,
        "modified_at": modified_at,
        "poster": poster,
        "query": query,
    }


def _document(pictures: Sequence[JsonObject] = (), albums: Sequence[JsonObject] = ()) -> JsonObject:
    """Build a whole file.

    Args:
        pictures: The picture entries.
        albums: The album entries.

    Returns:
        The file's top-level object.
    """
    return {
        "format": "picturelib-export",
        "format_version": 2,
        "schema_version": 4,
        "addon_version": "0.1.0",
        "exported_at": "2026-11-09 21:30:00",
        "pictures": list(pictures),
        "albums": list(albums),
    }


def _write_text(folder: Path, text: str | bytes) -> str:
    """Write a file to import.

    Args:
        folder: The folder.
        text: The file's text (written as UTF-8) or bytes.

    Returns:
        Its path.
    """
    path = folder / "가져오기.json"
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return str(path)


def _write(folder: Path, document: JsonObject) -> str:
    """Write a file to import as the export writes it: UTF-8 JSON, Korean unescaped.

    Args:
        folder: The folder.
        document: The file's top-level object.

    Returns:
        Its path.
    """
    return _write_text(folder, json.dumps(document, ensure_ascii=False))


# --- running the import --------------------------------------------------------------------------


def _load(path: str) -> ImportPlan | None:
    """Read and check a file in the modal progress dialog, as the add-on does.

    Args:
        path: The file.

    Returns:
        What ``load_and_validate`` returned.
    """
    with ui.progress() as shown:
        return importer.load_and_validate(path, shown)


def _rejection(path: str) -> ImportRejected:
    """Load a file that must be rejected.

    Args:
        path: The file.

    Returns:
        The rejection.
    """
    with pytest.raises(ImportRejected) as raised:
        _load(path)
    return raised.value


def _plan(folder: Path, document: JsonObject) -> ImportPlan:
    """Write a file and load it.

    Args:
        folder: Where to write it.
        document: Its content.

    Returns:
        The plan.
    """
    plan = _load(_write(folder, document))
    assert plan is not None
    return plan


def _import(plan: ImportPlan) -> ImportReport | None:
    """Merge a plan in an ``import`` write job, as the add-on does once the user confirms.

    Args:
        plan: The plan.

    Returns:
        What ``apply_import`` returned; ``None`` also if the job failed.
    """

    def job(running: writer.WriteJob) -> ImportReport | None:
        """Merge inside the job.

        Args:
            running: The running job.

        Returns:
            The report.
        """
        with ui.progress() as shown:
            return importer.apply_import(running, plan, shown)

    return writer.run_write_job("import", 30503, job)


def _preview(plan: ImportPlan) -> ImportReport | None:
    """Preview a plan in an ``import`` write job.

    Args:
        plan: The plan.

    Returns:
        What ``preview`` returned.
    """

    def job(running: writer.WriteJob) -> ImportReport | None:
        """Preview inside the job.

        Args:
            running: The running job.

        Returns:
            The report.
        """
        with ui.progress() as shown:
            return importer.preview(running.conn, plan, shown)

    return writer.run_write_job("import", 30503, job)


def _imported(folder: Path, document: JsonObject) -> ImportReport:
    """Write, load and import a file.

    Args:
        folder: Where to write it.
        document: Its content.

    Returns:
        The report.
    """
    report = _import(_plan(folder, document))
    assert report is not None
    return report


# --- §3 rejections before anything starts --------------------------------------------------------


def _valid() -> JsonObject:
    """Build a file that passes every check, to break one field at a time.

    Returns:
        The file: one picture with every field, a standard album with each kind of member and a
        poster, and a smart album.
    """
    key = f"{ROOT}/2024/a.jpg"
    picture = _picture(
        key,
        file_mtime="2024-05-03T03:00:00Z",
        taken_at="2024-05-03 11:58:21",
        orientation=1,
        width=4032,
        height=3024,
        latitude=37.5665,
        longitude=126.978,
        country="Korea, Republic of",
        city="서울",
        file_size=2048,
    )
    members = [("picture", key), ("folder", f"{ROOT}/2024"), ("album", ID_B)]
    query = _query(date=[_condition("rep_date", "after", "2024-01-01")])
    return _document(
        [picture], [_standard(ID_A, "가족 여행", members, poster=key), _smart(ID_B, "2024", query)]
    )


def _mutated(path: Sequence[object], value: object) -> JsonObject:
    """Build the valid file with one value changed or removed.

    Args:
        path: The keys and indexes down to the value.
        value: The new value, or :data:`DROP` to remove it.

    Returns:
        The file.
    """
    document = _valid()
    holder: Any = document
    for step in path[:-1]:
        holder = holder[step]
    if value is DROP:
        del holder[path[-1]]
    else:
        holder[path[-1]] = value
    return document


def test_valid_file_is_accepted(tmp_path: Path) -> None:
    """The file the rejection cases break passes every check.

    Catches: a check that refuses a valid field, which would make every rejection case vacuous.

    Args:
        tmp_path: pytest's per-test directory.
    """
    plan = _load(_write(tmp_path, _valid()))

    assert plan is not None


P = ("pictures", 0)
A = ("albums", 0)
S = ("albums", 1)
NOT_EXPORT, NEWER, INVALID = importer.NOT_EXPORT, importer.NEWER_VERSION, importer.INVALID
REJECTIONS: list[tuple[tuple[object, ...], object, str, str]] = [
    (("format",), DROP, NOT_EXPORT, "format"),
    (("format",), "picturelib-backup", NOT_EXPORT, "format"),
    (("format_version",), 3, NEWER, "format_version"),
    (("format_version",), DROP, INVALID, "format_version"),
    (("format_version",), "1", INVALID, "format_version"),
    (("format_version",), True, INVALID, "format_version"),
    (("format_version",), 0, INVALID, "format_version"),
    (("pictures",), DROP, INVALID, "pictures"),
    (("pictures",), {}, INVALID, "pictures"),
    (("albums",), DROP, INVALID, "albums"),
    (P, "a.jpg", INVALID, "pictures[0]"),
    ((*P, "key"), DROP, INVALID, "pictures[0].key"),
    ((*P, "source_root"), DROP, INVALID, "pictures[0].source_root"),
    ((*P, "rel_path"), DROP, INVALID, "pictures[0].rel_path"),
    ((*P, "media_type"), DROP, INVALID, "pictures[0].media_type"),
    ((*P, "added_at"), DROP, INVALID, "pictures[0].added_at"),
    ((*P, "location_state"), DROP, INVALID, "pictures[0].location_state"),
    ((*P, "media_type"), "audio", INVALID, "pictures[0].media_type"),
    ((*P, "added_at"), "2026-11-01T10:00:00", INVALID, "pictures[0].added_at"),
    ((*P, "added_at"), "2026-02-30 10:00:00", INVALID, "pictures[0].added_at"),
    ((*P, "added_at"), "2026-11-01 10:00", INVALID, "pictures[0].added_at"),
    ((*P, "added_at"), "2026-11-1 10:00:00", INVALID, "pictures[0].added_at"),
    ((*P, "file_mtime"), "2024-05-03 03:00:00", INVALID, "pictures[0].file_mtime"),
    ((*P, "file_mtime"), "2024-13-03T03:00:00Z", INVALID, "pictures[0].file_mtime"),
    ((*P, "taken_at"), "2024:05:03 11:58:21", INVALID, "pictures[0].taken_at"),
    ((*P, "location_state"), 3, INVALID, "pictures[0].location_state"),
    ((*P, "location_state"), -1, INVALID, "pictures[0].location_state"),
    ((*P, "location_state"), True, INVALID, "pictures[0].location_state"),
    ((*P, "location_state"), "2", INVALID, "pictures[0].location_state"),
    ((*P, "location_state"), 2.0, INVALID, "pictures[0].location_state"),
    ((*P, "orientation"), 0, INVALID, "pictures[0].orientation"),
    ((*P, "orientation"), 9, INVALID, "pictures[0].orientation"),
    ((*P, "orientation"), True, INVALID, "pictures[0].orientation"),
    ((*P, "orientation"), 1.5, INVALID, "pictures[0].orientation"),
    ((*P, "width"), 0, INVALID, "pictures[0].width"),
    ((*P, "width"), "4032", INVALID, "pictures[0].width"),
    ((*P, "width"), 2**63, INVALID, "pictures[0].width"),
    ((*P, "height"), -1, INVALID, "pictures[0].height"),
    ((*P, "latitude"), 90.5, INVALID, "pictures[0].latitude"),
    ((*P, "latitude"), -91, INVALID, "pictures[0].latitude"),
    ((*P, "latitude"), "37.5", INVALID, "pictures[0].latitude"),
    ((*P, "latitude"), True, INVALID, "pictures[0].latitude"),
    ((*P, "longitude"), 180.5, INVALID, "pictures[0].longitude"),
    ((*P, "longitude"), -181, INVALID, "pictures[0].longitude"),
    ((*P, "country"), 1, INVALID, "pictures[0].country"),
    ((*P, "city"), ["서울"], INVALID, "pictures[0].city"),
    ((*P, "file_size"), -1, INVALID, "pictures[0].file_size"),
    ((*P, "file_size"), "2048", INVALID, "pictures[0].file_size"),
    ((*P, "file_size"), True, INVALID, "pictures[0].file_size"),
    ((*P, "file_size"), 2048.0, INVALID, "pictures[0].file_size"),
    ((*P, "file_size"), 2**63, INVALID, "pictures[0].file_size"),
    ((*P, "source_root"), "smb://user:pw@nas/P", INVALID, "pictures[0].source_root"),
    ((*P, "source_root"), "/m/P/", INVALID, "pictures[0].source_root"),
    ((*P, "source_root"), "", INVALID, "pictures[0].source_root"),
    ((*P, "source_root"), 1, INVALID, "pictures[0].source_root"),
    ((*P, "rel_path"), "", INVALID, "pictures[0].rel_path"),
    ((*P, "rel_path"), "../P/2024/a.jpg", INVALID, "pictures[0].rel_path"),
    ((*P, "rel_path"), "2024/./a.jpg", INVALID, "pictures[0].rel_path"),
    ((*P, "rel_path"), "2024//a.jpg", INVALID, "pictures[0].rel_path"),
    ((*P, "rel_path"), "/2024/a.jpg", INVALID, "pictures[0].rel_path"),
    ((*P, "rel_path"), "2024/a.jpg/", INVALID, "pictures[0].rel_path"),
    ((*P, "key"), f"{ROOT}/2024/b.jpg", INVALID, "pictures[0].key"),
    ((*P, "key"), "/m/P/2024/A.jpg", INVALID, "pictures[0].key"),
    (A, "album", INVALID, "albums[0]"),
    ((*A, "public_id"), DROP, INVALID, "albums[0].public_id"),
    ((*A, "public_id"), "Not-A-UUID", INVALID, "albums[0].public_id"),
    ((*A, "public_id"), ID_A.upper(), INVALID, "albums[0].public_id"),
    ((*A, "type"), DROP, INVALID, "albums[0].type"),
    ((*A, "type"), "system", INVALID, "albums[0].type"),
    ((*A, "name"), DROP, INVALID, "albums[0].name"),
    ((*A, "name"), "", INVALID, "albums[0].name"),
    ((*A, "name"), "   ", INVALID, "albums[0].name"),
    ((*A, "name"), "가" * 21, INVALID, "albums[0].name"),
    ((*A, "name"), 7, INVALID, "albums[0].name"),
    ((*A, "created_at"), DROP, INVALID, "albums[0].created_at"),
    ((*A, "modified_at"), "2026-11-03", INVALID, "albums[0].modified_at"),
    ((*A, "poster"), f"{ROOT}/2024/a.jpg/", INVALID, "albums[0].poster"),
    ((*A, "poster"), 1, INVALID, "albums[0].poster"),
    ((*A, "members"), DROP, INVALID, "albums[0].members"),
    ((*A, "members"), {}, INVALID, "albums[0].members"),
    ((*A, "members", 0), "picture", INVALID, "albums[0].members[0]"),
    ((*A, "members", 0, "kind"), "file", INVALID, "albums[0].members[0].kind"),
    ((*A, "members", 0, "ref"), DROP, INVALID, "albums[0].members[0].ref"),
    ((*A, "members", 0, "ref"), "smb://user:pw@nas/a.jpg", INVALID, "albums[0].members[0].ref"),
    ((*A, "members", 1, "ref"), f"{ROOT}//2024", INVALID, "albums[0].members[1].ref"),
    ((*A, "members", 2, "ref"), "Not-A-UUID", INVALID, "albums[0].members[2].ref"),
    ((*A, "members", 2, "ref"), "system.All_Pictures", INVALID, "albums[0].members[2].ref"),
    ((*S, "public_id"), ID_A, INVALID, "albums[1].public_id"),
    ((*S, "query"), DROP, INVALID, "albums[1].query"),
    ((*S, "query", "extra"), 1, INVALID, "albums[1].query"),
    ((*S, "query", "categories", 1, "conditions", 0, "extra"), 1, INVALID, "albums[1].query"),
    ((*S, "query", "categories", 1, "open"), 1, INVALID, "albums[1].query"),
    ((*S, "query", "version"), 3, INVALID, "albums[1].query"),
    ((*S, "query", "version"), 1, INVALID, "albums[1].query"),
    (
        (*S, "query", "categories", 5, "conditions"),
        [{"field": "items", "op": "in", "value": f"{ROOT}/2024"}],
        INVALID,
        "albums[1].query",
    ),
    (
        (*S, "query", "categories", 5, "conditions"),
        [{"field": "items", "op": "under", "value": "smb://user:pw@nas/사진"}],
        INVALID,
        "albums[1].query",
    ),
    (
        (*S, "query", "categories", 1, "conditions", 0, "value"),
        "2024-1-1",
        INVALID,
        "albums[1].query",
    ),
]


@pytest.mark.parametrize(("path", "value", "kind", "where"), REJECTIONS)
def test_file_breaking_a_rule_is_rejected_saying_why_and_where(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    path: tuple[object, ...],
    value: object,
    kind: str,
    where: str,
) -> None:
    """Each §3 rule, broken alone in a valid file, rejects the file before anything starts.

    Catches: a missing check (a hand-edited file is untrusted), ``bool`` taken for an integer, a
    rejection that does not say which rule or where, a check that writes anything first.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        path: The keys and indexes down to the broken value.
        value: The broken value, or :data:`DROP`.
        kind: The expected reason.
        where: The expected place in the file.
    """
    before = list(library_db.iterdump())

    rejection = _rejection(_write(tmp_path, _mutated(path, value)))

    assert (rejection.kind, rejection.where) == (kind, where)
    assert list(library_db.iterdump()) == before


def test_windows_relative_path_climbing_out_through_a_backslash_is_rejected(
    tmp_path: Path,
) -> None:
    r"""``..\a.jpg`` below ``C:/P`` has no ``..`` segment, but its key ``C:/P/../a.jpg`` has.

    The identity key turns a Windows path's ``\`` into ``/``, so the key is checked too.

    Catches: a hand-made file registering a file outside its Source on Windows.

    Args:
        tmp_path: pytest's per-test directory.
    """
    picture = _picture("C:/P/../a.jpg", "C:/P", rel_path="..\\a.jpg")

    rejection = _rejection(_write(tmp_path, _document([picture])))

    assert (rejection.kind, rejection.where) == (INVALID, "pictures[0].key")


def test_two_entries_of_one_record_are_rejected(tmp_path: Path) -> None:
    """The same ``(source_root, key)`` twice is a duplicate.

    Catches: a missing duplicate check (the second entry would silently win).

    Args:
        tmp_path: pytest's per-test directory.
    """
    document = _valid()
    document["pictures"].append(copy.deepcopy(document["pictures"][0]))

    rejection = _rejection(_write(tmp_path, document))

    assert (rejection.kind, rejection.where) == (INVALID, "pictures[1]")


def test_one_file_under_two_sources_is_two_records_not_a_duplicate(tmp_path: Path) -> None:
    """The same ``key`` with another ``source_root`` (nested Sources) is accepted.

    Catches: a duplicate check on the key alone.

    Args:
        tmp_path: pytest's per-test directory.
    """
    document = _valid()
    document["pictures"].append(_picture(f"{ROOT}/2024/a.jpg", "/m"))

    assert _load(_write(tmp_path, document)) is not None


# A file's top level up to its album array.
HEAD = b'{"format": "picturelib-export", "format_version": 1, "pictures": [], '


@pytest.mark.parametrize(
    "text",
    [
        b"",
        b"{",
        b"\xff\xfe{}",
        HEAD + b'"albums": ["\xc3"]}',
        b"[]",
        b'"picturelib-export"',
        b"[" * 100_000 + b"]" * 100_000,
        HEAD + b'"albums": ["\\ud800"]}',
    ],
    ids=[
        "empty",
        "truncated",
        "utf16",
        "invalid-utf8",
        "array",
        "string",
        "deeply-nested",
        "lone-surrogate",
    ],
)
def test_file_that_is_no_readable_export_is_rejected_without_a_crash(
    tmp_path: Path, text: bytes
) -> None:
    """Bytes that are not a UTF-8 JSON object are "not a PictureLib export", never an exception.

    Catches: a ``UnicodeDecodeError``, ``JSONDecodeError`` or ``RecursionError`` escaping, or a
    lone surrogate that would fail later when SQLite encodes it.

    Args:
        tmp_path: pytest's per-test directory.
        text: The file's bytes.
    """
    rejection = _rejection(_write_text(tmp_path, text))

    assert (rejection.kind, rejection.where) == (NOT_EXPORT, "$")


def test_missing_file_is_rejected_as_no_readable_export(tmp_path: Path) -> None:
    """A file that cannot be opened is "not a PictureLib export".

    Catches: an exception escaping from reading.

    Args:
        tmp_path: pytest's per-test directory.
    """
    rejection = _rejection(str(tmp_path / "없음.json"))

    assert (rejection.kind, rejection.where) == (NOT_EXPORT, "$")


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_non_finite_numbers_make_the_file_no_readable_export(tmp_path: Path, raw: str) -> None:
    """``NaN``, ``Infinity`` and numbers too large for a float are not JSON numbers.

    Python's JSON reader takes them by default; they must not reach a range check that ``NaN``
    passes, or a database column.

    Args:
        tmp_path: pytest's per-test directory.
        raw: The latitude as written in the file.
    """
    text = json.dumps(_valid(), ensure_ascii=False).replace("37.5665", raw)

    rejection = _rejection(_write_text(tmp_path, text))

    assert (rejection.kind, rejection.where) == (NOT_EXPORT, "$")


def test_unknown_fields_outside_a_query_are_ignored(tmp_path: Path) -> None:
    """Fields the format does not know, at the top, in a picture, an album or a member, are ignored.

    Catches: rejecting files of a later compatible version (export-format §5).

    Args:
        tmp_path: pytest's per-test directory.
    """
    document = _valid()
    document["comment"] = "손으로 고침"
    document["pictures"][0]["rating"] = 5
    document["albums"][0]["color"] = "red"
    document["albums"][0]["members"][0]["note"] = "x"
    document["albums"][1]["members"] = "not used by a smart album"

    assert _load(_write(tmp_path, document)) is not None


def test_optional_fields_given_as_null_are_accepted(tmp_path: Path) -> None:
    """``null`` in an optional field means no value (export-format §2).

    Catches: a type check that refuses ``null`` for optional fields.

    Args:
        tmp_path: pytest's per-test directory.
    """
    document = _valid()
    for field in ("file_mtime", "taken_at", "orientation", "width", "height", "latitude"):
        document["pictures"][0][field] = None
    for field in ("longitude", "country", "city", "file_size"):
        document["pictures"][0][field] = None
    document["albums"][0]["poster"] = None

    assert _load(_write(tmp_path, document)) is not None


def test_system_album_rows_pass_the_format_check_whatever_they_hold(tmp_path: Path) -> None:
    """``system.*`` rows are not checked: the merge ignores them row by row (specs-review H-03).

    Catches: rejecting a file because of a row the import never uses.

    Args:
        tmp_path: pytest's per-test directory.
    """
    document = _valid()
    document["albums"].append({"public_id": "system.all-pictures", "type": "system"})
    document["albums"].append({"public_id": "system.Old_Style", "name": ""})

    assert _load(_write(tmp_path, document)) is not None


def test_file_with_a_byte_order_mark_is_read(tmp_path: Path) -> None:
    """A UTF-8 file saved with a byte order mark, as some editors do, is read.

    Catches: rejecting a hand-edited file over an invisible mark.

    Args:
        tmp_path: pytest's per-test directory.
    """
    text = "\ufeff" + json.dumps(_valid(), ensure_ascii=False)

    assert _load(_write_text(tmp_path, text)) is not None


def test_older_format_version_is_converted_by_its_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a (future) current version 3, a version 2 file goes through the 2-to-3 upgrade first.

    The upgrade here renames a field the version 3 file would have; the file is accepted only
    because the upgrade ran. A version with no upgrade is rejected as invalid.

    Catches: an older version rejected as newer, or read without conversion.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    calls: list[int] = []

    def upgrade(document: dict[str, object]) -> dict[str, object]:
        """Turn a version 2 file into version 3: here ``photos`` becomes ``pictures``.

        Args:
            document: The version 2 file.

        Returns:
            The version 3 file.
        """
        calls.append(2)
        converted = dict(document)
        converted["pictures"] = converted.pop("photos")
        converted["format_version"] = 3
        return converted

    monkeypatch.setattr(importer, "FORMAT_VERSION", 3)
    monkeypatch.setattr(importer, "UPGRADES", {**importer.UPGRADES, 2: upgrade})
    document = _valid()
    document["photos"] = document.pop("pictures")

    plan = _load(_write(tmp_path, document))

    assert plan is not None
    assert calls == [2]
    monkeypatch.setattr(importer, "UPGRADES", {})
    assert _rejection(_write(tmp_path, document)).kind == INVALID


def _version_1(document: JsonObject) -> JsonObject:
    """Turn a file into format version 1: its smart definitions into query v1, five categories.

    Args:
        document: A version 2 file whose definitions have no path condition.

    Returns:
        The version 1 file, as an add-on before T260 wrote it.
    """
    converted = copy.deepcopy(document)
    converted["format_version"] = 1
    for album in converted["albums"]:
        if "query" in album:
            assert album["query"]["categories"][5]["conditions"] == []
            album["query"]["version"] = 1
            album["query"]["categories"] = album["query"]["categories"][:5]
    return converted


def test_version_1_file_imports_its_smart_album_with_an_empty_path_category(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """A format 1 file (query v1) is read as v2: the definition gets an empty ``path`` category.

    Catches: a version 1 file rejected after the move to version 2, or its query v1 read wrong.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    query = _query(
        {"place": ("or", 1, 1)},
        date=[_condition("rep_date", "after", "2024-01-01")],
        place=[_condition("city", "eq", "서울")],
    )
    document = _version_1(_document([], [_smart(ID_A, "옛 파일", query)]))

    report = _imported(tmp_path, document)

    assert _definition(library_db, ID_A) == query
    assert _counts(report) == (0, 1, 0, 0)


def test_version_2_file_imports_a_path_condition_without_checking_the_folder(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """A path value outside every Source, on a share that does not exist, is imported as is.

    PRD §7.13: the next clean or update judges it, not the import.

    Catches: a path value checked against the Sources or the file system on import.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    query = _query(
        {"path": ("or", 0, 0)},
        date=[_condition("taken", "empty", None)],
        path=[_condition("items", "under", "smb://nas/없는 폴더/旅行")],
    )

    report = _imported(tmp_path, _document([], [_smart(ID_A, "경로", query)]))

    assert _definition(library_db, ID_A) == query
    assert _counts(report) == (0, 1, 0, 0)


def test_definition_sorted_by_the_representative_date_imports_unchanged(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """The sort field ``rep_date`` is accepted and stored with its direction and limit.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    query = _query(date=[_condition("taken", "not_empty", None)])
    query["sort"] = {"field": "rep_date", "direction": "desc"}
    query["limit"] = 5

    _imported(tmp_path, _document([], [_smart(ID_A, "날짜순", query)]))

    assert _definition(library_db, ID_A) == query


def test_in_definition_imports_with_its_media_type_and_sort_and_no_limit(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """``in`` may stand with a media type and a sort; the file's limit is not kept beside it.

    Catches: ``in`` with a media type refused, its sort lost, or a limit stored that means
    nothing.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    query = _query(
        media=[_condition("media_type", "is", "video")],
        path=[_condition("items", "in", f"{ROOT}/2024")],
    )
    query["sort"] = {"field": "random", "direction": None}
    query["limit"] = 5

    _imported(tmp_path, _document([], [_smart(ID_A, "바로 안", query)]))

    stored = _definition(library_db, ID_A)
    assert stored is not None
    assert (stored["sort"], stored["limit"]) == ({"field": "random", "direction": None}, None)
    assert stored["categories"] == query["categories"]


def test_rejection_is_logged_with_why_and_where_and_no_credentials(
    tmp_path: Path, kodi: fakekodi.State
) -> None:
    """A rejected file from ``smb://user:pw@...`` is logged once, credentials hidden.

    Catches: a silent rejection, or the file path logged as given.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state.
    """
    share = tmp_path / "share"
    share.mkdir()
    kodi.add_smb_share("nas", "share", share)
    _write(share, _mutated((*P, "media_type"), "audio"))

    _rejection("smb://user:pw@nas/share/가져오기.json")

    warnings = [message for message, level in kodi.log if level == xbmc.LOGWARNING]
    assert len(warnings) == 1
    assert "invalid" in warnings[0]
    assert "pictures[0].media_type" in warnings[0]
    assert "smb://<CRED>@nas/share/가져오기.json" in warnings[0]
    assert [message for message, _ in kodi.log if "user:pw" in message] == []


# --- access check and records (export-format §4) -------------------------------------------------

RECORD_COLUMNS = (
    "identity_key, source_root, rel_path, media_type, added_at, file_mtime, taken_at, orientation,"
    " width, height, latitude, longitude, country, city, location_state"
)


def _source(make_source: SourceBuilder, *files: str, name: str | None = None) -> str:
    """Create a Source holding files whose content is never read.

    Args:
        make_source: The Source builder.
        *files: The files, ``/``-separated below the root.
        name: The Source (and folder) name.

    Returns:
        The root's identity key.
    """
    source = make_source({path: b"not read" for path in files}, name=name)
    return str(source.local_dir)


def _records(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """List every record with its stored values.

    Args:
        conn: A library connection.

    Returns:
        The rows of :data:`RECORD_COLUMNS`, by owning root and key.
    """
    rows = conn.execute(f"SELECT {RECORD_COLUMNS} FROM picture ORDER BY source_root, identity_key")
    return [tuple(row) for row in rows.fetchall()]


def _keys(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """List every record by owning root and key.

    Args:
        conn: A library connection.

    Returns:
        ``(source_root, identity_key)``, sorted.
    """
    rows = conn.execute("SELECT source_root, identity_key FROM picture ORDER BY 1, 2").fetchall()
    return [(str(root), str(key)) for root, key in rows]


def _counts(report: ImportReport) -> tuple[int, int, int, int]:
    """Give the four counts of the result dialog (export-format §4 "결과").

    Args:
        report: The report.

    Returns:
        N, M, K and L.
    """
    return (
        report.records_imported,
        report.albums_imported,
        report.records_skipped,
        report.albums_skipped,
    )


def _listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Note every folder Kodi is asked to list; the real fake answers.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The listed folders, in order.
    """
    folders: list[str] = []
    real = xbmc.executeJSONRPC

    def asking(jsonrpccommand: str) -> str:
        """Note the folder of a ``Files.GetDirectory`` request, then answer it.

        Args:
            jsonrpccommand: The request.

        Returns:
            The answer.
        """
        folders.append(json.loads(jsonrpccommand)["params"]["directory"])
        return real(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", asking)
    return folders


def test_new_records_are_added_with_the_values_of_the_file(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """New records keep the file's ``added_at`` and ``file_mtime`` and every other value.

    Catches: ``added_at`` set to now, ``file_mtime`` dropped (the next scan would read every file
    again), a value lost or converted on the way.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "2024/a.jpg", "clip.mp4")
    pictures = [
        _picture(
            f"{root}/2024/a.jpg",
            root,
            file_mtime="2024-05-03T03:00:00Z",
            taken_at="2024-05-03 11:58:21",
            orientation=6,
            width=4032,
            height=3024,
            latitude=37.5665,
            longitude=126.978,
            country="Korea, Republic of",
            city="서울",
        ),
        _picture(f"{root}/clip.mp4", root, added_at="2025-01-02 03:04:05", location_state=0),
    ]

    report = _imported(tmp_path, _document(pictures))

    assert _records(library_db) == [
        (f"{root}/2024/a.jpg", root, "2024/a.jpg", "image", "2026-11-01 10:00:00")
        + ("2024-05-03T03:00:00Z", "2024-05-03 11:58:21", 6, 4032, 3024)
        + (37.5665, 126.978, "Korea, Republic of", "서울", 2),
        (f"{root}/clip.mp4", root, "clip.mp4", "video", "2025-01-02 03:04:05")
        + (None, None, None, None, None, None, None, None, None, 0),
    ]
    assert (report.records_added, report.records_filled) == (2, 0)
    assert _counts(report) == (2, 0, 0, 0)


def test_new_records_keep_the_file_size_of_the_file_and_one_without_it_has_none(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``file_size`` is optional (T252): kept as given, 0 and past 4 GiB too; absent is unknown.

    Catches: the size dropped (the info window would show 0 B until the next scan), 0 taken for
    no value, a file written before the field existed refused.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "big.mp4", "empty.jpg", "old.jpg")
    pictures = [
        _picture(f"{root}/big.mp4", root, file_size=4_294_967_296),
        _picture(f"{root}/empty.jpg", root, file_size=0),
        _picture(f"{root}/old.jpg", root),
    ]

    report = _imported(tmp_path, _document(pictures))

    rows = library_db.execute("SELECT file_name, file_size FROM picture ORDER BY file_name")
    assert [tuple(row) for row in rows] == [
        ("big.mp4", 4_294_967_296),
        ("empty.jpg", 0),
        ("old.jpg", None),
    ]
    assert report.records_added == 3


def test_existing_record_takes_the_file_size_only_while_it_has_none(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """An empty ``file_size`` is filled from the file; a stored one wins (export-format §4).

    Catches: a stored size overwritten, or an empty one left empty.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "empty.jpg", "known.jpg")
    library_builder.add_records(
        library_db,
        record(f"{root}/empty.jpg", root),
        record(f"{root}/known.jpg", root, file_size=100),
    )
    pictures = [
        _picture(f"{root}/empty.jpg", root, file_size=2048),
        _picture(f"{root}/known.jpg", root, file_size=2048),
    ]

    report = _imported(tmp_path, _document(pictures))

    rows = library_db.execute("SELECT file_name, file_size FROM picture ORDER BY file_name")
    assert [tuple(row) for row in rows] == [("empty.jpg", 2048), ("known.jpg", 100)]
    assert (report.records_filled, report.records_unchanged) == (1, 1)


@pytest.mark.parametrize(
    ("stored", "filled", "expected"),
    [
        pytest.param(
            {"file_mtime": "2023-05-01T00:00:00Z"},
            {"taken_at": "2023-08-15 10:00:00"},
            "2023-08-15 10:00:00",
            id="taken_at",
        ),
        pytest.param(
            {}, {"file_mtime": "2023-05-01T00:00:00Z"}, "2023-05-01 00:00:00", id="file_mtime"
        ),
    ],
)
def test_filling_an_empty_date_field_recomputes_the_representative_date(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    stored: dict[str, str],
    filled: dict[str, str],
    expected: str,
) -> None:
    """A record whose empty ``taken_at`` or ``file_mtime`` is filled recomputes ``rep_date`` (T269).

    Before the import the date is the file time (2023-05-01, in UTC) or ``added_at``
    (2024-01-01); the filled value is valid against that ``added_at`` and earlier, so it wins.

    Catches: ``rep_date`` left at the value computed when the record was first written.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        stored: The record's values before the import.
        filled: The file's value for the record's empty field.
        expected: The representative date after the import.
    """
    root = _source(make_source, "a.jpg")
    library_builder.add_records(library_db, record(f"{root}/a.jpg", root, **stored))
    picture = _picture(f"{root}/a.jpg", root, **filled)

    report = _imported(tmp_path, _document([picture]))

    assert library_db.execute("SELECT rep_date FROM picture").fetchall() == [(expected,)]
    assert report.records_filled == 1


def test_korean_names_in_disk_spelling_are_found_and_stored_as_given(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A folder and file named in NFD on disk are found, and the record keeps that spelling.

    The key is NFC (an identity key); ``rel_path`` is the disk spelling the listing shows.

    Catches: comparing the listing with the key's spelling (NFC), or storing the key's spelling as
    ``rel_path`` (Kodi could not open the file).

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    disk = unicodedata.normalize("NFD", "가족/사진.jpg")
    root = _source(make_source, disk)
    picture = _picture(f"{root}/가족/사진.jpg", root, rel_path=disk)

    report = _imported(tmp_path, _document([picture]))

    assert report.records_added == 1
    stored = library_db.execute("SELECT identity_key, rel_path FROM picture").fetchone()
    assert tuple(stored) == (f"{root}/가족/사진.jpg", disk)


def test_records_of_a_root_that_is_no_current_source_are_skipped_and_the_root_named_once(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """Records of ``/old/P`` are skipped even if their files open; the root is named once.

    No Source is added: ``sources.xml`` is unchanged. The current Source's record is imported.

    Catches: importing records of a root that is not a Picture Source (clean would delete them),
    naming a root once per record, adding the Source.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg")
    old = tmp_path / "old"
    (old / "2024").mkdir(parents=True)
    (old / "2024" / "x.jpg").write_bytes(b"opens")
    sources_xml = (kodi.special["profile"] / "sources.xml").read_bytes()
    pictures = [
        _picture(f"{old}/2024/x.jpg", str(old)),
        _picture(f"{root}/a.jpg", root),
        _picture("/gone/y.jpg", "/gone"),
        _picture(f"{old}/z.jpg", str(old)),
    ]

    report = _imported(tmp_path, _document(pictures))

    assert _keys(library_db) == [(root, f"{root}/a.jpg")]
    assert report.records_no_source == 3
    assert report.missing_roots == (str(old), "/gone")
    assert _counts(report) == (1, 0, 3, 0)
    assert (kodi.special["profile"] / "sources.xml").read_bytes() == sources_xml


def test_records_whose_file_is_not_in_its_folder_are_skipped(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A file gone from its folder, a missing folder and a folder named like the file: skipped.

    Catches: importing a record without checking the listing, taking a subfolder for the file.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg", "dir.jpg/inside.jpg")
    pictures = [
        _picture(f"{root}/a.jpg", root),
        _picture(f"{root}/gone.jpg", root),
        _picture(f"{root}/nowhere/b.jpg", root),
        _picture(f"{root}/dir.jpg", root),
    ]

    report = _imported(tmp_path, _document(pictures))

    assert _keys(library_db) == [(root, f"{root}/a.jpg")]
    assert report.records_inaccessible == 3
    assert _counts(report) == (1, 0, 3, 0)


def test_root_that_cannot_be_opened_is_tried_once_and_its_records_skipped(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A disconnected Source's root is listed once; none of its folders is; its records skip.

    Catches: listing each folder of an unreachable Source (a slow network timeout each time).

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({"2024/a.jpg": b"x", "2024/b.jpg": b"x", "2025/c.jpg": b"x"})
    root = str(source.local_dir)
    kodi.disconnect(source.path)
    document = _document(
        [
            _picture(f"{root}/2024/a.jpg", root),
            _picture(f"{root}/2024/b.jpg", root),
            _picture(f"{root}/2025/c.jpg", root),
        ]
    )
    path = _write(tmp_path, document)
    listed = _listed(monkeypatch)

    plan = _load(path)

    assert listed == [source.path]
    assert plan is not None
    report = _import(plan)
    assert report is not None
    assert report.records_inaccessible == 3
    assert _keys(library_db) == []


def test_each_folder_is_listed_once_after_its_root_and_other_roots_are_not_listed(
    tmp_path: Path, make_source: SourceBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The root first, then each folder of the file's pictures once; never a missing root.

    Catches: listing a folder per picture, skipping the root check, listing a root that is not a
    current Source.

    Args:
        tmp_path: pytest's per-test directory.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source(
        {"top.jpg": b"x", "2024/a.jpg": b"x", "2024/b.jpg": b"x", "2025/c.jpg": b""}
    )
    root = str(source.local_dir)
    document = _document(
        [
            _picture(f"{root}/2024/a.jpg", root),
            _picture("/old/2024/a.jpg", "/old"),
            _picture(f"{root}/2025/c.jpg", root),
            _picture(f"{root}/2024/b.jpg", root),
            _picture(f"{root}/top.jpg", root),
        ]
    )
    path = _write(tmp_path, document)
    listed = _listed(monkeypatch)

    _load(path)

    assert listed == [source.path, f"{source.path}2024/", f"{source.path}2025/"]


def test_exclusion_rules_and_the_video_setting_do_not_apply(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    kodi: fakekodi.State,
) -> None:
    """Glob patterns, exclusion paths and "exclude video clips" leave the import alone.

    Catches: the scan's exclusion rules applied to the import (user decision 2026-12-03).

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "2024/a.jpg", "clip.mp4")
    kodi.settings["exclude_file_globs"] = "*.jpg"
    kodi.settings["exclude_path_globs"] = "2024"
    kodi.settings["scan_exclude_videos"] = True
    with db.transaction(library_db):
        exclusion_paths.add(library_db, f"{root}/clip.mp4", "file")
    pictures = [_picture(f"{root}/2024/a.jpg", root), _picture(f"{root}/clip.mp4", root)]

    report = _imported(tmp_path, _document(pictures))

    assert report.records_added == 2
    assert _keys(library_db) == [(root, f"{root}/2024/a.jpg"), (root, f"{root}/clip.mp4")]


def test_two_records_of_one_file_under_nested_sources_are_both_imported(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """The file's records of the outer and the inner Source are both added, each checked.

    Catches: a duplicate check by key alone, or one record standing for both.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    outer = _source(make_source, "P/a.jpg", name="M")
    inner = f"{outer}/P"
    _define_sources(kodi, f"{outer}/", f"{inner}/")
    pictures = [_picture(f"{inner}/a.jpg", outer), _picture(f"{inner}/a.jpg", inner)]

    report = _imported(tmp_path, _document(pictures))

    assert report.records_added == 2
    assert _keys(library_db) == [(outer, f"{inner}/a.jpg"), (inner, f"{inner}/a.jpg")]


def _define_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``special://profile/sources.xml`` with picture Sources at these paths, in order.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths as written, such as ``"/m/pics/"``.
    """
    entries = "".join(
        f'<source><name>s{n}</name><path pathversion="1">{path}</path></source>'
        for n, path in enumerate(paths)
    )
    text = f"<sources><pictures>{entries}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


def test_existing_record_keeps_its_id_and_values_and_gets_only_its_empty_fields(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The record with the same root and key keeps its ID, ``added_at`` and every value it has.

    Its empty fields take the file's values; it is counted as filled in, not added.

    Catches: overwriting the record (an upsert of the file's values), a new ID (album members
    would be lost), a filled-in record counted as unchanged or as new.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    (record_id,) = library_builder.add_records(
        library_db,
        record(f"{root}/a.jpg", root, file_mtime="2025-01-01T00:00:00Z", width=100, height=50),
    )
    picture = _picture(
        f"{root}/a.jpg",
        root,
        added_at="2026-11-01 10:00:00",
        file_mtime="2024-05-03T03:00:00Z",
        taken_at="2024-05-03 11:58:21",
        orientation=6,
        width=4032,
        height=3024,
    )

    report = _imported(tmp_path, _document([picture]))

    assert _records(library_db) == [
        (f"{root}/a.jpg", root, "a.jpg", "image", "2024-01-01 00:00:00")
        + ("2025-01-01T00:00:00Z", "2024-05-03 11:58:21", 6, 100, 50)
        + (None, None, None, None, 2)
    ]
    assert library_db.execute("SELECT id FROM picture").fetchone()[0] == record_id
    assert (report.records_added, report.records_filled, report.records_unchanged) == (0, 1, 0)
    assert _counts(report) == (1, 0, 0, 0)


def test_existing_record_with_nothing_to_fill_is_skipped_unchanged(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A record that has every value the file has stays as it is and counts as skipped.

    Catches: counting it as filled in, or rewriting it.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    library_builder.add_records(library_db, record(f"{root}/a.jpg", root, taken_at=NOW))
    before = list(library_db.iterdump())
    picture = _picture(f"{root}/a.jpg", root, taken_at="2024-05-03 11:58:21")

    report = _imported(tmp_path, _document([picture]))

    assert report.records_unchanged == 1
    assert _counts(report) == (0, 0, 1, 0)
    assert [line for line in library_db.iterdump() if "write_job" not in line] == [
        line for line in before if "write_job" not in line
    ]


def test_existing_record_whose_file_is_gone_is_not_filled(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """An inaccessible record is skipped before it is compared: its empty fields stay empty.

    Catches: filling records the access check refused.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "other.jpg")
    library_builder.add_records(library_db, record(f"{root}/a.jpg", root))
    picture = _picture(f"{root}/a.jpg", root, taken_at="2024-05-03 11:58:21")

    report = _imported(tmp_path, _document([picture]))

    assert report.records_inaccessible == 1
    assert library_db.execute("SELECT taken_at FROM picture").fetchone()[0] is None


def test_import_reads_no_picture_and_changes_no_file_or_folder(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No file of the Source is opened; its files and folders stay byte for byte.

    Catches: reading pictures for metadata (the import trusts the file), touching originals
    (FR-045, constitution I).

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({"2024/a.jpg": b"jpeg", "b.jpg": b"jpeg"})
    root = str(source.local_dir)
    before = _tree_state(source.local_dir)
    path = _write(
        tmp_path, _document([_picture(f"{root}/2024/a.jpg", root), _picture(f"{root}/b.jpg", root)])
    )
    opened: list[str] = []
    real = xbmcvfs.File.__init__

    def opening(self: xbmcvfs.File, filepath: str, mode: str | None = None) -> None:
        """Open a file, noting its path.

        Args:
            self: The file.
            filepath: The path.
            mode: The mode.
        """
        opened.append(filepath)
        real(self, filepath, mode)

    monkeypatch.setattr(xbmcvfs.File, "__init__", opening)

    report = _import(_load(path) or pytest.fail("rejected"))

    assert report is not None
    assert report.records_added == 2
    assert path in opened
    assert [opened_path for opened_path in opened if opened_path.startswith(root)] == []
    assert _tree_state(source.local_dir) == before


def _tree_state(root: Path) -> list[tuple[str, int, int]]:
    """Snapshot every file and folder below a directory: path, size, and modification time.

    Args:
        root: The directory.

    Returns:
        ``(relative path, size, mtime in ns)`` for every entry, sorted.
    """
    return sorted(
        (str(entry.relative_to(root)), entry.stat().st_size, entry.stat().st_mtime_ns)
        for entry in root.rglob("*")
    )


# --- location (export-format §4 "위치") ----------------------------------------------------------

PLACE = {"latitude": 37.5, "longitude": 127.25, "country": "Korea, Republic of", "city": "서울"}
SETTINGS = {"places": (True, True), "coordinates": (True, False), "off": (False, True)}


def _location(conn: sqlite3.Connection) -> tuple[object, ...]:
    """Read the location columns of the only record.

    Args:
        conn: A library connection.

    Returns:
        ``(latitude, longitude, country, city, location_state)``.
    """
    row = conn.execute("SELECT latitude, longitude, country, city, location_state FROM picture")
    return tuple(row.fetchone())


@pytest.mark.parametrize(
    ("setting", "state", "given", "stored"),
    [
        ("places", 2, PLACE, (37.5, 127.25, "Korea, Republic of", "서울", 2)),
        ("coordinates", 2, PLACE, (37.5, 127.25, None, None, 1)),
        ("off", 2, PLACE, (None, None, None, None, 0)),
        ("places", 1, PLACE, (37.5, 127.25, None, None, 1)),
        ("places", 0, PLACE, (None, None, None, None, 0)),
        ("coordinates", 0, PLACE, (None, None, None, None, 0)),
        ("places", 2, {"latitude": 37.5, "city": "서울"}, (None, None, None, "서울", 2)),
        (
            "places",
            2,
            {"latitude": 0, "longitude": 0.0, "country": "Ghana", "city": "Accra"},
            (None, None, "Ghana", "Accra", 2),
        ),
    ],
    ids=[
        "places-file2",
        "coordinates-file2",
        "off-file2",
        "places-file1",
        "places-file0",
        "coordinates-file0",
        "lone-latitude",
        "zero-zero",
    ],
)
def test_new_record_takes_the_lower_location_state_and_only_the_values_it_allows(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    kodi: fakekodi.State,
    setting: str,
    state: int,
    given: dict[str, object],
    stored: tuple[object, ...],
) -> None:
    """A new record's state is the lower of the file's and the settings'; values follow it.

    0 keeps no location, 1 the coordinates, 2 the coordinates and the place. The coordinates go
    in only as a pair, and (0, 0) is no value (data-model §5).

    Catches: the file's state stored as is (the next scan would not reprocess it), location kept
    with locations off, country and city kept with coordinates only, half a coordinate pair,
    (0, 0) stored as a position.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
        setting: The location settings, by :data:`SETTINGS` name.
        state: The file's ``location_state``.
        given: The file's location values.
        stored: The expected stored location columns.
    """
    kodi.settings["location_enabled"], kodi.settings["location_geocode"] = SETTINGS[setting]
    root = _source(make_source, "a.jpg")
    picture = _picture(f"{root}/a.jpg", root, location_state=state, **given)

    _imported(tmp_path, _document([picture]))

    assert _location(library_db) == stored


@pytest.mark.parametrize(
    ("setting", "state", "has", "stored", "filled"),
    [
        ("places", 2, {}, (37.5, 127.25, "Korea, Republic of", "서울", 2), True),
        ("coordinates", 2, {}, (37.5, 127.25, None, None, 2), True),
        ("places", 1, {}, (37.5, 127.25, None, None, 1), True),
        ("places", 0, {}, (None, None, None, None, 0), False),
        ("off", 2, {}, (None, None, None, None, 2), False),
        ("places", 2, {"latitude": 10.0}, (10.0, None, "Korea, Republic of", "서울", 2), True),
        ("places", 2, {"longitude": 20.0}, (None, 20.0, "Korea, Republic of", "서울", 2), True),
        (
            "places",
            2,
            {"latitude": 1.0, "longitude": 2.0, "country": "Japan"},
            (1.0, 2.0, "Japan", "서울", 2),
            True,
        ),
    ],
    ids=[
        "places-record2",
        "coordinates-record2",
        "places-record1",
        "places-record0",
        "off-record2",
        "half-pair-stays",
        "other-half-stays",
        "existing-values-win",
    ],
)
def test_existing_record_fills_only_the_empty_location_values_its_state_allows(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    kodi: fakekodi.State,
    setting: str,
    state: int,
    has: dict[str, object],
    stored: tuple[object, ...],
    filled: bool,
) -> None:
    """An existing record keeps its state and values; it fills what the lower state allows.

    The lower of the record's state and the settings' decides; the coordinates are filled only
    as a pair, both being empty.

    Catches: the record's state changed, values overwritten, location filled into a record
    processed without it or with locations off, a pair completed from half.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
        setting: The location settings, by :data:`SETTINGS` name.
        state: The record's ``location_state``.
        has: The record's stored location values.
        stored: The expected stored location columns.
        filled: Whether the record counts as filled in.
    """
    kodi.settings["location_enabled"], kodi.settings["location_geocode"] = SETTINGS[setting]
    root = _source(make_source, "a.jpg")
    library_builder.add_records(
        library_db, record(f"{root}/a.jpg", root, location_state=state, **has)
    )
    picture = _picture(f"{root}/a.jpg", root, **PLACE)

    report = _imported(tmp_path, _document([picture]))

    assert _location(library_db) == stored
    assert (report.records_filled, report.records_unchanged) == (int(filled), int(not filled))


# --- albums (export-format §4 conflict table) ----------------------------------------------------

ADDED = "2024-01-01 00:00:00"
EVERY = _condition("folder1", "not_empty", None)


def _existing_album(
    conn: sqlite3.Connection,
    public_id: str,
    name: str,
    album_type: str = "standard",
    members: Sequence[tuple[str, object]] = (),
    poster: int | None = None,
) -> int:
    """Insert a user album the library already has, with a chosen public ID.

    Args:
        conn: A library connection.
        public_id: The public ID.
        name: The name.
        album_type: ``standard`` or ``smart``.
        members: ``(column, value)`` per member in position order; the column is
            ``picture_id``, ``folder_path`` or ``member_album_id``.
        poster: The poster's record ID.

    Returns:
        The album's internal ID.
    """
    with db.transaction(conn):
        cursor = conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at,"
            " poster_picture_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (public_id, album_type, name, name.casefold(), ADDED, ADDED, poster),
        )
        album_id = int(cursor.lastrowid or 0)
        for position, (column, value) in enumerate(members, start=1):
            conn.execute(
                f"INSERT INTO album_member (album_id, position, {column}) VALUES (?, ?, ?)",
                (album_id, position, value),
            )
    return album_id


def _existing_smart(conn: sqlite3.Connection, public_id: str, name: str, query: JsonObject) -> int:
    """Insert a smart album the library already has.

    Args:
        conn: A library connection.
        public_id: The public ID.
        name: The name.
        query: Its definition, as in a file.

    Returns:
        The album's internal ID.
    """
    album_id = _existing_album(conn, public_id, name, "smart")
    with db.transaction(conn):
        smart_repo.save_smart(conn, album_id, SmartQuery.from_json(query))
    return album_id


def _user_albums(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """List the user albums.

    Args:
        conn: A library connection.

    Returns:
        ``(public_id, type, name, created_at, modified_at, poster record ID)``, by public ID.
    """
    rows = conn.execute(
        "SELECT public_id, type, name, created_at, modified_at, poster_picture_id FROM album"
        " WHERE type <> 'system' ORDER BY public_id"
    )
    return [tuple(row) for row in rows.fetchall()]


def _album(conn: sqlite3.Connection, public_id: str) -> tuple[object, ...]:
    """Read one user album as :func:`_user_albums` lists it.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        Its row.
    """
    (row,) = [album for album in _user_albums(conn) if album[0] == public_id]
    return row


def _member_refs(conn: sqlite3.Connection, public_id: str) -> list[tuple[str, object]]:
    """List a standard album's members by position.

    Args:
        conn: A library connection.
        public_id: The album.

    Returns:
        ``("picture", record ID)``, ``("folder", key)`` or ``("album", public ID)`` per member.
    """
    rows = conn.execute(
        "SELECT m.picture_id, m.folder_path, target.public_id FROM album_member AS m"
        " JOIN album AS holder ON holder.id = m.album_id"
        " LEFT JOIN album AS target ON target.id = m.member_album_id"
        " WHERE holder.public_id = ? ORDER BY m.position",
        (public_id,),
    )
    refs: list[tuple[str, object]] = []
    for picture_id, folder, album in rows.fetchall():
        if picture_id is not None:
            refs.append(("picture", picture_id))
        elif folder is not None:
            refs.append(("folder", folder))
        else:
            refs.append(("album", album))
    return refs


def _definition(conn: sqlite3.Connection, public_id: str) -> JsonObject | None:
    """Read a smart album's stored definition in file form.

    Args:
        conn: A library connection.
        public_id: The album.

    Returns:
        The definition, or ``None`` if it cannot be read.
    """
    (album_id,) = conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,)).fetchone()
    query = smart_repo.load_smart(conn, int(album_id))
    return None if query is None else query.to_json()


def _id(conn: sqlite3.Connection, source_root: str, key: str) -> int:
    """Give the ID of a record.

    Args:
        conn: A library connection.
        source_root: Its owning Source root.
        key: Its identity key.

    Returns:
        The ID.
    """
    row = conn.execute(
        "SELECT id FROM picture WHERE source_root = ? AND identity_key = ?", (source_root, key)
    ).fetchone()
    return int(row[0])


def test_new_albums_keep_their_times_and_members_in_order_with_forward_references(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """New albums keep the file's times; members keep their order, referring to later albums too.

    The standard album's album member is the smart album, which comes later in the file; the
    smart album's ``album`` condition refers to a third album, after both.

    Catches: ``created_at`` or ``modified_at`` set to now, members reordered, an album reference
    left out because its album comes later in the file.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "2024/a.jpg", "2024/b.jpg", "2023/c.jpg")
    pictures = [
        _picture(f"{root}/{rel}", root) for rel in ("2024/a.jpg", "2024/b.jpg", "2023/c.jpg")
    ]
    family = _standard(
        ID_A,
        "가족 여행",
        [("album", ID_B), ("picture", f"{root}/2024/b.jpg"), ("folder", f"{root}/2023")],
        created_at="2026-11-01 09:00:00",
        modified_at="2026-11-05 09:00:00",
    )
    query = _query(
        date=[_condition("rep_date", "after", "2024-01-01")],
        album=[_condition("album", "not_in", ID_C)],
    )
    year = _smart(ID_B, "2024년", query, created_at="2026-11-02 09:00:00")
    empty = _standard(ID_C, "빈 앨범", created_at="2026-11-03 09:00:00")

    report = _imported(tmp_path, _document(pictures, [family, year, empty]))

    assert _user_albums(library_db) == [
        (ID_B, "smart", "2024년", "2026-11-02 09:00:00", MODIFIED, None),
        (ID_A, "standard", "가족 여행", "2026-11-01 09:00:00", "2026-11-05 09:00:00", None),
        (ID_C, "standard", "빈 앨범", "2026-11-03 09:00:00", MODIFIED, None),
    ]
    assert _member_refs(library_db, ID_A) == [
        ("album", ID_B),
        ("picture", _id(library_db, root, f"{root}/2024/b.jpg")),
        ("folder", f"{root}/2023"),
    ]
    assert _definition(library_db, ID_B) == query
    assert (report.albums_added, report.members_left_out, report.conditions_left_out) == (3, 0, 0)
    assert _counts(report) == (3, 3, 0, 0)


def test_members_resolve_to_the_merged_library_and_unresolvable_ones_are_left_out(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Members point at the merged library's current-Source records, whatever the file skipped.

    - The file's record of ``a.jpg`` belongs to a root that is no Source; the library has the
      file under the current Source, so the member connects to that record.
    - ``b.jpg`` is only in the library under a root that is no Source: left out.
    - A folder whose only records belong to such a root: left out.
    - An album that neither the file nor the library has: left out.

    Catches: resolving members through the file's records, counting records of other Sources,
    keeping members that point at nothing.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    library_builder.add_records(
        library_db,
        record(f"{root}/a.jpg", root),
        record("/old/b.jpg", "/old"),
        record("/old/f/c.jpg", "/old"),
    )
    members = [
        ("picture", f"{root}/a.jpg"),
        ("picture", "/old/b.jpg"),
        ("folder", "/old/f"),
        ("album", ID_D),
    ]
    outer = str(Path(root).parent)  # a folder above the Source, which is no Source
    document = _document([_picture(f"{root}/a.jpg", outer)], [_standard(ID_A, "모음", members)])

    report = _imported(tmp_path, document)

    assert _member_refs(library_db, ID_A) == [("picture", _id(library_db, root, f"{root}/a.jpg"))]
    assert report.members_left_out == 3


def test_picture_member_and_poster_resolve_to_the_representative_record(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """With records of a file under the outer and the inner Source, members use the smallest ID.

    The library has the inner record already; the file brings both. The representative record
    (PRD §7.2) is the one with the smallest ID of a current Source: the inner one.

    Catches: resolving to the file's first record or to the newest one.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    outer = _source(make_source, "P/a.jpg", name="M")
    inner = f"{outer}/P"
    _define_sources(kodi, f"{outer}/", f"{inner}/")
    (inner_id,) = library_builder.add_records(library_db, record(f"{inner}/a.jpg", inner))
    key = f"{inner}/a.jpg"
    document = _document(
        [_picture(key, outer), _picture(key, inner)],
        [_standard(ID_A, "둘", [("picture", key)], poster=key)],
    )

    _imported(tmp_path, document)

    assert _member_refs(library_db, ID_A) == [("picture", inner_id)]
    assert _album(library_db, ID_A)[5] == inner_id


def test_existing_standard_album_keeps_its_name_and_order_and_gets_new_members_after(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The same public ID: the album keeps its name and members; the file's new ones follow.

    Members it already has (the same file, folder or album) are not added twice; it is changed
    now.

    Catches: renaming or reordering the album, duplicates, the change not counted, the file's
    ``modified_at`` taken for an existing album.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg", "b.jpg", "f/c.jpg")
    a_id, b_id, _ = library_builder.add_records(
        library_db,
        record(f"{root}/a.jpg", root),
        record(f"{root}/b.jpg", root),
        record(f"{root}/f/c.jpg", root),
    )
    other = _existing_album(library_db, ID_B, "다른 앨범", members=[("picture_id", a_id)])
    _existing_album(
        library_db, ID_A, "원래 이름", members=[("picture_id", b_id), ("member_album_id", other)]
    )
    members = [
        ("picture", f"{root}/a.jpg"),
        ("album", ID_B),
        ("folder", f"{root}/f"),
        ("picture", f"{root}/b.jpg"),
    ]

    report = _imported(tmp_path, _document([], [_standard(ID_A, "다른 이름", members)]))

    assert _member_refs(library_db, ID_A) == [
        ("picture", b_id),
        ("album", ID_B),
        ("picture", a_id),
        ("folder", f"{root}/f"),
    ]
    assert _album(library_db, ID_A)[2:5] == ("원래 이름", ADDED, NOW)
    assert (report.albums_changed, report.albums_added) == (1, 0)
    assert _counts(report) == (0, 1, 0, 0)


def test_existing_standard_album_with_nothing_new_is_skipped_unchanged(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Nothing to add: the album keeps its ``modified_at`` and counts as skipped.

    Catches: changing the time when nothing was added, counting it as imported.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    (a_id,) = library_builder.add_records(library_db, record(f"{root}/a.jpg", root))
    _existing_album(library_db, ID_A, "앨범", members=[("picture_id", a_id)], poster=a_id)
    file_album = _standard(ID_A, "앨범", [("picture", f"{root}/a.jpg")], poster=f"{root}/a.jpg")

    report = _imported(tmp_path, _document([], [file_album]))

    assert _album(library_db, ID_A)[4] == ADDED
    assert report.albums_unchanged == 1
    assert _counts(report) == (0, 0, 0, 1)


def test_existing_poster_stays_and_a_missing_one_is_taken_from_the_file(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The file's poster applies only to an album without one; applying it is a change.

    Catches: overwriting the user's poster, or not counting a poster as something added.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg", "b.jpg")
    a_id, b_id = library_builder.add_records(
        library_db, record(f"{root}/a.jpg", root), record(f"{root}/b.jpg", root)
    )
    both = [("picture_id", a_id), ("picture_id", b_id)]
    _existing_album(library_db, ID_A, "있음", members=both, poster=a_id)
    _existing_album(library_db, ID_B, "없음", members=both)
    refs = [("picture", f"{root}/a.jpg"), ("picture", f"{root}/b.jpg")]
    albums = [
        _standard(ID_A, "있음", refs, poster=f"{root}/b.jpg"),
        _standard(ID_B, "없음", refs, poster=f"{root}/b.jpg"),
    ]

    report = _imported(tmp_path, _document([], albums))

    assert _album(library_db, ID_A)[4:] == (ADDED, a_id)
    assert _album(library_db, ID_B)[4:] == (NOW, b_id)
    assert (report.albums_changed, report.albums_unchanged) == (1, 1)


def test_existing_smart_album_keeps_its_definition_and_is_reported_skipped(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The same public ID as a smart album: its definition, name and poster stay.

    Catches: overwriting or merging the definition.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    library_builder.add_records(library_db, record(f"{root}/a.jpg", root))
    kept = _query(folder=[EVERY])
    _existing_smart(library_db, ID_A, "원래", kept)
    before = _user_albums(library_db)
    file_album = _smart(
        ID_A, "새", _query(date=[_condition("taken", "empty", None)]), poster=f"{root}/a.jpg"
    )

    report = _imported(tmp_path, _document([], [file_album]))

    assert _definition(library_db, ID_A) == kept
    assert _user_albums(library_db) == before
    assert report.albums_smart_kept == 1
    assert _counts(report) == (0, 0, 0, 1)


@pytest.mark.parametrize(("existing", "imported"), [("standard", "smart"), ("smart", "standard")])
def test_album_whose_public_id_has_another_type_here_is_skipped(
    tmp_path: Path, library_db: sqlite3.Connection, existing: str, imported: str
) -> None:
    """The library's album of the other type wins; the file's is skipped and reported.

    Catches: replacing the album or changing its type.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        existing: The library album's type.
        imported: The file album's type.
    """
    if existing == "smart":
        _existing_smart(library_db, ID_A, "원래", _query(folder=[EVERY]))
    else:
        _existing_album(library_db, ID_A, "원래")
    before = list(library_db.iterdump())
    file_album = (
        _smart(ID_A, "새", _query(folder=[EVERY])) if imported == "smart" else _standard(ID_A, "새")
    )

    report = _imported(tmp_path, _document([], [file_album]))

    assert [line for line in library_db.iterdump() if "write_job" not in line] == [
        line for line in before if "write_job" not in line
    ]
    assert report.albums_other_type == 1
    assert _counts(report) == (0, 0, 0, 1)


def test_new_album_with_a_name_in_use_gets_the_next_free_number(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """Names compare NFC and case-folded; `` (2)``, `` (3)`` follow, cut to width 40.

    The library has ``Trip`` and ``Trip (2)``; the file brings ``trip``, ``TRIP``, a 40-wide name
    the library has, and a new name.

    Catches: a case-sensitive comparison, reusing a taken number, a name wider than 40, renaming
    an album whose name is free, a rename not reported.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    wide = "가" * 20
    _existing_album(library_db, ID_D, "Trip")
    _existing_album(library_db, "d4d5e6f7-0a1b-4c2d-8e3f-a1b2c3d4e5f6", "Trip (2)")
    _existing_album(library_db, "e4d5e6f7-0a1b-4c2d-8e3f-a1b2c3d4e5f6", wide)
    albums = [
        _standard(ID_A, "trip"),
        _standard(ID_B, "TRIP"),
        _standard(ID_C, wide),
        _standard("f4d5e6f7-0a1b-4c2d-8e3f-a1b2c3d4e5f6", "새 이름"),
    ]

    report = _imported(tmp_path, _document([], albums))

    names = {row[0]: row[2] for row in _user_albums(library_db)}
    assert [names[ID_A], names[ID_B], names[ID_C]] == ["trip (3)", "TRIP (4)", "가" * 18 + " (2)"]
    assert names["f4d5e6f7-0a1b-4c2d-8e3f-a1b2c3d4e5f6"] == "새 이름"
    assert report.renamed == (
        ("trip", "trip (3)"),
        ("TRIP", "TRIP (4)"),
        (wide, "가" * 18 + " (2)"),
    )


def test_member_or_condition_closing_a_cycle_is_left_out_in_file_order(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """Edges are added in file order on the merged graph; the one that closes a cycle is skipped.

    - A (first) has member B; B has member A: B's member A is left out.
    - C is a smart album with condition ``in`` D; D (later) has member C: D's member is left out.
    - The library's X has member Y; the file's Y (the same public ID) adds member X: left out.

    Catches: judging each album alone (the cycle through the library), skipping the earlier
    edge instead of the later, keeping both.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    id_x, id_y = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
    y = _existing_album(library_db, id_y, "Y")
    _existing_album(library_db, id_x, "X", members=[("member_album_id", y)])
    albums = [
        _standard(ID_A, "A", [("album", ID_B)]),
        _standard(ID_B, "B", [("album", ID_A)]),
        _smart(ID_C, "C", _query(album=[_condition("album", "in", ID_D)])),
        _standard(ID_D, "D", [("album", ID_C)]),
        _standard(id_y, "Y", [("album", id_x)]),
    ]

    report = _imported(tmp_path, _document([], albums))

    assert _member_refs(library_db, ID_A) == [("album", ID_B)]
    assert _member_refs(library_db, ID_B) == []
    assert _definition(library_db, ID_C) == _query(album=[_condition("album", "in", ID_D)])
    assert _member_refs(library_db, ID_D) == []
    assert _member_refs(library_db, id_y) == []
    assert report.members_left_out == 3
    assert report.albums_with_left_out == 3  # B, D and the library's Y
    assert report.albums_unchanged == 1


def test_album_condition_on_a_missing_album_is_left_out_and_the_parentheses_tidied(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """``(date OR place AND album)`` without its album condition becomes ``date OR place``.

    The album category empties, so its closing bracket goes, then the opening one has no partner
    (data-model §6.3).

    Catches: storing unmatched brackets (the definition would not load), keeping the condition.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    shapes = {"date": ("and", 1, 0), "place": ("or", 0, 0), "album": ("and", 0, 1)}
    query = _query(
        shapes,
        date=[_condition("taken", "after", "2024-01-01")],
        place=[_condition("city", "eq", "서울")],
        album=[_condition("album", "in", ID_D)],
    )

    report = _imported(tmp_path, _document([], [_smart(ID_A, "S", query)]))

    assert _definition(library_db, ID_A) == _query(
        {"place": ("or", 0, 0)},
        date=[_condition("taken", "after", "2024-01-01")],
        place=[_condition("city", "eq", "서울")],
    )
    assert report.conditions_left_out == 1


def test_poster_is_set_only_if_the_merged_album_reaches_it(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A poster is kept only if it is in its album's result once every album is merged.

    - A reaches ``a.jpg`` only through B, which comes later in the file: kept.
    - C does not reach ``b.jpg``: left out.
    - Smart D's result has ``a.jpg``: kept; smart E's result has not: left out.

    Catches: judging posters before later albums are merged, a poster outside its album.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg", "b.jpg")
    pictures = [_picture(f"{root}/a.jpg", root), _picture(f"{root}/b.jpg", root)]
    id_e = "e4d5e6f7-0a1b-4c2d-8e3f-a1b2c3d4e5f6"
    albums = [
        _standard(ID_A, "A", [("album", ID_B)], poster=f"{root}/a.jpg"),
        _standard(ID_B, "B", [("picture", f"{root}/a.jpg")]),
        _standard(ID_C, "C", [("picture", f"{root}/a.jpg")], poster=f"{root}/b.jpg"),
        _smart(
            ID_D,
            "D",
            _query(folder=[_condition("last_folder", "not_empty", None)]),
            f"{root}/a.jpg",
        ),
        _smart(id_e, "E", _query(date=[_condition("taken", "not_empty", None)]), f"{root}/a.jpg"),
    ]

    report = _imported(tmp_path, _document(pictures, albums))

    a_id = _id(library_db, root, f"{root}/a.jpg")
    posters = {row[0]: row[5] for row in _user_albums(library_db)}
    assert posters == {ID_A: a_id, ID_B: None, ID_C: None, ID_D: a_id, id_e: None}
    assert report.posters_left_out == 2


def test_albums_losing_members_or_conditions_are_counted_once_each(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The preview counts albums that lose something, not the members and conditions lost.

    - Standard M loses three members (two pictures, one album): one album.
    - Smart S loses only its ``album`` condition: one album.
    - Standard P loses only its poster (outside its result): not counted.
    - Standard K loses nothing.
    - The library's smart album T is kept, so the file's T, whose condition points at nothing,
      loses nothing: skipped albums are not counted.

    Catches: counting members and conditions instead of albums, leaving out albums that lose
    only a condition, counting a poster or a skipped album.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg", "b.jpg")
    id_k, id_p = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
    id_t = "33333333-3333-4333-8333-333333333333"
    _existing_smart(library_db, id_t, "T", _query(folder=[EVERY]))
    pictures = [_picture(f"{root}/a.jpg", root), _picture(f"{root}/b.jpg", root)]
    missing = [("picture", "/old/x.jpg"), ("picture", "/old/y.jpg"), ("album", ID_D)]
    with_condition = _query(folder=[EVERY], album=[_condition("album", "in", ID_D)])
    albums = [
        _standard(ID_A, "M", [("picture", f"{root}/a.jpg"), *missing]),
        _smart(ID_B, "S", with_condition),
        _standard(id_p, "P", [("picture", f"{root}/a.jpg")], poster=f"{root}/b.jpg"),
        _standard(id_k, "K", [("picture", f"{root}/b.jpg")]),
        _smart(id_t, "T", with_condition),
    ]

    report = _imported(tmp_path, _document(pictures, albums))

    assert (report.members_left_out, report.conditions_left_out) == (3, 1)
    assert (report.posters_left_out, report.albums_smart_kept) == (1, 1)
    assert report.albums_with_left_out == 2


def test_system_album_rows_are_ignored_and_counted_as_skipped(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """``system.*`` rows change nothing (the installed definitions win) and count in L.

    Catches: importing a system row, or leaving it out of the skipped albums.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    before = library_db.execute("SELECT * FROM album WHERE type = 'system' ORDER BY id").fetchall()
    albums = [
        {"public_id": "system.all-pictures", "type": "standard", "name": "가로챔", "members": []},
        _standard(ID_A, "사용자"),
        {"public_id": "system.random"},
    ]

    report = _imported(tmp_path, _document([], albums))

    after = library_db.execute("SELECT * FROM album WHERE type = 'system' ORDER BY id").fetchall()
    assert after == before
    assert report.albums_system == 2
    assert _counts(report) == (0, 1, 0, 2)


def test_new_albums_left_empty_are_created_named_and_not_deleted(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """Albums whose members, or conditions but the media type, all went are created and named.

    "Delete empty albums automatically" is on: the import runs no cascade, so they stay, and so
    does an empty album the library had. New albums with members are not named.

    "앞" ("ahead") holds only "사진 있음" ("with pictures"), which comes later in the file: it is
    judged once that is placed.

    Catches: deleting empty albums on import, naming albums that have members or existed,
    counting the media type as a condition.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    kodi.settings["delete_empty_albums"] = True
    root = _source(make_source, "a.jpg")
    _existing_album(library_db, ID_D, "원래 빈 앨범")
    ahead = "e4d5e6f7-0a1b-4c2d-8e3f-a1b2c3d4e5f6"
    nowhere = "5b6c7d8e-9f0a-4b1c-8d2e-3f4a5b6c7d8e"  # no album has it
    media = [_condition("media_type", "is", "image")]
    albums = [
        _standard(ahead, "앞", [("album", ID_B)]),
        _standard(ID_A, "빈 표준", [("picture", "/old/x.jpg")]),
        _standard(ID_B, "사진 있음", [("picture", f"{root}/a.jpg")]),
        _smart(ID_C, "빈 스마트", _query(media=media, album=[_condition("album", "in", nowhere)])),
    ]

    report = _imported(tmp_path, _document([_picture(f"{root}/a.jpg", root)], albums))

    assert [row[0] for row in _user_albums(library_db)] == [ID_B, ID_A, ID_C, ID_D, ahead]
    assert report.empty_albums == ("빈 표준", "빈 스마트")


def test_new_albums_with_members_or_conditions_but_no_result_are_not_named(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A member or a condition makes an album not empty, whatever its result (PRD §7.5, T258).

    "결과 없는 표준" ("standard without result") holds only the library's album without members;
    "결과 없는 스마트" ("smart without result") has a condition no record meets.

    Catches: naming the new albums by their result count.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    _existing_album(library_db, ID_D, "원래 빈 앨범")
    albums = [
        _standard(ID_A, "결과 없는 표준", [("album", ID_D)]),
        _smart(ID_C, "결과 없는 스마트", _query(date=[_condition("taken", "not_empty", None)])),
    ]

    report = _imported(tmp_path, _document([_picture(f"{root}/a.jpg", root)], albums))

    assert [row[0] for row in _user_albums(library_db)] == [ID_A, ID_C, ID_D]
    assert report.empty_albums == ()


# --- preview, backup, one transaction (export-format §4, research R16) ---------------------------

BACKUP = "MyPictures-20231114-221320-import.db"


def _backups(kodi: fakekodi.State) -> Path:
    """Give the folder the library's backups go to.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``addon_data/script.picturelib/backups``.
    """
    return kodi.special["profile"] / "addon_data" / "script.picturelib" / "backups"


def _content(conn: sqlite3.Connection) -> list[str]:
    """Dump the library without the write job queue, to compare its content.

    Args:
        conn: A library connection.

    Returns:
        The statements that rebuild it, except those of ``write_job``.
    """
    return [line for line in conn.iterdump() if "write_job" not in line]


def _jobs(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List the write jobs.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    return [tuple(row) for row in conn.execute("SELECT kind, status FROM write_job ORDER BY id")]


def _mixed(root: str) -> JsonObject:
    """Build a file with a record to add, one of a missing root, and an album left empty.

    Args:
        root: The current Source's root.

    Returns:
        The file.
    """
    pictures = [_picture(f"{root}/a.jpg", root), _picture("/old/P/b.jpg", "/old/P")]
    albums = [_standard(ID_A, "빈 앨범", [("picture", "/old/P/b.jpg")]), {"public_id": "system.x"}]
    return _document(pictures, albums)


def test_preview_reports_what_the_import_then_does_and_changes_nothing(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """The preview's report is the import's; the preview leaves the library, backups and log alone.

    Catches: a preview that commits, backs up or logs the import as run; a preview computed
    another way than the merge (its counts would drift from what happens).

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg")
    plan = _plan(tmp_path, _mixed(root))
    before = _content(library_db)

    previewed = _preview(plan)

    assert previewed is not None
    assert _content(library_db) == before
    assert not _backups(kodi).exists()
    assert [message for message, level in kodi.log if level == xbmc.LOGINFO] == []
    assert _import(plan) == previewed
    assert _counts(previewed) == (1, 1, 1, 1)
    assert (previewed.missing_roots, previewed.empty_albums) == (("/old/P",), ("빈 앨범",))


def test_import_backs_up_the_library_as_it_was_before_merging(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """One backup named for the import holds the library without the imported records.

    Catches: no backup, a backup taken after the merge (it would not restore the old library).

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg", "b.jpg")
    library_builder.add_records(library_db, record(f"{root}/a.jpg", root))

    _imported(tmp_path, _document([_picture(f"{root}/b.jpg", root)]))

    assert sorted(path.name for path in _backups(kodi).iterdir()) == [BACKUP]
    backup = sqlite3.connect(str(_backups(kodi) / BACKUP))
    try:
        assert _keys(backup) == [(root, f"{root}/a.jpg")]
    finally:
        backup.close()
    assert _keys(library_db) == [(root, f"{root}/a.jpg"), (root, f"{root}/b.jpg")]


def test_failed_backup_merges_nothing_and_fails_the_job(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """If the backup cannot be written, nothing is merged and the job fails (research R16).

    The backup folder's name is taken by a file, so it cannot be created.

    Catches: merging without a backup.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg")
    _backups(kodi).write_text("not a folder", encoding="utf-8")
    plan = _plan(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))

    report = _import(plan)

    assert report is None
    assert _keys(library_db) == []
    assert _jobs(library_db)[-1] == ("import", "failed")


def test_failure_halfway_rolls_the_whole_merge_back_and_keeps_the_backup(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An error after the records were merged, at the smart album, undoes the records too.

    Catches: committing records before the albums, or per entry.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    root = _source(make_source, "a.jpg")
    document = _document(
        [_picture(f"{root}/a.jpg", root)],
        [_standard(ID_A, "표준"), _smart(ID_B, "스마트", _query(folder=[EVERY]))],
    )
    plan = _plan(tmp_path, document)
    before = _content(library_db)

    def failing(conn: sqlite3.Connection, album_id: int, query: SmartQuery) -> None:
        """Fail as a full disk would.

        Args:
            conn: The connection.
            album_id: The album.
            query: The definition.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(smart_repo, "save_smart", failing)

    report = _import(plan)

    assert report is None
    assert _content(library_db) == before
    assert _jobs(library_db)[-1] == ("import", "failed")
    assert sorted(path.name for path in _backups(kodi).iterdir()) == [BACKUP]


def test_job_end_status_commits_with_the_merge(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The merge and ``succeeded`` commit together (research R3), whatever fails after them.

    Catches: ending the job after the merge's transaction, so a failure in between would mark
    a merged import failed.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    plan = _plan(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))

    def job(running: writer.WriteJob) -> None:
        """Import, then fail.

        Args:
            running: The running job.

        Raises:
            RuntimeError: After the import.
        """
        with ui.progress() as shown:
            importer.apply_import(running, plan, shown)
        raise RuntimeError("dialog gone")

    writer.run_write_job("import", 30503, job)

    assert _keys(library_db) == [(root, f"{root}/a.jpg")]
    assert _jobs(library_db)[-1] == ("import", "succeeded")


# --- progress and cancel (research R15) ----------------------------------------------------------


def _updates(kodi: fakekodi.State, index: int = 0) -> list[tuple[int | None, str]]:
    """Give what one progress dialog showed.

    Args:
        kodi: The fake Kodi state.
        index: Which dialog, in creation order.

    Returns:
        ``(percent, message)`` per update.
    """
    return [(update.percent, update.message) for update in kodi.progress[index].updates]


def test_checking_shows_the_format_stage_without_a_bar_then_counts_folders(
    tmp_path: Path, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """The format check hides the bar; the access check counts the folders checked of all.

    Only folders of current Sources count: ``/old`` is not listed, so it is not in the total.

    Catches: a format stage with a bar, counting records or files, a total the bar never reaches.

    Args:
        tmp_path: pytest's per-test directory.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "2024/a.jpg", "2024/b.jpg", "2025/c.jpg", name="사진")
    document = _document(
        [
            _picture(f"{root}/2024/a.jpg", root),
            _picture(f"{root}/2024/b.jpg", root),
            _picture("/old/x.jpg", "/old"),
            _picture(f"{root}/2025/c.jpg", root),
        ]
    )

    _load(_write(tmp_path, document))

    assert _updates(kodi) == [
        (None, "Checking the file\n0"),
        (0, "Checking access\n0 / 2 folders"),
        (50, "Checking access\n1 / 2 folders - 2024"),
        (100, "Checking access\n2 / 2 folders - 2025"),
    ]


def test_merging_counts_the_pictures_and_album_rows_of_the_file(
    tmp_path: Path, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """The merge counts every picture and album row of the file, skipped ones and ``system.*`` too.

    Catches: a total of the imported entries only (the bar would stop short or overrun).

    Args:
        tmp_path: pytest's per-test directory.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg")
    plan = _plan(tmp_path, _mixed(root))

    _import(plan)

    assert _updates(kodi, 1) == [
        (0, "Merging\n0 / 4"),
        (25, "Merging\n1 / 4"),
        (50, "Merging\n2 / 4"),
        (75, "Merging\n3 / 4"),
        (100, "Merging\n4 / 4"),
    ]


@pytest.mark.parametrize(
    "cancel_after",
    ["Checking the file\n0", "Checking access\n0 / 2 folders"],
    ids=["format-check", "access-check"],
)
def test_cancel_while_checking_returns_none_and_lists_no_further_folder(
    tmp_path: Path,
    make_source: SourceBuilder,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    cancel_after: str,
) -> None:
    """Cancel in the format or access check stops before the next folder; nothing is written.

    Catches: no cancel check before the access check or per folder.

    Args:
        tmp_path: pytest's per-test directory.
        make_source: The Source builder.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        cancel_after: The last text shown before the user cancels.
    """
    source = make_source({"2024/a.jpg": b"x", "2025/b.jpg": b"x"})
    root = str(source.local_dir)
    path = _write(
        tmp_path,
        _document([_picture(f"{root}/2024/a.jpg", root), _picture(f"{root}/2025/b.jpg", root)]),
    )
    listed = _listed(monkeypatch)
    kodi.cancel_progress_when = lambda updates: updates[-1].message == cancel_after

    plan = _load(path)

    assert plan is None
    assert listed == []
    assert _updates(kodi)[-1][1] == cancel_after


def test_cancel_while_merging_rolls_back_and_keeps_the_backup(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """Cancel in the merge, after a record was merged, undoes it all; the backup stays.

    Catches: committing what was merged before the cancel, deleting the backup.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg", "b.jpg")
    plan = _plan(
        tmp_path,
        _document([_picture(f"{root}/a.jpg", root), _picture(f"{root}/b.jpg", root)]),
    )
    before = _content(library_db)
    kodi.cancel_progress_when = lambda updates: updates[-1].message == "Merging\n1 / 2"

    report = _import(plan)

    assert report is None
    assert _content(library_db) == before
    assert sorted(path.name for path in _backups(kodi).iterdir()) == [BACKUP]


def test_cancel_while_previewing_returns_none_and_changes_nothing(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """Cancel in the preview's merge gives no report.

    Catches: a preview that ignores cancel or returns a partial report.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg")
    plan = _plan(tmp_path, _mixed(root))
    before = _content(library_db)
    kodi.cancel_progress_when = lambda updates: updates[-1].message == "Merging\n2 / 4"

    assert _preview(plan) is None
    assert _content(library_db) == before


# --- log (export-format §4 "결과") ---------------------------------------------------------------


def test_import_logs_that_it_ran_with_skips_by_reason_roots_and_empty_albums(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder, kodi: fakekodi.State
) -> None:
    """The log names the run, every skip reason's count, the roots to register, the empty albums.

    Catches: a silent import (the result dialog points the user at the log for the skips).

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    root = _source(make_source, "a.jpg")
    _imported(tmp_path, _mixed(root))

    logged = "\n".join(message for message, level in kodi.log if level == xbmc.LOGINFO)
    assert "import: ran" in logged
    assert "/old/P" in logged
    assert "빈 앨범" in logged
    for reason in ("no current source 1", "inaccessible 0", "unchanged 0", "system 1"):
        assert reason in logged


def test_a_thousand_records_of_one_folder_need_one_listing(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A large folder is listed once for all its records, which are all added.

    Catches: a listing or a lookup per record, which a network Source would make very slow.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    files = [f"사진{number:04d}.jpg" for number in range(1000)]
    source = make_source({name: b"" for name in files})
    root = str(source.local_dir)
    path = _write(tmp_path, _document([_picture(f"{root}/{name}", root) for name in files]))
    listed = _listed(monkeypatch)

    report = _import(_load(path) or pytest.fail("rejected"))

    assert listed == [source.path]
    assert report is not None
    assert report.records_added == 1000
    assert library_db.execute("SELECT count(*) FROM picture").fetchone()[0] == 1000


def test_album_name_with_quotes_and_emoji_is_stored_as_written(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """A name with SQL and quote characters and an emoji is a name like any other.

    Catches: building SQL from the name, or mangling characters outside the BMP.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    name = '\'; DROP TABLE album; -- "😀"'

    _imported(tmp_path, _document([], [_standard(ID_A, name)]))

    assert _album(library_db, ID_A)[2] == name


def test_imported_album_name_takes_part_in_name_uniqueness(
    tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """An imported album's name blocks the same name, case-folded, in a later save.

    Catches: an album row written without its comparison key (``name_key``), so two albums
    could end up with names that compare equal.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
    """
    _imported(tmp_path, _document([], [_standard(ID_A, "Trip")]))
    # The save refuses an album without members first (T259), so the new album has one.
    stray = library_builder.add(library_db, record("/m/Q/q.jpg", "/m/Q"))["/m/Q/q.jpg"]

    with pytest.raises(library_albums.DuplicateNameError):
        library_albums.save_standard(library_db, None, "TRIP", None, [Picture(stray, "/m/Q/q.jpg")])


def test_zero_zero_coordinates_do_not_fill_an_existing_record(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """(0, 0) in the file is no position (data-model §5): an empty record gets only the place.

    Catches: filling a record's empty coordinates with (0, 0), a point in the Gulf of Guinea.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    library_builder.add_records(library_db, record(f"{root}/a.jpg", root))
    picture = _picture(
        f"{root}/a.jpg", root, latitude=0.0, longitude=0, country="Ghana", city="Accra"
    )

    report = _imported(tmp_path, _document([picture]))

    assert _location(library_db) == (None, None, "Ghana", "Accra", 2)
    assert report.records_filled == 1


def test_member_pointing_at_a_system_album_is_accepted_and_left_out(
    tmp_path: Path, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A ``system.*`` album member passes the format check and is skipped as a missing album.

    export-format §3 asks a UUID only of IDs not starting with ``system.``; the merge skips a
    member pointing at no user album (§4).

    Catches: rejecting the whole file over one member, or making a system album a member.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(make_source, "a.jpg")
    members = [("album", "system.all-pictures"), ("picture", f"{root}/a.jpg")]
    document = _document([_picture(f"{root}/a.jpg", root)], [_standard(ID_A, "모음", members)])

    report = _imported(tmp_path, document)

    assert _member_refs(library_db, ID_A) == [("picture", _id(library_db, root, f"{root}/a.jpg"))]
    assert report.members_left_out == 1


def _commit_meanwhile(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Let another interpreter try to queue a job right after the merge's first record read.

    The other connection waits for the write lock at most 50 ms. If it gets the lock it commits
    a queued job, so the merge's deferred transaction would hold a stale snapshot.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        ``"committed"`` or ``"busy"``, once the other writer has tried.
    """
    tried: list[str] = []
    real = pictures.get_record

    def reading(
        conn: sqlite3.Connection, source_root: str, identity_key: str
    ) -> pictures.PictureRecord | None:
        """Read a record; after the first read, another connection tries to write.

        Args:
            conn: The merge's connection.
            source_root: The record's owning root.
            identity_key: Its key.

        Returns:
            The record, as read.
        """
        found = real(conn, source_root, identity_key)
        if not tried:
            other = db.open_library()
            try:
                db.set_busy_timeout(other, 0.05)
                with db.transaction(other, immediate=True):
                    jobs.enqueue(other, "scan", "다른 작업", "other-session")
                tried.append("committed")
            except db.DatabaseBusyError:
                tried.append("busy")
            finally:
                other.close()
        return found

    monkeypatch.setattr(pictures, "get_record", reading)
    return tried


@pytest.mark.parametrize("run", [_preview, _import], ids=["preview", "apply"])
def test_merge_holds_the_write_lock_from_its_start(
    tmp_path: Path,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
    run: Callable[[ImportPlan], ImportReport | None],
) -> None:
    """A write by another interpreter between the merge's first read and first write waits.

    The first record is in the library unchanged (a read, no write); the second is new. Were the
    merge's transaction deferred, the other connection would commit in between and the merge's
    first write would fail at once ("database is locked", a stale snapshot).

    Catches: a merge transaction that takes the write lock only at its first write.

    Args:
        tmp_path: pytest's per-test directory.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
        run: The preview or the import, each in its own ``import`` job.
    """
    root = _source(make_source, "a.jpg", "b.jpg")
    library_builder.add_records(library_db, record(f"{root}/a.jpg", root, added_at=ADDED))
    unchanged = _picture(f"{root}/a.jpg", root, added_at=ADDED)
    plan = _plan(tmp_path, _document([unchanged, _picture(f"{root}/b.jpg", root)]))
    tried = _commit_meanwhile(monkeypatch)

    report = run(plan)

    assert report is not None
    assert (report.records_unchanged, report.records_added) == (1, 1)
    assert _jobs(library_db)[-1] == ("import", "succeeded")
    assert tried == ["busy"]
