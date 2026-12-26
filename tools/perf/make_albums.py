"""Build the nested standard albums of the stage-2 performance PoC (tasks T100, research R19).

R19 addendum 2026-11-25 fixes the albums: per depth (1, 3 or 5) one library file with 101 user
albums, 100 in the depth's levels and one "big" album. Run it with any Python 3.8 or later::

    python3 -I tools/perf/make_albums.py BASE_DB OUT_DIR --source-root KEY [--depths 1,3,5]
    python3 -I tools/perf/make_albums.py BASE_DB OUT_DIR --source-root KEY --levels 4,2,1

Copy the library with Kodi closed and put it back the same way:

1. Close Kodi on the measurement device, so its write-ahead log is merged into the file.
2. Copy the one file ``userdata/addon_data/script.picturelib/MyPictures.db`` of the profile to
   ``BASE_DB``. Never point the tool at the profile's own file. A non-empty ``BASE_DB-wal`` next
   to the copy is refused: the copy was taken while Kodi ran and misses data.
3. Run this tool. It writes ``OUT_DIR/MyPictures-d<D>.db`` per depth ``D``.
4. To measure a depth: with Kodi closed, copy ``MyPictures-d<D>.db`` over the profile's
   ``MyPictures.db``, delete ``MyPictures.db-wal`` and ``MyPictures.db-shm`` there, start Kodi.
5. To restore the profile: with Kodi closed, copy ``BASE_DB`` back the same way.

The albums are saved with the add-on's own album save service
(``library.albums.save_standard``), so names, positions, the cycle and member checks and the
"delete empty albums" rule (on, its default) are those of real use. The service runs on the
hand-written Kodi fakes of ``tests/fakes``: a fake profile, removed at the end, holds a
``sources.xml`` with the one Source of ``--source-root``.

- Levels are listed bottom level first; ``--depths`` takes them from :data:`DEPTH_LEVELS`,
  ``--levels`` gives one custom layout. Albums are named ``d<D>-L<level>-<nnn>`` (``nnn`` from
  001 within the level) and ``d<D>-big``, have no poster, and are saved bottom level first in
  name order, the big album last.
- A bottom-level album has ``--bottom-pictures`` pictures, ``--bottom-leaf-folders`` leaf folders
  (folders that hold pictures directly) and ``--bottom-mid-folders`` second-level folders
  (parents of leaf folders); the root itself is neither. An upper-level album has
  ``--upper-albums`` member albums and ``--upper-pictures`` pictures. Album ``j`` (from 0) of a
  level takes the albums ``a*j + k`` (``k`` from 0, ``a`` = ``--upper-albums``) of the level
  below, modulo its size, so every album below is used and some by two parents. A level below
  with fewer than ``a`` albums gives each album above all of them, each once: a member list
  never repeats an album. Member albums come before the pictures.
- The big album has one member, the Source root folder, so it holds every picture.
- Pictures are the Source's representative records (what the album expansion lists), folders
  derive from their identity keys. A seeded generator picks them, distinct within one album
  and repeated across albums; each output file starts from ``--seed``. Public IDs are new UUIDs.
- At the end it prints per depth the album and member counts, the longest member-album chain,
  the result counts of the first top-level album and of the big album, and the URLs for
  ``tools/perf/measure.py lookup``.

``BASE_DB`` is copied, never opened. ``OUT_DIR`` must be missing (its parent must exist) or empty.
``--force`` replaces an earlier output of this tool, recognised by its marker file
:data:`MARKER`; any other non-empty directory is refused and left alone. Nothing is written
outside ``OUT_DIR``; a file is built as ``MyPictures-d<D>.db.part`` and renamed when done.

This tool is not packaged and the add-on does not import it.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import json
import random
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Iterator, Mapping, NamedTuple, Sequence
from xml.sax.saxutils import escape

REPOSITORY = Path(__file__).resolve().parents[2]
"""The add-on root: this file is ``tools/perf/make_albums.py`` in it."""

if __name__ == "__main__":
    sys.dont_write_bytecode = True  # leave no __pycache__ in the repository
for _path in (REPOSITORY, REPOSITORY / "tests" / "fakes", REPOSITORY / "resources" / "lib"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import fakekodi  # noqa: E402
from picturelib.domain import paths  # noqa: E402
from picturelib.domain.albums import Folder, Member, MemberAlbum, Picture  # noqa: E402
from picturelib.library import albums  # noqa: E402
from picturelib.storage import albums as album_repo  # noqa: E402
from picturelib.storage import db, readmodels  # noqa: E402

from tools.perf import measure  # noqa: E402

MARKER = ".picturelib-perf-albums.json"
DEPTH_LEVELS: dict[int, tuple[int, ...]] = {1: (100,), 3: (60, 30, 10), 5: (40, 30, 15, 10, 5)}
"""Albums per level, bottom level first, by depth (R19 addendum 2026-11-25)."""
DEFAULT_SEED = 20261110


class Layout(NamedTuple):
    """The albums of one output file; the defaults are the R19 numbers.

    Attributes:
        levels: Albums per level, bottom level first; the depth is its length.
        bottom_pictures: Picture members of a bottom-level album.
        bottom_leaf_folders: Leaf folder members of a bottom-level album.
        bottom_mid_folders: Second-level folder members of a bottom-level album.
        upper_albums: Member albums of an upper-level album, at most the size of the level below.
        upper_pictures: Picture members of an upper-level album.
    """

    levels: tuple[int, ...]
    bottom_pictures: int = 20
    bottom_leaf_folders: int = 3
    bottom_mid_folders: int = 1
    upper_albums: int = 3
    upper_pictures: int = 5


class Summary(NamedTuple):
    """What one output file holds.

    Attributes:
        path: The output file.
        depth: The depth.
        albums: User albums.
        pictures: Picture members, over all albums.
        folders: Folder members, over all albums.
        member_albums: Member albums, over all albums.
        longest_chain: Albums in the longest member-album chain.
        top_id: The public ID of the first top-level album, ``d<D>-L<D>-001``.
        top_count: Its result count with the Source.
        big_id: The public ID of the big album.
        big_count: Its result count with the Source.
    """

    path: Path
    depth: int
    albums: int
    pictures: int
    folders: int
    member_albums: int
    longest_chain: int
    top_id: str
    top_count: int
    big_id: str
    big_count: int


class OutputNotEmpty(Exception):
    """The output directory holds files that this run must not replace."""


class _Population(NamedTuple):
    """What the albums pick their members from, in a fixed order.

    Attributes:
        pictures: The Source's representative records, in natural path order.
        leaves: The folders that hold pictures directly, below the root, sorted.
        mids: The parents of leaf folders, below the root, sorted.
    """

    pictures: list[Picture]
    leaves: list[str]
    mids: list[str]


def _check_inputs(base_db: Path, source_root: str, layouts: Sequence[Layout]) -> None:
    """Check everything that needs no output before anything is written.

    Args:
        base_db: The device library copy.
        source_root: The Source root's identity key.
        layouts: The layouts.

    Raises:
        ValueError: If the root has credentials, the copy is missing or has an unmerged
            write-ahead log, or a layout cannot be built.
    """
    if paths.strip_credentials(source_root) != source_root:
        raise ValueError(
            "--source-root has credentials in it: give the identity key, without user:pass@"
            " (constitution III)"
        )
    if not base_db.is_file():
        raise ValueError(f"{base_db} is not a file")
    wal = Path(f"{base_db}-wal")
    if wal.is_file() and wal.stat().st_size > 0:
        raise ValueError(
            f"{wal} is not empty: the copy was taken while Kodi ran; copy MyPictures.db again"
            " with Kodi closed"
        )
    for layout in layouts:
        _check_layout(layout)


def _check_layout(layout: Layout) -> None:
    """Refuse a layout whose albums could be empty or not chained.

    Args:
        layout: The layout.

    Raises:
        ValueError: If a level has no album, a count is negative, a bottom-level album has no
            member, or upper levels have no member albums.
    """
    if not layout.levels or min(layout.levels) < 1:
        raise ValueError("every level needs at least one album")
    if min(layout[1:]) < 0:
        raise ValueError("member counts cannot be negative")
    if layout.bottom_pictures + layout.bottom_leaf_folders + layout.bottom_mid_folders < 1:
        raise ValueError("bottom-level albums need at least one member")
    if len(layout.levels) > 1 and layout.upper_albums < 1:
        raise ValueError("--upper-albums must be at least 1 when there are upper levels")


def _prepare(out_dir: Path, force: bool) -> None:
    """Make the output directory ready: create it, or clear an earlier output of this tool.

    Args:
        out_dir: The output directory.
        force: Whether an earlier output of this tool may be replaced.

    Raises:
        OutputNotEmpty: If the directory holds files this run must not replace.
        OSError: If its parent does not exist or it is not a directory.
    """
    if out_dir.is_dir() and any(out_dir.iterdir()):
        if not (force and (out_dir / MARKER).is_file()):
            hint = " (--force replaces only an earlier output of this tool)" if force else ""
            raise OutputNotEmpty(f"{out_dir} is not empty{hint}")
        shutil.rmtree(out_dir)
    out_dir.mkdir(exist_ok=True)
    marker = {"tool": "tools/perf/make_albums.py", "version": 1}
    (out_dir / MARKER).write_text(json.dumps(marker) + "\n", encoding="utf-8")


def _sources_xml(source_root: str) -> str:
    """Build ``sources.xml`` with one picture Source at the root.

    Args:
        source_root: The Source root's identity key.

    Returns:
        The file text; the path ends in one ``/``, as Kodi writes it.
    """
    return (
        "<sources>\n    <pictures>\n        <source>\n            <name>perf</name>\n"
        f'            <path pathversion="1">{escape(source_root + "/")}</path>\n'
        "        </source>\n    </pictures>\n</sources>\n"
    )


@contextlib.contextmanager
def _fake_kodi(out_dir: Path, source_root: str) -> Iterator[None]:
    """Run the block on a fresh fake Kodi whose profile lists the one Source.

    The settings are the add-on's defaults (``delete_empty_albums`` on).

    Args:
        out_dir: The output directory; the fake profile lives below it until the block ends.
        source_root: The Source root's identity key.

    Yields:
        Nothing.
    """
    root = Path(tempfile.mkdtemp(prefix=".fake-kodi-", dir=str(out_dir)))
    try:
        fakekodi.reset(root)
        sources = fakekodi.state.special["profile"] / "sources.xml"
        sources.write_text(_sources_xml(source_root), encoding="utf-8")
        yield
    finally:
        shutil.rmtree(root)


def _parent(key: str) -> str:
    """Give the identity key of a key's folder.

    Args:
        key: An identity key.

    Returns:
        Everything before its last ``/``.
    """
    return key.rpartition("/")[0]


def _population(conn: db.Connection, source_root: str) -> _Population:
    """Read what the albums pick from, as the album expansion lists it.

    Args:
        conn: The output library.
        source_root: The Source root's identity key.

    Returns:
        The pictures, leaf folders and second-level folders of the Source.
    """
    ids = album_repo.expand_standard(conn, [source_root], 0, [Folder(source_root)])
    rows = readmodels.picture_rows(conn, ids, readmodels.LocationMode.OFF)
    pictures = [Picture(row.id, row.identity_key) for row in rows]
    leaves = sorted({_parent(p.identity_key) for p in pictures} - {source_root})
    parents = {_parent(leaf) for leaf in leaves}
    mids = sorted(key for key in parents if paths.is_under(source_root, key))
    return _Population(pictures, leaves, mids)


def _check_population(population: _Population, layout: Layout) -> None:
    """Refuse a layout whose albums the Source cannot fill with distinct members.

    Args:
        population: What the Source has.
        layout: The layout.

    Raises:
        ValueError: If the Source has no pictures or too few pictures or folders.
    """
    if not population.pictures:
        raise ValueError("the Source has no pictures in the library (check --source-root)")
    upper = layout.upper_pictures if len(layout.levels) > 1 else 0
    for wanted, have, what in (
        (max(layout.bottom_pictures, upper), len(population.pictures), "pictures"),
        (layout.bottom_leaf_folders, len(population.leaves), "leaf folders"),
        (layout.bottom_mid_folders, len(population.mids), "second-level folders"),
    ):
        if wanted > have:
            raise ValueError(f"an album needs {wanted} {what}, the Source has only {have}")


def _wiring(below: int, count: int, number: int) -> list[int]:
    """Give the member albums of one upper-level album, round robin over the level below.

    Args:
        below: The number of albums in the level below.
        count: Member albums per album (``--upper-albums``).
        number: The album's index in its level, from 0.

    Returns:
        Indexes into the level below, from 0: ``count * number + k`` modulo ``below``, for
        ``k`` below ``count`` and below ``below``, so none repeats.
    """
    return [(count * number + k) % below for k in range(min(count, below))]


def _save(conn: db.Connection, name: str, members: Sequence[Member]) -> int:
    """Save a new standard album with the add-on's service.

    Args:
        conn: The output library.
        name: The album name.
        members: Its members.

    Returns:
        Its internal ID.
    """
    public_id = albums.save_standard(conn, None, name, None, members).public_id
    row = readmodels.album_row(conn, public_id)
    return 0 if row is None else row.id


def _bottom_members(layout: Layout, population: _Population, rng: random.Random) -> list[Member]:
    """Pick a bottom-level album's members: pictures, leaf folders, second-level folders.

    Args:
        layout: The layout.
        population: What the Source has.
        rng: The seeded generator.

    Returns:
        The members, each once.
    """
    members: list[Member] = list(rng.sample(population.pictures, layout.bottom_pictures))
    members += [Folder(f) for f in rng.sample(population.leaves, layout.bottom_leaf_folders)]
    members += [Folder(f) for f in rng.sample(population.mids, layout.bottom_mid_folders)]
    return members


def _save_levels(
    conn: db.Connection, layout: Layout, population: _Population, rng: random.Random
) -> int:
    """Save the albums of every level, bottom level first.

    Args:
        conn: The output library.
        layout: The layout.
        population: What the Source has.
        rng: The seeded generator.

    Returns:
        The internal ID of the first top-level album.
    """
    depth = len(layout.levels)
    below: list[int] = []
    for level, size in enumerate(layout.levels, start=1):
        saved: list[int] = []
        for number in range(size):
            if level == 1:
                members = _bottom_members(layout, population, rng)
            else:
                wired = _wiring(len(below), layout.upper_albums, number)
                members = [MemberAlbum(below[index]) for index in wired]
                members += rng.sample(population.pictures, layout.upper_pictures)
            saved.append(_save(conn, f"d{depth}-L{level}-{number + 1:03d}", members))
        below = saved
    return below[0]


def _longest_chain(edges: Mapping[int, Sequence[int]], album_ids: Sequence[int]) -> int:
    """Count the albums of the longest member-album chain.

    Args:
        edges: The dependency graph, without cycles.
        album_ids: Every user album.

    Returns:
        The length in albums; 1 when no album has member albums, 0 without albums.
    """
    lengths: dict[int, int] = {}

    def length(album_id: int) -> int:
        """Give the longest chain from an album down.

        Args:
            album_id: The album.

        Returns:
            Its length in albums.
        """
        if album_id not in lengths:
            below = [length(child) for child in edges.get(album_id, ())]
            lengths[album_id] = 1 + max(below, default=0)
        return lengths[album_id]

    return max((length(album_id) for album_id in album_ids), default=0)


def _summarize(
    conn: db.Connection, path: Path, source_root: str, depth: int, top: int, big: int
) -> Summary:
    """Count what an output file holds.

    Args:
        conn: The output library.
        path: The output file.
        source_root: The Source root's identity key.
        depth: The depth.
        top: The internal ID of the first top-level album.
        big: The internal ID of the big album.

    Returns:
        The summary.
    """
    rows = [row for row in readmodels.album_rows(conn) if row.type != "system"]
    kinds = collections.Counter(
        type(member) for row in rows for member in album_repo.members(conn, row.id)
    )
    chain = _longest_chain(album_repo.dependency_edges(conn), [row.id for row in rows])
    by_id = {row.id: row.public_id for row in rows}
    top_count, big_count = (
        len(album_repo.expand_standard(conn, [source_root], album_id)) for album_id in (top, big)
    )
    return Summary(
        path,
        depth,
        len(rows),
        kinds[Picture],
        kinds[Folder],
        kinds[MemberAlbum],
        chain,
        by_id[top],
        top_count,
        by_id[big],
        big_count,
    )


def _build_one(
    base_db: Path, out_dir: Path, source_root: str, layout: Layout, seed: int
) -> Summary:
    """Build one output file: a copy of the base library with one layout's albums.

    Args:
        base_db: The device library copy.
        out_dir: The output directory.
        source_root: The Source root's identity key.
        layout: The layout.
        seed: The random seed.

    Returns:
        Its summary.

    Raises:
        ValueError: If the Source cannot fill the layout.
    """
    depth = len(layout.levels)
    final = out_dir / f"MyPictures-d{depth}.db"
    part = out_dir / f"{final.name}.part"
    shutil.copyfile(str(base_db), str(part))
    conn = db.open_at(str(part))
    try:
        population = _population(conn, source_root)
        _check_population(population, layout)
        top = _save_levels(conn, layout, population, random.Random(seed))
        big = _save(conn, f"d{depth}-big", [Folder(source_root)])
        summary = _summarize(conn, final, source_root, depth, top, big)
    finally:
        conn.close()
    part.replace(final)
    return summary


def build(
    base_db: Path,
    out_dir: Path,
    source_root: str,
    layouts: Sequence[Layout],
    seed: int,
    force: bool = False,
) -> list[Summary]:
    """Build one output file per layout, ``OUT_DIR/MyPictures-d<D>.db``.

    Args:
        base_db: The device library copy; copied, never opened.
        out_dir: A missing or empty directory; its parent must exist.
        source_root: The identity key of the measured Source root, without credentials.
        layouts: One per output file, each of another depth.
        seed: The random seed each output file starts from.
        force: Replace an earlier output of this tool in ``out_dir``.

    Returns:
        One summary per output file, in the order of ``layouts``.

    Raises:
        ValueError: If an input cannot be used or the Source cannot fill a layout.
        OutputNotEmpty: If ``out_dir`` holds files this run must not replace.
        OSError: If ``out_dir`` cannot be created.
    """
    _check_inputs(base_db, source_root, layouts)
    out_dir = out_dir.resolve()
    _prepare(out_dir, force)
    with _fake_kodi(out_dir, source_root):
        return [_build_one(base_db, out_dir, source_root, layout, seed) for layout in layouts]


def lookup_urls(summary: Summary) -> list[str]:
    """Give the R19 lookup URLs of one output file, in the order of the R19 table.

    Args:
        summary: The output file's summary.

    Returns:
        The album list (the All albums node, ``id=system.all-albums``: the plain ``/v1/albums``
        lists the album nodes and the user albums), then the top and the big album with
        ``limit=20``, then both without.
    """
    queries = (
        "albums?id=system.all-albums",
        f"albums?id={summary.top_id}&limit=20",
        f"albums?id={summary.big_id}&limit=20",
        f"albums?id={summary.top_id}",
        f"albums?id={summary.big_id}",
    )
    return [measure.PLUGIN + query for query in queries]


def describe(summary: Summary) -> str:
    """Describe one output file for the terminal.

    Args:
        summary: Its summary.

    Returns:
        The text: counts, then the lookup URLs one per line.
    """
    lines = [
        f"{summary.path}: depth {summary.depth}, {summary.albums} user albums",
        f"  members: {summary.pictures} pictures, {summary.folders} folders,"
        f" {summary.member_albums} albums",
        f"  longest member-album chain (albums): {summary.longest_chain}",
        f"  results: d{summary.depth}-L{summary.depth}-001 {summary.top_count},"
        f" d{summary.depth}-big {summary.big_count}",
        "  URLs for tools/perf/measure.py lookup:",
    ]
    return "\n".join(lines + [f"    {url}" for url in lookup_urls(summary)])


def _numbers(text: str) -> tuple[int, ...]:
    """Read a comma-separated list of whole numbers.

    Args:
        text: The option value.

    Returns:
        The numbers.

    Raises:
        argparse.ArgumentTypeError: If an item is not a whole number.
    """
    try:
        return tuple(int(item) for item in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a list of numbers: {text!r}") from None


def _depths(text: str) -> tuple[int, ...]:
    """Read ``--depths``: R19 depths, each once.

    Args:
        text: The option value.

    Returns:
        The depths in the given order.

    Raises:
        argparse.ArgumentTypeError: If a depth has no R19 level table.
    """
    depths = tuple(dict.fromkeys(_numbers(text)))
    if not set(depths) <= set(DEPTH_LEVELS):
        supported = ", ".join(str(depth) for depth in DEPTH_LEVELS)
        raise argparse.ArgumentTypeError(f"supported depths are {supported}")
    return depths


def _levels(text: str) -> tuple[int, ...]:
    """Read ``--levels``: albums per level, bottom level first.

    Args:
        text: The option value.

    Returns:
        The album counts.

    Raises:
        argparse.ArgumentTypeError: If a level has no album.
    """
    levels = _numbers(text)
    if min(levels) < 1:
        raise argparse.ArgumentTypeError("every level needs at least one album")
    return levels


def _count(text: str) -> int:
    """Read a member count.

    Args:
        text: The option value.

    Returns:
        The count.

    Raises:
        argparse.ArgumentTypeError: If it is not a whole number of at least 0.
    """
    if not text.isdigit():
        raise argparse.ArgumentTypeError(f"not a count: {text!r}")
    return int(text)


_LAYOUT_OPTIONS = (
    ("bottom_pictures", "picture members of a bottom-level album"),
    ("bottom_leaf_folders", "leaf folder members of a bottom-level album"),
    ("bottom_mid_folders", "second-level folder members of a bottom-level album"),
    ("upper_albums", "member albums of an upper-level album"),
    ("upper_pictures", "picture members of an upper-level album"),
)
_EPILOG = """\
Copy the library with Kodi closed, and put it back the same way:
  1. Close Kodi, so its write-ahead log is merged into MyPictures.db.
  2. Copy the one file userdata/addon_data/script.picturelib/MyPictures.db to BASE_DB.
     Never point this tool at the profile's own file. A non-empty BASE_DB-wal is refused.
  3. Run this tool: it writes OUT_DIR/MyPictures-d<D>.db for each depth D.
  4. To measure a depth, with Kodi closed: copy MyPictures-d<D>.db over the profile's
     MyPictures.db, delete MyPictures.db-wal and MyPictures.db-shm there, start Kodi.
  5. To restore, with Kodi closed: copy BASE_DB back the same way.
