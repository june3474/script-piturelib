"""Tests for the final-stage validity check of picture lists (tasks T067, AC 8, FR-032).

Rules come from PRD §7.10, contracts/external-lookup.md §1 and research R5, R6:

- Rows are grouped by folder; each folder is listed with one ``Files.GetDirectory`` per call, at
  its access path built now from the row's own current Source root (credentials included) and the
  stored relative path. A file below nested Sources has a row per owning Source, each checked
  through its own root. Nothing is remembered between calls.
- A row is kept when its file name, in disk spelling, is a file of that listing. Rows of an
  unreachable folder, of a disconnected Source, or of a Source root no longer defined are left out
  without an error, and the library is not changed.
- Order is kept; ``offset`` and ``limit`` count kept rows only, and no further folder is listed
  once ``offset + limit`` rows are known.
- SMB rows (decided 2026-12-04) are first asked per file with ``xbmcvfs.exists`` at their access
  path while their folder is not listed; only a file not found lists its folder, which then
  judges that folder's rows. Rows of other Sources are never asked per file.

Every expected value is a hand-written literal or a path of a fixture Source.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from typing import Callable, NamedTuple

import fakekodi
import pytest
import xbmc
import xbmcvfs
from fakekodi import Source
from picturelib.library.scan import scan
from picturelib.library.validity import filter_accessible

SEOUL_NFC = "서울"  # "Seoul" as two precomposed Hangul syllables
SEOUL_NFD = unicodedata.normalize("NFD", SEOUL_NFC)
SAJIN_NFC = "사진"  # "photo"
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN_NFC)
ALL = 10000  # the plug-in's default limit (contracts/external-lookup.md §1)

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]


class Row(NamedTuple):
    """A picture row with the attributes the validity check reads.

    Attributes:
        source_root: Identity key of the record's owning Source root.
        rel_path: Path below that root, ``/``-separated, in disk notation.
    """

    source_root: str
    rel_path: str


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the folder of every ``Files.GetDirectory`` request; the fake still answers them.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The requested ``directory`` values, in call order.
    """
    directories: list[str] = []
    answer = xbmc.executeJSONRPC

    def recording(jsonrpccommand: str) -> str:
        """Note the requested folder, then let the fake answer.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        directories.append(json.loads(jsonrpccommand)["params"]["directory"])
        return answer(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    return directories


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the path of every ``xbmcvfs.exists`` call on a Source; the fake still answers them.

    Calls on ``special://`` paths (the add-on looking for ``sources.xml``) are not recorded.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The asked paths, in call order.
    """
    asked_paths: list[str] = []
    answer = xbmcvfs.exists

    def recording(path: str) -> bool:
        """Note the asked path, then let the fake answer.

        Args:
            path: The path asked about.

        Returns:
            The fake's answer.
        """
        if not path.startswith("special://"):
            asked_paths.append(path)
        return answer(path)

    monkeypatch.setattr(xbmcvfs, "exists", recording)
    return asked_paths


