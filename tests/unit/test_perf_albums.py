"""Tests for ``tools/perf/make_albums.py``, the stage-2 PoC album builder (tasks T100, R19).

Every test builds its own small device library (:func:`base_db`) through the picture repository,
then runs the tool's function API or its command line against a copy of that file. The library
has one measured Source, ``/m/사진``, with 25 pictures: 24 in six leaf folders below two
second-level folders, and one directly in the root. Every file also has an older record of an
outer Source ``/m`` (smaller record IDs), and another Source ``/m/Q`` holds one picture of its own:
the tool must use only the measured Source's representative records. Hangul names in the root, a
folder and a file check that the key goes through ``sources.xml`` and the database unchanged.
Expected values are literals derived by hand from the R19 rules (research R19 addendum
2026-11-25); the database is read back through the add-on's storage functions.
"""

from __future__ import annotations

import collections
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Mapping, Sequence, Tuple

import pytest
from integration.library_builder import add_records, record
from picturelib.domain.albums import Folder, Picture, find_cycle
from picturelib.storage import albums as album_repo
from picturelib.storage import db, readmodels

from tools.perf import make_albums
from tools.perf.make_albums import Layout

REPOSITORY = Path(__file__).resolve().parents[2]
MAKE_ALBUMS = REPOSITORY / "tools" / "perf" / "make_albums.py"
ROOT = "/m/사진"
OUTER = "/m"
OTHER = "/m/Q"
MIDS = (f"{ROOT}/M1", f"{ROOT}/가족")
LEAVES = tuple(f"{mid}/{leaf}" for mid in MIDS for leaf in ("L1", "L2", "여행"))
PICTURES = tuple(
    f"{leaf}/{name}" for leaf in LEAVES for name in ("p1.jpg", "p2.jpg", "p3.jpg", "사진4.jpg")
) + (f"{ROOT}/top.jpg",)

# A member as read back: ("picture", identity key), ("folder", path) or ("album", name).
Described = Tuple[str, str]
Albums = Dict[str, List[Described]]


@pytest.fixture
def base_db(tmp_path: Path) -> Path:
    """Write the device library: the measured Source, an outer Source and another Source.

    Args:
        tmp_path: pytest's per-test directory.

    Returns:
        The library file, closed, as copied from a device with Kodi closed.
    """
    path = tmp_path / "device" / "MyPictures.db"
    path.parent.mkdir()
    conn = db.open_at(str(path))
    try:
        add_records(conn, *(record(key, OUTER) for key in PICTURES))
        add_records(conn, *(record(key, ROOT) for key in PICTURES))
        add_records(conn, record(f"{OTHER}/q1.jpg", OTHER))
    finally:
        conn.close()
    return path


def _build(base: Path, out: Path, levels: Sequence[int], seed: int = 7, **layout: int) -> Path:
    """Run the tool for one custom layout and give the output file.

    Args:
        base: The device library.
        out: The output directory.
        levels: Albums per level, bottom level first.
        seed: The random seed.
        **layout: Other :class:`make_albums.Layout` fields.

    Returns:
        The output library file.
    """
    summaries = make_albums.build(base, out, ROOT, [Layout(tuple(levels), **layout)], seed)
    return summaries[0].path


def _read(path: Path) -> Albums:
    """Read every user album's members back from an output file.

    Args:
        path: The output library file.

    Returns:
        By album name, its members in stored order.
    """
    conn = db.open_at(str(path))
    try:
        rows = [row for row in readmodels.album_rows(conn) if row.type != "system"]
        names = {row.id: str(row.name) for row in rows}
        albums: Albums = {}
        for row in rows:
            described: list[Described] = []
            for member in album_repo.members(conn, row.id):
                if isinstance(member, Picture):
                    described.append(("picture", member.identity_key))
                elif isinstance(member, Folder):
                    described.append(("folder", member.path))
                else:
                    described.append(("album", names[member.album_id]))
            albums[str(row.name)] = described
        return albums
    finally:
        conn.close()


def _kinds(members: Sequence[Described]) -> collections.Counter[str]:
    """Count an album's members by kind, telling leaf folders from second-level folders.

    Args:
        members: The album's members.

    Returns:
        Counts of ``picture``, ``leaf``, ``mid``, ``album`` and anything else as ``other``.
    """
    counts: collections.Counter[str] = collections.Counter()
    for kind, value in members:
        if kind == "folder":
            kind = "leaf" if value in LEAVES else "mid" if value in MIDS else "other"
        elif kind == "picture" and value not in PICTURES:
            kind = "other"
        counts[kind] += 1
    return counts