"""


def _parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        The parser.
    """
    parser = argparse.ArgumentParser(
        prog="make_albums.py",
        description="Build the PictureLib stage-2 PoC standard albums into library copies.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "base_db",
        metavar="BASE_DB",
        type=Path,
        help="a copy of MyPictures.db made with Kodi closed",
    )
    parser.add_argument(
        "out_dir", metavar="OUT_DIR", type=Path, help="a missing or empty directory to write into"
    )
    parser.add_argument(
        "--source-root",
        metavar="KEY",
        required=True,
        help="identity key of the Source root, no credentials",
    )
    shape = parser.add_mutually_exclusive_group()
    shape.add_argument(
        "--depths",
        type=_depths,
        metavar="1,3,5",
        default="1,3,5",
        help="R19 depths to build, of 1, 3, 5 (default %(default)s)",
    )
    shape.add_argument(
        "--levels",
        metavar="A,B,...",
        type=_levels,
        help="one custom layout: albums per level, bottom level first",
    )
    for name, text in _LAYOUT_OPTIONS:
        default = Layout._field_defaults[name]
        option = "--" + name.replace("_", "-")
        parser.add_argument(
            option, metavar="N", type=_count, default=default, help=f"{text} (default {default})"
        )
    parser.add_argument(
        "--seed", metavar="N", type=int, default=DEFAULT_SEED, help="default %(default)s"
    )
    parser.add_argument(
        "--force", action="store_true", help="replace an earlier output of this tool"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Build the albums the arguments ask for and print the summaries.

    Args:
        argv: The arguments; ``None`` reads ``sys.argv``.

    Returns:
        0 when built; 1 when an input, the output directory or the Source cannot be used. Usage
        errors (``--depths`` with ``--levels``, an unknown depth) exit with status 2.
    """
    arguments = _parser().parse_args(argv)
    counts = {name: getattr(arguments, name) for name, _ in _LAYOUT_OPTIONS}
    if arguments.levels is not None:
        shapes = [arguments.levels]
    else:
        shapes = [DEPTH_LEVELS[depth] for depth in arguments.depths]
    layouts = [Layout(levels, **counts) for levels in shapes]
    try:
        summaries = build(
            arguments.base_db,
            arguments.out_dir,
            arguments.source_root,
            layouts,
            arguments.seed,
            arguments.force,
        )
    except (ValueError, OutputNotEmpty, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("\n".join(describe(summary) for summary in summaries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