def _write_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``special://profile/sources.xml`` with one picture Source per path.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths, as Kodi writes them.
    """
    sources = "".join(
        f'<source><name>s{index}</name><path pathversion="1">{path}</path></source>'
        for index, path in enumerate(paths)
    )
    text = f"<sources><pictures>{sources}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


def _debug_lines(kodi: fakekodi.State) -> list[str]:
    """List the debug-level log lines written so far, without the measurement lines (T082).

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order; ``PERF`` lines are tested in ``test_perf_logging.py``.
    """
    return [
        message
        for message, level in kodi.log
        if level == xbmc.LOGDEBUG and not message.startswith("[script.picturelib] PERF ")
    ]


# --- kept rows and their order --------------------------------------------------------------


def test_accessible_rows_are_returned_as_given_objects_in_input_order(
    make_source: SourceBuilder,
) -> None:
    """Rows of several folders, interleaved, come back in input order as the very same objects.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a/1.jpg": b"1", "a/2.jpg": b"2", "b/1.jpg": b"3", "top.jpg": b"4"})
    root = str(source.local_dir)
    rows = [Row(root, "b/1.jpg"), Row(root, "a/2.jpg"), Row(root, "top.jpg"), Row(root, "a/1.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [
        Row(root, "b/1.jpg"),
        Row(root, "a/2.jpg"),
        Row(root, "top.jpg"),
        Row(root, "a/1.jpg"),
    ]
    assert all(kept is given for kept, given in zip(result, rows))


def test_rows_of_several_sources_keep_their_order(make_source: SourceBuilder) -> None:
    """Rows of a local and an SMB Source, interleaved, are each checked and keep their order.

    Args:
        make_source: The Source builder.
    """
    local = make_source({"x.jpg": b"1", "y.jpg": b"2"}, name="local")
    make_source({"p.jpg": b"3", "q.jpg": b"4"}, kind="smb", name="share")
    local_root = str(local.local_dir)
    rows = [
        Row("smb://nas/share", "q.jpg"),
        Row(local_root, "y.jpg"),
        Row("smb://nas/share", "gone.jpg"),
        Row(local_root, "x.jpg"),
        Row("smb://nas/share", "p.jpg"),
    ]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [
        Row("smb://nas/share", "q.jpg"),
        Row(local_root, "y.jpg"),
        Row(local_root, "x.jpg"),
        Row("smb://nas/share", "p.jpg"),
    ]


def test_duplicate_rows_are_each_kept(make_source: SourceBuilder) -> None:
    """The same path given twice is a filter input like any other: both copies stay.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"1"})
    root = str(source.local_dir)

    result = filter_accessible([Row(root, "a.jpg"), Row(root, "a.jpg")], limit=ALL, offset=0)

    assert result == [Row(root, "a.jpg"), Row(root, "a.jpg")]


# --- one listing per folder -----------------------------------------------------------------


def test_each_folder_is_listed_once_per_call(make_source: SourceBuilder, listed: list[str]) -> None:
    """Interleaved rows of two folders and the root cause exactly one listing per folder.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"a/1.jpg": b"1", "a/2.jpg": b"2", "b/1.jpg": b"3", "top.jpg": b"4"})
    root = str(source.local_dir)
    rows = [
        Row(root, "a/1.jpg"),
        Row(root, "b/1.jpg"),
        Row(root, "a/2.jpg"),
        Row(root, "top.jpg"),
        Row(root, "a/missing.jpg"),
    ]

    filter_accessible(rows, limit=ALL, offset=0)

    assert listed == [f"{root}/a/", f"{root}/b/", f"{root}/"]


def test_nothing_is_remembered_between_calls(make_source: SourceBuilder, listed: list[str]) -> None:
    """A second call lists the folder again instead of reusing the first call's listing.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"a.jpg": b"1"})
    root = str(source.local_dir)

    filter_accessible([Row(root, "a.jpg")], limit=ALL, offset=0)
    filter_accessible([Row(root, "a.jpg")], limit=ALL, offset=0)

    assert listed == [f"{root}/", f"{root}/"]


def test_nested_sources_list_each_row_below_its_own_root(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """A file below nested Sources has a record of each; each row is joined to its own root.

    ``inner/b.jpg`` is found as ``b.jpg`` below the inner root and as ``inner/b.jpg`` below the
    outer root. Joined to the other root, ``b.jpg`` below the outer root, it names no file.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    outer = make_source({"a.jpg": b"1", "inner/b.jpg": b"2"}, name="outer")
    outer_root = str(outer.local_dir)
    _write_sources(kodi, f"{outer_root}/", f"{outer_root}/inner/")
    rows = [
        Row(f"{outer_root}/inner", "b.jpg"),
        Row(outer_root, "inner/b.jpg"),
        Row(outer_root, "a.jpg"),
        Row(outer_root, "b.jpg"),
    ]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [
        Row(f"{outer_root}/inner", "b.jpg"),
        Row(outer_root, "inner/b.jpg"),
        Row(outer_root, "a.jpg"),
    ]