def _longest_chain(edges: Mapping[int, Sequence[int]], albums: Sequence[int]) -> int:
    """Find the longest member-album chain by an independent depth-first walk.

    Args:
        edges: The dependency graph.
        albums: Every user album.

    Returns:
        The number of albums in the longest chain.
    """

    def chain(album: int) -> int:
        """Give the longest chain starting at an album.

        Args:
            album: The album.

        Returns:
            Its length in albums.
        """
        return 1 + max((chain(child) for child in edges.get(album, ())), default=0)

    return max(chain(album) for album in albums)


def _public_ids(path: Path) -> dict[str, str]:
    """Read the public ID of every user album.

    Args:
        path: The output library file.

    Returns:
        By album name, its public ID.
    """
    conn = db.open_at(str(path))
    try:
        rows = readmodels.album_rows(conn)
        return {str(row.name): row.public_id for row in rows if row.type != "system"}
    finally:
        conn.close()


# --- 1. depth and cycles -----------------------------------------------------------------------


def test_levels_4_2_1_build_seven_albums_and_the_big_one(base_db: Path, tmp_path: Path) -> None:
    """Breaks if a level's album count or the names are off, or the big album is missing."""
    albums = _read(_build(base_db, tmp_path / "out", [4, 2, 1]))

    assert sorted(albums) == [
        "d3-L1-001",
        "d3-L1-002",
        "d3-L1-003",
        "d3-L1-004",
        "d3-L2-001",
        "d3-L2-002",
        "d3-L3-001",
        "d3-big",
    ]


def test_levels_4_2_1_make_a_three_album_chain(base_db: Path, tmp_path: Path) -> None:
    """Breaks if levels are reversed or skipped: the longest chain is the depth, 3."""
    conn = db.open_at(str(_build(base_db, tmp_path / "out", [4, 2, 1])))
    try:
        edges = album_repo.dependency_edges(conn)
        users = [row.id for row in readmodels.album_rows(conn) if row.type != "system"]
        assert _longest_chain(edges, users) == 3
    finally:
        conn.close()


def test_levels_4_2_1_have_no_cycle(base_db: Path, tmp_path: Path) -> None:
    """Breaks if a level points at its own level or upwards (a cycle in the saved graph)."""
    conn = db.open_at(str(_build(base_db, tmp_path / "out", [4, 2, 1])))
    try:
        edges = album_repo.dependency_edges(conn)
        cycles = [find_cycle(edges, album, edges.get(album, [])) for album in edges]
        assert cycles == [None] * len(edges)
    finally:
        conn.close()


# --- 2. members per album and kind -------------------------------------------------------------


def test_bottom_albums_hold_20_pictures_3_leaf_folders_and_1_second_level_folder(
    base_db: Path, tmp_path: Path
) -> None:
    """Breaks if member kinds are swapped, counts are off or a member is given twice."""
    albums = _read(_build(base_db, tmp_path / "out", [4, 2, 1]))

    bottoms = [_kinds(albums[f"d3-L1-00{n}"]) for n in (1, 2, 3, 4)]
    assert bottoms == [collections.Counter({"picture": 20, "leaf": 3, "mid": 1})] * 4


def test_upper_albums_hold_3_member_albums_and_5_pictures(base_db: Path, tmp_path: Path) -> None:
    """Breaks if upper albums get bottom-level members or the wrong counts."""
    albums = _read(_build(base_db, tmp_path / "out", [4, 2, 1]))

    uppers = [_kinds(albums[name]) for name in ("d3-L2-001", "d3-L2-002")]
    assert uppers == [collections.Counter({"album": 3, "picture": 5})] * 2


def test_an_album_above_a_level_of_two_takes_both_and_no_repeat(
    base_db: Path, tmp_path: Path
) -> None:
    """Breaks if fewer than 3 albums below are repeated or dropped: the top takes the 2 there."""
    albums = _read(_build(base_db, tmp_path / "out", [4, 2, 1]))

    assert _kinds(albums["d3-L3-001"]) == collections.Counter({"album": 2, "picture": 5})


def test_picture_members_are_representative_records_of_the_measured_source(
    base_db: Path, tmp_path: Path
) -> None:
    """Breaks if members come from the outer Source's older records or from another Source."""
    conn = sqlite3.connect(str(_build(base_db, tmp_path / "out", [4, 2, 1])))
    try:
        owners = conn.execute(
            "SELECT DISTINCT p.source_root FROM album_member AS m"
            " JOIN picture AS p ON p.id = m.picture_id"
        ).fetchall()
    finally:
        conn.close()

    assert owners == [(ROOT,)]


def test_custom_layout_numbers_set_the_member_counts(base_db: Path, tmp_path: Path) -> None:
    """Breaks if a layout option is ignored for the R19 default."""
    out = _build(
        base_db,
        tmp_path / "out",
        [2, 1],
        bottom_pictures=2,
        bottom_leaf_folders=1,
        bottom_mid_folders=0,
        upper_albums=1,
        upper_pictures=0,
    )
    albums = _read(out)

    assert [_kinds(albums[name]) for name in ("d2-L1-001", "d2-L1-002")] == [
        collections.Counter({"picture": 2, "leaf": 1})
    ] * 2
    assert albums["d2-L2-001"] == [("album", "d2-L1-001")]


# --- 3. round-robin wiring ---------------------------------------------------------------------


def _member_albums(albums: Albums, name: str) -> list[str]:
    """List an album's member albums in stored order.

    Args:
        albums: The albums read back.
        name: The album.

    Returns:
        The member album names.
    """
    return [value for kind, value in albums[name] if kind == "album"]


def test_round_robin_wiring_of_levels_4_2_1(base_db: Path, tmp_path: Path) -> None:
    """Breaks if the wiring is off by one or does not wrap around the level below."""
    albums = _read(_build(base_db, tmp_path / "out", [4, 2, 1]))

    assert {name: _member_albums(albums, name) for name in ("d3-L2-001", "d3-L2-002")} == {
        "d3-L2-001": ["d3-L1-001", "d3-L1-002", "d3-L1-003"],
        "d3-L2-002": ["d3-L1-004", "d3-L1-001", "d3-L1-002"],
    }
    assert _member_albums(albums, "d3-L3-001") == ["d3-L2-001", "d3-L2-002"]


def test_round_robin_wiring_of_levels_5_2(base_db: Path, tmp_path: Path) -> None:
    """Breaks if album j does not start at 3j of the level below (mod its size)."""
    albums = _read(_build(base_db, tmp_path / "out", [5, 2]))

    assert _member_albums(albums, "d2-L2-001") == ["d2-L1-001", "d2-L1-002", "d2-L1-003"]
    assert _member_albums(albums, "d2-L2-002") == ["d2-L1-004", "d2-L1-005", "d2-L1-001"]


# --- 4. the big album and the empty-album rule -------------------------------------------------


def test_big_album_is_the_source_root_folder_alone(base_db: Path, tmp_path: Path) -> None:
    """Breaks if the big album gets another folder or more members."""
    albums = _read(_build(base_db, tmp_path / "out", [4, 2, 1]))

    assert albums["d3-big"] == [("folder", ROOT)]


def test_every_album_has_pictures_and_none_was_deleted(base_db: Path, tmp_path: Path) -> None:
    """Breaks if an album is saved empty (the default "delete empty albums" would delete it)."""
    conn = db.open_at(str(_build(base_db, tmp_path / "out", [4, 2, 1])))
    try:
        users = [row for row in readmodels.album_rows(conn) if row.type != "system"]
        counts = {
            str(row.name): len(album_repo.expand_standard(conn, [ROOT], row.id)) for row in users
        }
    finally:
        conn.close()

    assert len(counts) == 8
    assert counts["d3-big"] == 25
    assert min(counts.values()) > 0


# --- 5. determinism ----------------------------------------------------------------------------


def test_the_same_seed_gives_the_same_members(base_db: Path, tmp_path: Path) -> None:
    """Breaks if the members depend on anything but the seed (such as set order)."""
    first = _read(_build(base_db, tmp_path / "a", [4, 2, 1], seed=3))
    second = _read(_build(base_db, tmp_path / "b", [4, 2, 1], seed=3))

    assert first == second