def test_record_of_a_removed_nested_source_is_left_out_unlisted(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str]
) -> None:
    """With the inner Source gone, its record of an existing file is left out; the outer one stays.

    The inner record's folder is not listed through the outer root either.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    outer = make_source({"inner/b.jpg": b"1"}, name="outer")
    outer_root = str(outer.local_dir)
    _write_sources(kodi, f"{outer_root}/")
    rows = [Row(f"{outer_root}/inner", "b.jpg"), Row(outer_root, "inner/b.jpg")]

    result = filter_accessible(rows, limit=1, offset=0)

    assert result == [Row(outer_root, "inner/b.jpg")]
    assert listed == [f"{outer_root}/inner/"]


def test_one_folder_reached_through_two_roots_is_listed_once(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str]
) -> None:
    """The same folder named through the outer and the inner root is still one listing.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    outer = make_source({"inner/b.jpg": b"1", "inner/c.jpg": b"2"}, name="outer")
    outer_root = str(outer.local_dir)
    _write_sources(kodi, f"{outer_root}/", f"{outer_root}/inner/")
    rows = [Row(f"{outer_root}/inner", "b.jpg"), Row(outer_root, "inner/c.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(f"{outer_root}/inner", "b.jpg"), Row(outer_root, "inner/c.jpg")]
    assert listed == [f"{outer_root}/inner/"]


def test_ten_thousand_rows_in_500_folders_need_500_listings(
    make_source: SourceBuilder, listed: list[str]
) -> None:
    """At the default limit, 10,000 accessible rows all come back after one listing per folder.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    tree = {f"f{folder:03d}/p{index:02d}.jpg": b"" for folder in range(500) for index in range(20)}
    source = make_source(tree)
    root = str(source.local_dir)
    rows = [Row(root, rel_path) for rel_path in tree]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert len(result) == 10000
    assert result[0] == Row(root, "f000/p00.jpg")
    assert result[-1] == Row(root, "f499/p19.jpg")
    assert len(listed) == 500
    assert listed[0] == f"{root}/f000/"
    assert listed[-1] == f"{root}/f499/"


# --- what is left out -----------------------------------------------------------------------


def test_file_missing_from_a_reachable_folder_is_left_out(make_source: SourceBuilder) -> None:
    """A file no longer in its folder is left out; its neighbours stay.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a/1.jpg": b"1", "a/3.jpg": b"3"})
    root = str(source.local_dir)
    rows = [Row(root, "a/1.jpg"), Row(root, "a/2.jpg"), Row(root, "a/3.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(root, "a/1.jpg"), Row(root, "a/3.jpg")]


def test_file_back_at_its_path_is_included_again(make_source: SourceBuilder) -> None:
    """A file that was gone during one call is kept by the next call once it is back.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"1"})
    root = str(source.local_dir)
    file = source.local_dir / "a.jpg"
    file.unlink()
    assert filter_accessible([Row(root, "a.jpg")], limit=ALL, offset=0) == []
    file.write_bytes(b"1")

    result = filter_accessible([Row(root, "a.jpg")], limit=ALL, offset=0)

    assert result == [Row(root, "a.jpg")]


def test_folder_with_the_file_name_is_not_the_file(make_source: SourceBuilder) -> None:
    """A subfolder named like the stored file does not make the file accessible.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a.jpg/inside.jpg": b"1"})
    root = str(source.local_dir)

    result = filter_accessible([Row(root, "a.jpg")], limit=ALL, offset=0)

    assert result == []


def test_unreachable_folder_leaves_out_only_its_rows(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """Rows of a folder Kodi cannot list are left out without an error; other folders stay.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    source = make_source({"a/1.jpg": b"1", "b/1.jpg": b"2"})
    root = str(source.local_dir)
    kodi.disconnect(f"{root}/a")
    rows = [Row(root, "a/1.jpg"), Row(root, "b/1.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(root, "b/1.jpg")]


def test_disconnected_source_leaves_out_its_rows(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """A disconnected SMB Source loses all its rows; a reachable Source in the same call keeps its.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    local = make_source({"x.jpg": b"1"}, name="local")
    share = make_source({"p.jpg": b"2", "sub/q.jpg": b"3"}, kind="smb", name="share")
    kodi.disconnect(share.path)
    rows = [Row("smb://nas/share", "p.jpg"), Row("smb://nas/share", "sub/q.jpg")]
    rows.append(Row(str(local.local_dir), "x.jpg"))

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(str(local.local_dir), "x.jpg")]


def test_unreachable_folder_shows_no_notification(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """Leaving rows out is silent: no dialog or notification is shown.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    share = make_source({"p.jpg": b"1"}, kind="smb", name="share")
    kodi.disconnect(share.path)

    filter_accessible([Row("smb://nas/share", "p.jpg")], limit=ALL, offset=0)

    assert kodi.dialog_calls == []


def test_unreachable_folder_is_logged_once_at_debug_level(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """Two rows of one unreachable folder give one debug line naming the folder.

    The Source root, listed once after the folder failed, adds one line of its own.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    share = make_source({"a/1.jpg": b"1", "a/2.jpg": b"2"}, kind="smb", name="share")
    kodi.disconnect(share.path)
    rows = [Row("smb://nas/share", "a/1.jpg"), Row("smb://nas/share", "a/2.jpg")]

    filter_accessible(rows, limit=ALL, offset=0)

    lines = _debug_lines(kodi)
    assert len(lines) == 2
    assert "@nas/share/a/" in lines[0]
    assert "@nas/share/: " in lines[1]


def test_log_lines_carry_no_inline_credentials(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """The debug lines for an unreachable inline-credential folder hide ``user:pw``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    share = make_source({"a/1.jpg": b"1"}, kind="smb", name="share")
    kodi.disconnect(share.path)

    filter_accessible([Row("smb://nas/share", "a/1.jpg")], limit=ALL, offset=0)

    assert kodi.log != []
    assert [line for line, _ in kodi.log if fakekodi.SMB_CREDENTIALS in line] == []


def test_rows_of_a_source_no_longer_defined_are_left_out(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str]
) -> None:
    """A row whose Source root left ``sources.xml`` is left out, even though its file exists.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    kept = make_source({"a.jpg": b"1"}, name="kept")
    removed = make_source({"b.jpg": b"2"}, name="removed")
    _write_sources(kodi, kept.path)
    rows = [Row(str(removed.local_dir), "b.jpg"), Row(str(kept.local_dir), "a.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(str(kept.local_dir), "a.jpg")]
    assert listed == [f"{kept.local_dir}/"]


def test_source_no_longer_defined_is_logged_at_debug_level(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """Rows of a root no longer defined give one debug line naming that root.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    make_source({"a.jpg": b"1"}, name="kept")
    _write_sources(kodi, f"{kodi.sources[0].local_dir}/")
    rows = [Row("smb://nas/gone", "x.jpg"), Row("smb://nas/gone", "y/z.jpg")]

    filter_accessible(rows, limit=ALL, offset=0)

    lines = _debug_lines(kodi)
    assert len(lines) == 1
    assert "smb://nas/gone" in lines[0]


# --- the root shortcut (decided 2026-12-04) ---------------------------------------------------


def test_unreachable_root_stops_listing_the_other_folders_of_its_source(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str]
) -> None:
    """With an SMB server off, 28 folders cost two listings: the first folder and the root.

    Breaks if every folder of a Source whose root failed is still listed (3 s each on a real
    Kodi), or if the root is never tried.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    tree = {f"f{folder:02d}/p.jpg": b"" for folder in range(28)}
    share = make_source(tree, kind="smb", name="share")
    kodi.disconnect(share.path)
    rows = [Row("smb://nas/share", rel_path) for rel_path in tree]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == []
    assert listed == ["smb://user:pw@nas/share/f00/", "smb://user:pw@nas/share/"]


def test_rows_of_other_sources_are_still_checked_after_a_root_failed(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str]
) -> None:
    """A local Source's rows between and after the dead share's rows are listed and kept.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    local = make_source({"x/1.jpg": b"1", "y/2.jpg": b"2"}, name="local")
    share = make_source({"a/1.jpg": b"3", "b/1.jpg": b"4"}, kind="smb", name="share")
    kodi.disconnect(share.path)
    local_root = str(local.local_dir)
    rows = [
        Row("smb://nas/share", "a/1.jpg"),
        Row(local_root, "x/1.jpg"),
        Row("smb://nas/share", "b/1.jpg"),
        Row(local_root, "y/2.jpg"),
    ]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(local_root, "x/1.jpg"), Row(local_root, "y/2.jpg")]
    assert listed == [
        "smb://user:pw@nas/share/a/",
        "smb://user:pw@nas/share/",
        f"{local_root}/x/",
        f"{local_root}/y/",
    ]


def test_deleted_subfolder_with_a_reachable_root_keeps_its_siblings(
    make_source: SourceBuilder, listed: list[str]
) -> None:
    """A folder gone from the disk fails alone; the root listing serves the root's own rows.

    Breaks if one failed folder drops its whole Source, or if the root is listed twice.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"b/1.jpg": b"1", "top.jpg": b"2"})
    root = str(source.local_dir)
    rows = [Row(root, "gone/1.jpg"), Row(root, "b/1.jpg"), Row(root, "top.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(root, "b/1.jpg"), Row(root, "top.jpg")]
    assert listed == [f"{root}/gone/", f"{root}/", f"{root}/b/"]


def test_root_is_judged_once_per_call_for_several_failed_folders(
    make_source: SourceBuilder, listed: list[str]
) -> None:
    """Two deleted folders under a reachable root: the root is listed after the first only.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"c/1.jpg": b"1"})
    root = str(source.local_dir)
    rows = [Row(root, "gone1/1.jpg"), Row(root, "gone2/1.jpg"), Row(root, "c/1.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(root, "c/1.jpg")]
    assert listed == [f"{root}/gone1/", f"{root}/", f"{root}/gone2/", f"{root}/c/"]


def test_failed_folder_that_is_the_root_is_listed_once(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str]
) -> None:
    """A row directly in a dead root: the root's failure is its own answer, no second listing.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    share = make_source({"p.jpg": b"1", "sub/q.jpg": b"2"}, kind="smb", name="share")
    kodi.disconnect(share.path)
    rows = [Row("smb://nas/share", "p.jpg"), Row("smb://nas/share", "sub/q.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == []
    assert listed == ["smb://user:pw@nas/share/"]


def test_source_that_comes_back_shows_again_on_the_next_call(
    kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """A dead root is not remembered: once the server is back, the next call keeps its rows.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    share = make_source({"a/1.jpg": b"1", "b/2.jpg": b"2"}, kind="smb", name="share")
    rows = [Row("smb://nas/share", "a/1.jpg"), Row("smb://nas/share", "b/2.jpg")]
    kodi.disconnect(share.path)
    assert filter_accessible(rows, limit=ALL, offset=0) == []
    kodi.disconnected.remove(share.path)

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == rows


def test_dead_root_leaves_the_library_unchanged(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Scanned rows of a share whose server went off are left out, not deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    share = make_source({"a/1.jpg": jpeg, "b/1.jpg": jpeg}, kind="smb", name="share")
    scan([share.path])
    before = library_db.execute("SELECT * FROM picture ORDER BY id").fetchall()
    kodi.disconnect(share.path)

    result = filter_accessible(
        [Row("smb://nas/share", "a/1.jpg"), Row("smb://nas/share", "b/1.jpg")], limit=ALL, offset=0
    )

    assert result == []
    assert library_db.execute("SELECT * FROM picture ORDER BY id").fetchall() == before


# --- credentials ----------------------------------------------------------------------------


def test_inline_credential_source_is_listed_with_its_credentials(
    make_source: SourceBuilder, listed: list[str]
) -> None:
    """A Source with ``user:pw@`` in its path is listed through that path and checked.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    make_source({"a/1.jpg": b"1"}, kind="smb", credentials="inline", name="share")
    rows = [Row("smb://nas/share", "a/1.jpg"), Row("smb://nas/share", "a/2.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row("smb://nas/share", "a/1.jpg")]
    assert listed == ["smb://user:pw@nas/share/a/"]


def test_password_store_source_is_checked(make_source: SourceBuilder, listed: list[str]) -> None:
    """A Source opened by the password store is listed without credentials and checked.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    make_source({"a/1.jpg": b"1"}, kind="smb", credentials="store", name="share")
    rows = [Row("smb://nas/share", "a/1.jpg"), Row("smb://nas/share", "a/2.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row("smb://nas/share", "a/1.jpg")]
    assert listed == ["smb://nas/share/a/"]


# --- Korean names (research R6: disk spelling) ----------------------------------------------


@pytest.mark.parametrize(
    ("folder", "name"),
    [(SAJIN_NFC, f"{SEOUL_NFC}.jpg"), (SAJIN_NFD, f"{SEOUL_NFD}.jpg")],
    ids=["nfc", "nfd"],
)
def test_korean_names_are_found_in_their_disk_spelling(
    make_source: SourceBuilder, folder: str, name: str
) -> None:
    """A Hangul folder and file name match when the row keeps the disk spelling, NFC or NFD.

    Args:
        make_source: The Source builder.
        folder: The folder name on disk and in the row.
        name: The file name on disk and in the row.
    """
    source = make_source({f"{folder}/{name}": b"1"})
    root = str(source.local_dir)

    result = filter_accessible([Row(root, f"{folder}/{name}")], limit=ALL, offset=0)

    assert result == [Row(root, f"{folder}/{name}")]


def test_name_in_another_normal_form_than_the_disk_is_left_out(
    make_source: SourceBuilder,
) -> None:
    """A row spelling an NFD file name in NFC is left out: its path would not open the file.

    Args:
        make_source: The Source builder.
    """
    source = make_source({f"{SEOUL_NFD}.jpg": b"1"})
    root = str(source.local_dir)

    result = filter_accessible([Row(root, f"{SEOUL_NFC}.jpg")], limit=ALL, offset=0)

    assert result == []


# --- limit and offset -----------------------------------------------------------------------


@pytest.fixture
def gappy(make_source: SourceBuilder) -> list[Row]:
    """Give five rows in one folder; the 1st and 3rd have no file.

    Args:
        make_source: The Source builder.

    Returns:
        ``[gone1, ok1, gone2, ok2, ok3]``.
    """
    source = make_source({"ok1.jpg": b"1", "ok2.jpg": b"2", "ok3.jpg": b"3"})
    root = str(source.local_dir)
    names = ["gone1.jpg", "ok1.jpg", "gone2.jpg", "ok2.jpg", "ok3.jpg"]
    return [Row(root, name) for name in names]


@pytest.mark.parametrize(
    ("limit", "offset", "want"),
    [
        (2, 0, ["ok1.jpg", "ok2.jpg"]),
        (2, 1, ["ok2.jpg", "ok3.jpg"]),
        (1, 2, ["ok3.jpg"]),
        (5, 2, ["ok3.jpg"]),
        (ALL, 0, ["ok1.jpg", "ok2.jpg", "ok3.jpg"]),
        (2, 3, []),
        (ALL, 99, []),
    ],
    ids=[
        "limit-counts-kept",
        "offset-counts-kept",
        "last-kept-row",
        "limit-past-the-end",
        "default-limit",
        "offset-at-the-end",
        "offset-beyond",
    ],
)
def test_limit_and_offset_count_only_accessible_rows(
    gappy: list[Row], limit: int, offset: int, want: list[str]
) -> None:
    """``offset`` skips and ``limit`` takes kept rows; rows left out count for neither.

    Args:
        gappy: The rows ``[gone1, ok1, gone2, ok2, ok3]``.
        limit: The limit.
        offset: The offset.
        want: The expected file names, in order.
    """
    result = filter_accessible(gappy, limit=limit, offset=offset)

    assert [row.rel_path for row in result] == want


def test_limit_zero_returns_nothing_and_lists_nothing(
    make_source: SourceBuilder, listed: list[str]
) -> None:
    """``limit=0`` asks for no row, so no folder is listed.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"a.jpg": b"1"})

    result = filter_accessible([Row(str(source.local_dir), "a.jpg")], limit=0, offset=0)

    assert result == []
    assert listed == []


def test_no_rows_give_no_rows_and_list_nothing(
    make_source: SourceBuilder, listed: list[str]
) -> None:
    """An empty input gives an empty result without any listing.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    make_source({"a.jpg": b"1"})
    rows: list[Row] = []

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == []
    assert listed == []


# --- lazy listing ---------------------------------------------------------------------------


@pytest.fixture
def three_folders(make_source: SourceBuilder) -> tuple[str, list[Row]]:
    """Give rows in folders ``a``, ``b``, ``c``: two files each, all accessible.

    Args:
        make_source: The Source builder.

    Returns:
        The Source root and ``[a/1, a/2, b/1, b/2, c/1, c/2]``.
    """
    names = ["a/1.jpg", "a/2.jpg", "b/1.jpg", "b/2.jpg", "c/1.jpg", "c/2.jpg"]
    source = make_source({name: b"1" for name in names})
    root = str(source.local_dir)
    return root, [Row(root, name) for name in names]


@pytest.mark.parametrize(
    ("limit", "offset", "want_folders"),
    [(1, 0, ["a"]), (2, 0, ["a"]), (1, 2, ["a", "b"]), (2, 1, ["a", "b"]), (1, 4, ["a", "b", "c"])],
    ids=["first-row", "first-folder-full", "first-of-second", "spans-two", "first-of-third"],
)
def test_listing_stops_once_offset_plus_limit_rows_are_known(
    three_folders: tuple[str, list[Row]],
    listed: list[str],
    limit: int,
    offset: int,
    want_folders: list[str],
) -> None:
    """Only the folders holding the first ``offset + limit`` kept rows are listed.

    Args:
        three_folders: The Source root and its six rows.
        listed: The folders listed through ``Files.GetDirectory``.
        limit: The limit.
        offset: The offset.
        want_folders: The folders expected to be listed, in order.
    """
    root, rows = three_folders

    filter_accessible(rows, limit=limit, offset=offset)

    assert listed == [f"{root}/{folder}/" for folder in want_folders]


def test_listing_goes_past_folders_with_no_kept_row(
    kodi: fakekodi.State, three_folders: tuple[str, list[Row]], listed: list[str]
) -> None:
    """An unreachable first folder does not fill the page: the next folder is listed for it.

    The reachable root, listed once after ``a`` failed, does not stop the other folders.

    Args:
        kodi: The fake Kodi state.
        three_folders: The Source root and its six rows.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    root, rows = three_folders
    kodi.disconnect(f"{root}/a")

    result = filter_accessible(rows, limit=1, offset=0)

    assert result == [Row(root, "b/1.jpg")]
    assert listed == [f"{root}/a/", f"{root}/", f"{root}/b/"]


# --- SMB rows checked per file (decided 2026-12-04) -------------------------------------------

SHARE = "smb://nas/share"  # identity key of the SMB Source named "share"
SHARE_ACCESS = "smb://user:pw@nas/share"  # its access root, credentials inline


def test_smb_rows_are_checked_per_file_without_listing(
    make_source: SourceBuilder, listed: list[str], asked: list[str]
) -> None:
    """Rows of a reachable share whose files exist are each asked once; no folder is listed.

    Breaks if SMB rows are still checked by folder listings, or asked without credentials.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    make_source({"a/1.jpg": b"1", "a/2.jpg": b"2", "b/3.jpg": b"3"}, kind="smb", name="share")
    rows = [Row(SHARE, "a/1.jpg"), Row(SHARE, "b/3.jpg"), Row(SHARE, "a/2.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == rows
    assert asked == [
        f"{SHARE_ACCESS}/a/1.jpg",
        f"{SHARE_ACCESS}/b/3.jpg",
        f"{SHARE_ACCESS}/a/2.jpg",
    ]
    assert listed == []


def test_missing_smb_file_lists_its_folder_and_the_listing_judges_the_rest(
    make_source: SourceBuilder, listed: list[str], asked: list[str]
) -> None:
    """``a/2.jpg`` is missing: ``a`` is listed once, and ``a``'s later rows are not asked.

    ``b/5.jpg`` lives in a folder not listed, so it is asked per file.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    make_source({"a/1.jpg": b"1", "a/3.jpg": b"3", "b/5.jpg": b"5"}, kind="smb", name="share")
    rows = [
        Row(SHARE, "a/1.jpg"),
        Row(SHARE, "a/2.jpg"),
        Row(SHARE, "a/3.jpg"),
        Row(SHARE, "a/4.jpg"),
        Row(SHARE, "b/5.jpg"),
    ]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(SHARE, "a/1.jpg"), Row(SHARE, "a/3.jpg"), Row(SHARE, "b/5.jpg")]
    assert asked == [
        f"{SHARE_ACCESS}/a/1.jpg",
        f"{SHARE_ACCESS}/a/2.jpg",
        f"{SHARE_ACCESS}/b/5.jpg",
    ]
    assert listed == [f"{SHARE_ACCESS}/a/"]


def test_smb_file_the_server_denies_but_its_listing_names_is_kept(
    make_source: SourceBuilder, listed: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``exists`` answering False falls back to the listing, which keeps a file it names.

    Breaks if a False answer drops the row on its own: no file the listing keeps may be lost.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
        monkeypatch: pytest's monkeypatch fixture.
    """
    make_source({"a/1.jpg": b"1"}, kind="smb", name="share")
    answer = xbmcvfs.exists

    def denied(path: str) -> bool:
        """Answer False for every share path, as a server whose ``stat`` fails would.

        Args:
            path: The path asked about.

        Returns:
            The fake's answer for Kodi's own files; False for the share.
        """
        return answer(path) if path.startswith("special://") else False

    monkeypatch.setattr(xbmcvfs, "exists", denied)

    result = filter_accessible([Row(SHARE, "a/1.jpg")], limit=ALL, offset=0)

    assert result == [Row(SHARE, "a/1.jpg")]
    assert listed == [f"{SHARE_ACCESS}/a/"]


def test_smb_server_off_costs_one_exists_and_two_listings_for_many_folders(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str], asked: list[str]
) -> None:
    """28 folders of a share whose server is off: one ``exists``, the folder, the root; no more.

    The local Source's rows after them are listed and kept as before, never asked per file.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    tree = {f"f{folder:02d}/p.jpg": b"" for folder in range(28)}
    share = make_source(tree, kind="smb", name="share")
    local = make_source({"x/1.jpg": b"1"}, name="local")
    kodi.disconnect(share.path)
    local_root = str(local.local_dir)
    rows = [Row(SHARE, rel_path) for rel_path in tree] + [Row(local_root, "x/1.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [Row(local_root, "x/1.jpg")]
    assert asked == [f"{SHARE_ACCESS}/f00/p.jpg"]
    assert listed == [f"{SHARE_ACCESS}/f00/", f"{SHARE_ACCESS}/", f"{local_root}/x/"]


def test_local_and_nfs_rows_are_never_asked_per_file(
    make_source: SourceBuilder, listed: list[str], asked: list[str]
) -> None:
    """A local folder and an NFS export are checked by listing their folders only.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    local = make_source({"a/1.jpg": b"1"}, name="local")
    make_source({"b/2.jpg": b"2"}, kind="nfs", name="export")
    local_root = str(local.local_dir)
    rows = [Row(local_root, "a/1.jpg"), Row("nfs://nas/export", "b/2.jpg")]

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == rows
    assert asked == []
    assert listed == [f"{local_root}/a/", "nfs://nas/export/b/"]


def test_password_store_smb_row_is_asked_without_credentials(
    make_source: SourceBuilder, asked: list[str]
) -> None:
    """A share opened by the password store is asked at its plain path, and its row kept.

    Args:
        make_source: The Source builder.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    make_source({"a/1.jpg": b"1"}, kind="smb", credentials="store", name="share")

    result = filter_accessible([Row(SHARE, "a/1.jpg")], limit=ALL, offset=0)

    assert result == [Row(SHARE, "a/1.jpg")]
    assert asked == [f"{SHARE}/a/1.jpg"]


def test_inline_credential_smb_row_is_asked_with_them_and_none_reach_the_log(
    kodi: fakekodi.State, make_source: SourceBuilder, asked: list[str]
) -> None:
    """``exists`` gets ``user:pw@``; no log line, measurement or debug, carries it.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    make_source({"a/1.jpg": b"1"}, kind="smb", name="share")

    filter_accessible([Row(SHARE, "a/1.jpg"), Row(SHARE, "a/gone.jpg")], limit=ALL, offset=0)

    assert asked == [f"{SHARE_ACCESS}/a/1.jpg", f"{SHARE_ACCESS}/a/gone.jpg"]
    assert kodi.log != []
    assert [line for line, _ in kodi.log if fakekodi.SMB_CREDENTIALS in line] == []


def test_smb_scheme_in_capitals_is_checked_per_file(
    kodi: fakekodi.State, make_source: SourceBuilder, listed: list[str], asked: list[str]
) -> None:
    """A Source written ``SMB://`` in ``sources.xml`` is an SMB Source all the same.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    make_source({"a.jpg": b"1"}, kind="smb", name="share")
    _write_sources(kodi, "SMB://user:pw@nas/share/")

    result = filter_accessible([Row(SHARE, "a.jpg")], limit=ALL, offset=0)

    assert result == [Row(SHARE, "a.jpg")]
    assert asked == ["SMB://user:pw@nas/share/a.jpg"]
    assert listed == []


def test_korean_smb_path_is_asked_in_its_disk_spelling(
    make_source: SourceBuilder, listed: list[str], asked: list[str]
) -> None:
    """A Hangul folder and file name reach ``exists`` unchanged (UTF-8) and the row is kept.

    Args:
        make_source: The Source builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    rel_path = f"{SAJIN_NFD}/{SEOUL_NFC}.jpg"
    make_source({rel_path: b"1"}, kind="smb", name="share")

    result = filter_accessible([Row(SHARE, rel_path)], limit=ALL, offset=0)

    assert result == [Row(SHARE, rel_path)]
    assert asked == [f"{SHARE_ACCESS}/{SAJIN_NFD}/{SEOUL_NFC}.jpg"]
    assert listed == []


def test_rows_of_an_smb_source_no_longer_defined_are_not_asked(
    kodi: fakekodi.State, make_source: SourceBuilder, asked: list[str]
) -> None:
    """A share gone from ``sources.xml`` is left out before any ``exists``, though it answers.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    make_source({"a.jpg": b"1"}, kind="smb", name="share")
    _write_sources(kodi)

    result = filter_accessible([Row(SHARE, "a.jpg")], limit=ALL, offset=0)

    assert result == []
    assert asked == []


def test_per_file_checks_stop_once_offset_plus_limit_rows_are_known(
    make_source: SourceBuilder, asked: list[str]
) -> None:
    """With ``offset=1, limit=1`` only the first two files of the share are asked.

    Args:
        make_source: The Source builder.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    make_source({"1.jpg": b"1", "2.jpg": b"2", "3.jpg": b"3"}, kind="smb", name="share")
    rows = [Row(SHARE, "1.jpg"), Row(SHARE, "2.jpg"), Row(SHARE, "3.jpg")]

    result = filter_accessible(rows, limit=1, offset=1)

    assert result == [Row(SHARE, "2.jpg")]
    assert asked == [f"{SHARE_ACCESS}/1.jpg", f"{SHARE_ACCESS}/2.jpg"]


# --- the library is not changed -------------------------------------------------------------


def test_rows_left_out_leave_the_library_unchanged(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Scanned rows of a deleted file and an unreachable folder are left out, not deleted.

    The rows are read back from the library as the scan stored them, so this also checks that
    the stored ``source_root`` and ``rel_path`` reach the files of an inline-credential Source.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    share = make_source(
        {"a/1.jpg": jpeg, f"{SAJIN_NFD}/{SEOUL_NFD}.jpg": jpeg, "b/1.jpg": jpeg, "b/2.jpg": jpeg},
        kind="smb",
        name="share",
    )
    scan([share.path])
    before = library_db.execute("SELECT * FROM picture ORDER BY id").fetchall()
    stored = library_db.execute("SELECT source_root, rel_path FROM picture ORDER BY identity_key")
    rows = [Row(str(source_root), str(rel_path)) for source_root, rel_path in stored]
    (share.local_dir / "b" / "2.jpg").unlink()
    kodi.disconnect("smb://nas/share/a")

    result = filter_accessible(rows, limit=ALL, offset=0)

    assert result == [
        Row("smb://nas/share", "b/1.jpg"),
        Row("smb://nas/share", f"{SAJIN_NFD}/{SEOUL_NFD}.jpg"),
    ]
    assert library_db.execute("SELECT * FROM picture ORDER BY id").fetchall() == before