def test_another_seed_gives_other_members(base_db: Path, tmp_path: Path) -> None:
    """Breaks if the seed is ignored."""
    first = _read(_build(base_db, tmp_path / "a", [4, 2, 1], seed=3))
    second = _read(_build(base_db, tmp_path / "b", [4, 2, 1], seed=4))

    assert first != second


# --- 6. files ----------------------------------------------------------------------------------


def test_the_base_library_is_not_changed(base_db: Path, tmp_path: Path) -> None:
    """Breaks if the tool opens the device copy for writing instead of copying it."""
    before = base_db.read_bytes()

    _build(base_db, tmp_path / "out", [4, 2, 1])

    assert base_db.read_bytes() == before
    assert sorted(p.name for p in base_db.parent.iterdir()) == ["MyPictures.db"]


def test_a_base_library_with_a_write_ahead_log_is_refused(base_db: Path, tmp_path: Path) -> None:
    """Breaks if a copy taken while Kodi ran (unmerged WAL) is used: it would miss data."""
    Path(f"{base_db}-wal").write_bytes(b"\x37\x7f\x06\x82")

    with pytest.raises(ValueError, match="-wal"):
        _build(base_db, tmp_path / "out", [4, 2, 1])

    assert not (tmp_path / "out").exists()


def test_an_empty_write_ahead_log_is_accepted(base_db: Path, tmp_path: Path) -> None:
    """Breaks if an empty ``-wal`` (all merged) is refused like a non-empty one."""
    Path(f"{base_db}-wal").write_bytes(b"")

    assert _build(base_db, tmp_path / "out", [2, 1]).is_file()


def test_an_unrelated_directory_is_refused_and_left_alone(base_db: Path, tmp_path: Path) -> None:
    """Breaks if ``--force`` clears a directory this tool did not write."""
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("mine", encoding="utf-8")

    with pytest.raises(make_albums.OutputNotEmpty):
        make_albums.build(base_db, out, ROOT, [Layout((2, 1))], 7, force=True)

    assert sorted(p.name for p in out.iterdir()) == ["keep.txt"]


def test_an_earlier_output_is_refused_without_force(base_db: Path, tmp_path: Path) -> None:
    """Breaks if an earlier output is overwritten without ``--force``."""
    _build(base_db, tmp_path / "out", [2, 1])

    with pytest.raises(make_albums.OutputNotEmpty):
        _build(base_db, tmp_path / "out", [2, 1])


def test_force_replaces_an_earlier_output(base_db: Path, tmp_path: Path) -> None:
    """Breaks if ``--force`` does not clear the earlier output first."""
    out = tmp_path / "out"
    make_albums.build(base_db, out, ROOT, [Layout((4, 2, 1))], 7)

    make_albums.build(base_db, out, ROOT, [Layout((2, 1))], 7, force=True)

    assert sorted(p.name for p in out.iterdir()) == [
        ".picturelib-perf-albums.json",
        "MyPictures-d2.db",
    ]


def test_each_output_is_one_sound_library_file(base_db: Path, tmp_path: Path) -> None:
    """Breaks if a WAL or the fake profile is left behind, or a copy is damaged."""
    out = tmp_path / "out"
    make_albums.build(base_db, out, ROOT, [Layout((2, 1)), Layout((1,))], 7)

    assert sorted(p.name for p in out.iterdir()) == [
        ".picturelib-perf-albums.json",
        "MyPictures-d1.db",
        "MyPictures-d2.db",
    ]
    for name in ("MyPictures-d1.db", "MyPictures-d2.db"):
        plain = sqlite3.connect(str(out / name))
        try:
            assert plain.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        finally:
            plain.close()
        db.open_at(str(out / name)).close()


# --- errors in the library ---------------------------------------------------------------------


def test_a_source_without_pictures_is_refused(base_db: Path, tmp_path: Path) -> None:
    """Breaks if an unknown Source root builds albums that are all empty."""
    with pytest.raises(ValueError, match="no pictures"):
        make_albums.build(base_db, tmp_path / "out", "/m/none", [Layout((2, 1))], 7)


@pytest.mark.parametrize(
    "layout",
    [
        {"bottom_pictures": 26},
        {"upper_pictures": 26},
        {"bottom_leaf_folders": 7},
        {"bottom_mid_folders": 3},
    ],
)
def test_a_layout_the_library_cannot_fill_is_refused(
    base_db: Path, tmp_path: Path, layout: dict[str, int]
) -> None:
    """Breaks if an album silently gets fewer distinct members than asked (25, 6 and 2 exist)."""
    with pytest.raises(ValueError, match="only"):
        _build(base_db, tmp_path / "out", [2, 1], **layout)


def test_the_last_picture_and_folder_counts_that_fit_are_accepted(
    base_db: Path, tmp_path: Path
) -> None:
    """Breaks if the size check is off by one: 25 pictures, 6 leaves and 2 mids all fit."""
    out = _build(
        base_db,
        tmp_path / "out",
        [1],
        bottom_pictures=25,
        bottom_leaf_folders=6,
        bottom_mid_folders=2,
    )

    assert _kinds(_read(out)["d1-L1-001"]) == collections.Counter(
        {"picture": 25, "leaf": 6, "mid": 2}
    )


# --- R19 counts --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("depth", "pictures", "folders", "member_albums"),
    [(1, 2000, 401, 0), (3, 1400, 241, 120), (5, 1100, 161, 180)],
)
def test_r19_depths_have_the_r19_member_counts(
    base_db: Path, tmp_path: Path, depth: int, pictures: int, folders: int, member_albums: int
) -> None:
    """Breaks if the R19 level table or the default layout numbers drift from research R19."""
    arguments = [str(base_db), str(tmp_path / "out"), "--source-root", ROOT]

    assert make_albums.main([*arguments, "--depths", str(depth)]) == 0
    conn = sqlite3.connect(str(tmp_path / "out" / f"MyPictures-d{depth}.db"))
    try:
        (albums,) = conn.execute("SELECT count(*) FROM album WHERE type <> 'system'").fetchone()
        counts = conn.execute(
            "SELECT count(picture_id), count(folder_path), count(member_album_id) FROM album_member"
        ).fetchone()
    finally:
        conn.close()

    assert (albums, *counts) == (101, pictures, folders, member_albums)


# --- summary and URLs --------------------------------------------------------------------------


def test_the_summary_reports_the_built_albums(base_db: Path, tmp_path: Path) -> None:
    """Breaks if a summary field counts the wrong thing (hand count for levels 4, 2, 1)."""
    (summary,) = make_albums.build(base_db, tmp_path / "out", ROOT, [Layout((4, 2, 1))], 7)
    ids = _public_ids(summary.path)
    conn = db.open_at(str(summary.path))
    try:
        top = readmodels.album_row(conn, ids["d3-L3-001"])
        assert top is not None
        top_count = len(album_repo.expand_standard(conn, [ROOT], top.id))
    finally:
        conn.close()

    # Pictures 4 x 20 + 2 x 5 + 5; folders 4 x 4 + 1 (big); member albums 2 x 3 + 2.
    assert summary == make_albums.Summary(
        summary.path, 3, 8, 95, 17, 8, 3, ids["d3-L3-001"], top_count, ids["d3-big"], 25
    )


def test_printed_urls_carry_the_real_public_ids(
    base_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Breaks if a URL names the wrong album (top or big) or drops ``limit=20`` or the album list.

    The album list is the All albums node, ``id=system.all-albums``: the plain ``/v1/albums``
    lists the album nodes and the user albums, not the system albums (T217a).
    """
    out = tmp_path / "out"

    status = make_albums.main([str(base_db), str(out), "--source-root", ROOT, "--levels", "2,1"])

    ids = _public_ids(out / "MyPictures-d2.db")
    top, big = ids["d2-L2-001"], ids["d2-big"]
    printed = [line.strip() for line in capsys.readouterr().out.splitlines()]
    assert status == 0
    assert [line for line in printed if line.startswith("plugin://")] == [
        "plugin://script.picturelib/v1/albums?id=system.all-albums",
        f"plugin://script.picturelib/v1/albums?id={top}&limit=20",
        f"plugin://script.picturelib/v1/albums?id={big}&limit=20",
        f"plugin://script.picturelib/v1/albums?id={top}",
        f"plugin://script.picturelib/v1/albums?id={big}",
    ]


# --- 7. command line ---------------------------------------------------------------------------


def test_depths_and_levels_together_are_refused(
    base_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Breaks if ``--levels`` silently wins over ``--depths`` (or the other way round)."""
    arguments = [str(base_db), str(tmp_path / "out"), "--source-root", ROOT]

    with pytest.raises(SystemExit) as exited:
        make_albums.main([*arguments, "--depths", "3", "--levels", "2,1"])

    assert exited.value.code == 2
    assert not (tmp_path / "out").exists()


def test_credentials_in_the_source_root_are_refused(
    base_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Breaks if a Source root with ``user:pass@`` is accepted (constitution III)."""
    status = make_albums.main(
        [str(base_db), str(tmp_path / "out"), "--source-root", "smb://u:pw@nas/perf"]
    )

    captured = capsys.readouterr()
    assert status == 1
    assert "credentials" in captured.err
    assert "pw" not in captured.err + captured.out
    assert not (tmp_path / "out").exists()


def test_an_unknown_depth_is_refused_with_the_supported_ones(
    base_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Breaks if a depth without an R19 level table is accepted."""
    with pytest.raises(SystemExit) as exited:
        make_albums.main(
            [str(base_db), str(tmp_path / "out"), "--source-root", ROOT, "--depths", "1,2"]
        )

    assert exited.value.code == 2
    assert "1, 3, 5" in capsys.readouterr().err


@pytest.mark.parametrize("levels", ["2,0", "", "2,x", "-1"])
def test_malformed_levels_are_refused(
    base_db: Path, tmp_path: Path, levels: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Breaks if a level without albums (or no level) is accepted."""
    with pytest.raises(SystemExit) as exited:
        make_albums.main(
            [str(base_db), str(tmp_path / "out"), "--source-root", ROOT, f"--levels={levels}"]
        )

    assert exited.value.code == 2


def test_upper_levels_without_member_albums_are_refused(
    base_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Breaks if ``--upper-albums 0`` builds unchained levels, so the depth would be wrong."""
    status = make_albums.main(
        [str(base_db), str(tmp_path / "out"), "--source-root", ROOT, "--levels", "2,1"]
        + ["--upper-albums", "0"]
    )

    assert status == 1
    assert "--upper-albums" in capsys.readouterr().err


def test_the_command_line_runs_with_an_isolated_python(base_db: Path, tmp_path: Path) -> None:
    """Breaks if the tool needs ``PYTHONPATH`` or the script directory (it runs with ``-I``)."""
    out = tmp_path / "out"

    result = subprocess.run(
        [sys.executable, "-I", str(MAKE_ALBUMS), str(base_db), str(out)]
        + ["--source-root", ROOT, "--levels", "2,1"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert sorted(_read(out / "MyPictures-d2.db")) == [
        "d2-L1-001",
        "d2-L1-002",
        "d2-L2-001",
        "d2-big",
    ]


def test_help_tells_to_close_kodi_and_names_the_outputs() -> None:
    """Breaks if ``--help`` fails or loses the copy procedure and the output names."""
    result = subprocess.run(
        [sys.executable, "-I", str(MAKE_ALBUMS), "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0
    assert "Kodi" in result.stdout
    assert "closed" in result.stdout
    assert "MyPictures-d<D>.db" in result.stdout


# --- inputs refused before anything is written -------------------------------------------------


def test_a_missing_base_library_is_refused(tmp_path: Path) -> None:
    """Breaks if a wrong ``BASE_DB`` path gets as far as creating the output directory."""
    with pytest.raises(ValueError, match="not a file"):
        make_albums.build(tmp_path / "missing.db", tmp_path / "out", ROOT, [Layout((1,))], 7)

    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "layout",
    [
        Layout(()),
        Layout((2, 0)),
        Layout((1,), bottom_pictures=-1),
        Layout((2, 1), upper_pictures=-1),
        Layout((1,), bottom_pictures=0, bottom_leaf_folders=0, bottom_mid_folders=0),
    ],
)
def test_a_layout_that_cannot_be_built_is_refused(
    base_db: Path, tmp_path: Path, layout: Layout
) -> None:
    """Breaks if no level, an empty level, a negative count or empty bottom albums get through."""
    with pytest.raises(ValueError):
        make_albums.build(base_db, tmp_path / "out", ROOT, [layout], 7)

    assert not (tmp_path / "out").exists()


def test_a_negative_count_option_is_refused_as_a_usage_error(
    base_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Breaks if ``--bottom-pictures -1`` is taken as a count instead of a usage error."""
    with pytest.raises(SystemExit) as exited:
        make_albums.main(
            [str(base_db), str(tmp_path / "out"), "--source-root", ROOT, "--bottom-pictures=-1"]
        )

    assert exited.value.code == 2
