"""Tests for the recursive slideshow (tasks T103, AC 21, 22, spec FR-040, FR-041, research R13).

Kodi starts ``context_slideshow.py`` with the item the menu was opened on in ``sys.listitem``;
the tests set it with ``monkeypatch``. An album item of the plug-in list carries the properties
``picturelib.kind=album`` and ``picturelib.public_id``; any other item is a folder.

What is checked, through ``entry.run_context_slideshow`` and the real library, files and
``sources.xml`` of the fake Kodi:

- the play list: a folder's registered pictures at any depth in natural path order, an album's
  final list order, each file once, inaccessible files left out (PRD §7.9);
- "Exclude videos in the slideshow": on, video clips are left out and counted in a notice; off,
  they play;
- an empty list shows a notice and starts nothing;
- the builtin is exactly ``SlideShow(<internal path>)``, with no shuffle option (PRD §7.12);
- the token file holds the picture IDs only, and token files a day old are deleted.

The played list is read from the token file the builtin names, and each ID is turned into its
path below the Source with a query of its own. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source
from picturelib import entry
from picturelib.domain.albums import Folder, Member, MemberAlbum, Picture
from picturelib.library import albums
from picturelib.library.scan import scan
from picturelib.slideshow import playlist
from picturelib.storage import db

JpegBuilder = Callable[..., bytes]
Mp4Builder = Callable[..., bytes]
Focus = Callable[..., None]

BUILTIN = re.compile(
    r"SlideShow\(plugin://script\.picturelib/internal/slideshow\?token=(?P<token>[^)]*)\)"
)
NOTHING_TO_PLAY = "There is nothing to play in the slideshow."
DAY = 86400
NOW = 1_700_000_000.0
SAJIN_NFC = "사진"  # "사진" (photo)


@pytest.fixture
def focus(monkeypatch: pytest.MonkeyPatch) -> Focus:
    """Give the test a way to open the menu on an item, as Kodi sets ``sys.listitem``.

    Args:
        monkeypatch: pytest's monkeypatch fixture (removes ``sys.listitem`` afterwards).

    Returns:
        Sets ``sys.listitem`` to an item with the given path and properties.
    """

    def open_on(path: str, **properties: str) -> None:
        """Put the item Kodi hands the script into ``sys.listitem``.

        Args:
            path: The item's path, as the window has it.
            **properties: Item properties, ``_`` standing for ``.`` (``picturelib_kind``).
        """
        item = xbmcgui.ListItem(path=path)
        for name, value in properties.items():
            item.setProperty(name.replace("_", ".", 1), value)
        monkeypatch.setattr(sys, "listitem", item, raising=False)

    return open_on


def _focus_album(focus: Focus, public_id: str) -> None:
    """Open the menu on an album item of the plug-in list.

    Args:
        focus: Opens the menu on an item.
        public_id: The album's public ID.
    """
    focus(
        f"plugin://script.picturelib/v1/albums?id={public_id}",
        picturelib_kind="album",
        picturelib_public_id=public_id,
    )


def _token_folder(kodi: fakekodi.State) -> Path:
    """Give the local folder of the token files.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``special://profile/addon_data/script.picturelib/slideshow`` as a local path.
    """
    return kodi.special["profile"] / "addon_data" / "script.picturelib" / "slideshow"


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _start(kodi: fakekodi.State) -> None:
    """Forget the dialogs the setup showed (the scan's result), then run the menu script.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.dialog_calls.clear()
    entry.run_context_slideshow()


def _played_ids(kodi: fakekodi.State) -> list[int]:
    """Read the IDs of the one slideshow started, from the token file its builtin names.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The picture IDs in the token file, in order.
    """
    assert len(kodi.builtins) == 1, kodi.builtins
    match = BUILTIN.fullmatch(kodi.builtins[0])
    assert match is not None, kodi.builtins[0]
    text = (_token_folder(kodi) / f"{match.group('token')}.json").read_text(encoding="utf-8")
    return [int(i) for i in json.loads(text)["ids"]]


def _played(kodi: fakekodi.State, conn: sqlite3.Connection, source: Source) -> list[str]:
    """Give the files the one slideshow started plays, as paths below a Source.

    Args:
        kodi: The fake Kodi state.
        conn: A library connection.
        source: The Source the files are below (local).

    Returns:
        The ``/``-separated paths below the Source's folder, in play order.
    """
    prefix = f"{source.local_dir}/"
    found = []
    for picture_id in _played_ids(kodi):
        row = conn.execute("SELECT identity_key FROM picture WHERE id = ?", (picture_id,))
        found.append(str(row.fetchone()[0])[len(prefix) :])
    return found


def _id(conn: sqlite3.Connection, source: Source, rel: str) -> int:
    """Give the smallest record ID of a registered file.

    Args:
        conn: A library connection.
        source: Its Source (local).
        rel: Its path below the Source.

    Returns:
        The ID.
    """
    key = f"{source.local_dir}/{rel}"
    row = conn.execute("SELECT min(id) FROM picture WHERE identity_key = ?", (key,)).fetchone()
    assert row[0] is not None, key
    return int(row[0])


def _picture(conn: sqlite3.Connection, source: Source, rel: str) -> Picture:
    """Give the picture member of a registered file.

    Args:
        conn: A library connection.
        source: Its Source (local).
        rel: Its path below the Source.

    Returns:
        The member.
    """
    return Picture(_id(conn, source, rel), f"{source.local_dir}/{rel}")


def _album(conn: sqlite3.Connection, name: str, *members: Member) -> str:
    """Save a standard album.

    Args:
        conn: A library connection.
        name: Its name.
        *members: Its members, in order.

    Returns:
        Its public ID.
    """
    return albums.save_standard(conn, None, name, None, list(members)).public_id


def _album_id(conn: sqlite3.Connection, public_id: str) -> int:
    """Give an album's internal ID.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        The ID.
    """
    row = conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,)).fetchone()
    return int(row[0])


# --- a folder --------------------------------------------------------------------------------


def test_folder_plays_its_pictures_in_natural_path_order(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Numbers compare as numbers, case is ignored, Hangul sorts after Latin (FR-040, R7).

    Breaks if the list is sorted by label or plain code points (``B`` before ``a``, ``IMG_10``
    before ``IMG_2``), or is left in record order.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    names = ["사진.jpg", "IMG_10.jpg", "B.jpg", "IMG_2.jpg", "a.jpg", "sub/c.jpg"]
    source = make_source({f"trip/{name}": jpeg_bytes() for name in names})
    scan([source.path])
    focus(f"{source.path}trip/")

    _start(kodi)

    assert _played(kodi, library_db, source) == [
        "trip/a.jpg",
        "trip/B.jpg",
        "trip/IMG_2.jpg",
        "trip/IMG_10.jpg",
        "trip/sub/c.jpg",
        "trip/사진.jpg",
    ]


def test_folder_plays_every_depth_below_it_and_nothing_beside_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """A sub-sub-folder plays; a sibling folder, a name sharing the prefix, the parent do not.

    Breaks if only the folder's own pictures play, or the range leaks into ``trip2``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    tree = ["top.jpg", "trip/a.jpg", "trip/x/y/deep.jpg", "trip2/b.jpg", "trip-old/c.jpg"]
    source = make_source({name: jpeg_bytes() for name in tree})
    scan([source.path])
    focus(f"{source.path}trip/")

    _start(kodi)

    assert _played(kodi, library_db, source) == ["trip/a.jpg", "trip/x/y/deep.jpg"]


def test_folder_given_in_nfd_plays_its_pictures(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """A Hangul folder Kodi lists in NFD (macOS, some SMB servers) is the NFC folder (R6).

    Breaks if the item path is used without making it an identity key.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({f"{SAJIN_NFC}/가.jpg": jpeg_bytes()})
    scan([source.path])
    focus(f"{source.path}{unicodedata.normalize('NFD', SAJIN_NFC)}/")

    _start(kodi)

    assert _played(kodi, library_db, source) == ["사진/가.jpg"]


def test_file_registered_in_two_nested_sources_plays_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """A file below nested Sources has a record per Source; it plays once (PRD §7.2, §7.12).

    Breaks if every record is listed instead of the representative one.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes(), "trip/b.jpg": jpeg_bytes()})
    (kodi.special["profile"] / "sources.xml").write_text(
        "<sources><pictures>"
        f"<source><name>outer</name><path>{source.path}</path></source>"
        f"<source><name>trip</name><path>{source.path}trip/</path></source>"
        "</pictures></sources>",
        encoding="utf-8",
    )
    scan([source.path, f"{source.path}trip/"])
    records = library_db.execute("SELECT count(*) FROM picture").fetchone()[0]
    assert records == 4  # each file under both Sources
    focus(f"{source.path}trip/")

    _start(kodi)

    assert _played(kodi, library_db, source) == ["trip/a.jpg", "trip/b.jpg"]


def _multipath(*parts: str) -> str:
    """Build a multipath as ``CMultiPathDirectory::ConstructMultiPath`` does (T195).

    Args:
        *parts: The paths, each ending with ``/``.

    Returns:
        ``multipath://`` followed by each path percent-encoded and a ``/``.
    """
    return "multipath://" + "".join(f"{quote(part, safe='')}/" for part in parts)


def test_multipath_source_plays_each_part_in_its_order_and_each_file_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Parts play in the multipath's order, each sorted by path; a file in two parts plays once.

    ``zeta/`` is written first, so it plays before ``alpha/``, although path order puts it last;
    ``alpha/in/`` is a part of its own and also inside ``alpha/``. Breaks if the parts are merged
    and sorted together, or a file below two parts plays twice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    tree = ["zeta/2.jpg", "zeta/1.jpg", "alpha/in/x.jpg", "alpha/a.jpg", "other/o.jpg"]
    source = make_source({name: jpeg_bytes() for name in tree})
    scan([source.path])
    parts = [f"{source.path}zeta/", f"{source.path}alpha/in/", f"{source.path}alpha/"]
    focus(_multipath(*parts))

    _start(kodi)

    assert _played(kodi, library_db, source) == [
        "zeta/1.jpg",
        "zeta/2.jpg",
        "alpha/in/x.jpg",
        "alpha/a.jpg",
    ]


# --- an album --------------------------------------------------------------------------------


def test_standard_album_plays_its_members_in_order_with_each_file_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Member order, a folder member by path, member albums depth-first, a diamond once.

    The album holds ``z.jpg``, the folder ``f/``, then two albums that both hold ``shared``
    (``y.jpg``, ``z.jpg``). Expected: ``z``, the folder's two pictures, ``y``; ``z`` is not
    played again, ``shared`` is expanded once. Breaks if the album is sorted by path, or files
    repeat.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    tree = ["z.jpg", "y.jpg", "f/10.jpg", "f/9.jpg", "unused.jpg"]
    source = make_source({name: jpeg_bytes() for name in tree})
    scan([source.path])
    z, y = _picture(library_db, source, "z.jpg"), _picture(library_db, source, "y.jpg")
    shared = _album_id(library_db, _album(library_db, "shared", y, z))
    left = _album_id(library_db, _album(library_db, "left", MemberAlbum(shared)))
    right = _album_id(library_db, _album(library_db, "right", MemberAlbum(shared)))
    folder = Folder(f"{source.local_dir}/f")
    public_id = _album(library_db, "trip", z, folder, MemberAlbum(left), MemberAlbum(right))
    _focus_album(focus, public_id)

    _start(kodi)

    assert _played(kodi, library_db, source) == ["z.jpg", "f/9.jpg", "f/10.jpg", "y.jpg"]


def test_recently_added_album_plays_newest_first(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """A system album keeps its own order: Recently added is newest first (PRD §7.6).

    ``b.jpg`` is registered a day after ``a.jpg``. Breaks if albums are sorted by path.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    kodi.set_time(NOW)
    scan([source.path])
    (source.local_dir / "b.jpg").write_bytes(jpeg_bytes())
    kodi.set_time(NOW + DAY)
    scan([source.path])
    _focus_album(focus, "system.recently-added")

    _start(kodi)

    assert _played(kodi, library_db, source) == ["b.jpg", "a.jpg"]


def test_unknown_album_plays_nothing(kodi: fakekodi.State, focus: Focus) -> None:
    """An album deleted since its list was shown: nothing to play, nothing started.

    Args:
        kodi: The fake Kodi state.
        focus: Opens the menu on an item.
    """
    _focus_album(focus, "00000000-0000-4000-8000-000000000000")

    _start(kodi)

    assert _notifications(kodi) == [NOTHING_TO_PLAY]
    assert kodi.builtins == []


# --- the final-stage validity check (PRD §7.9) ------------------------------------------------


def test_file_missing_on_disk_is_left_out(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """A registered file deleted from the disk does not play; the others do.

    Breaks if the validity check is skipped.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes(), "c.jpg": jpeg_bytes()})
    scan([source.path])
    (source.local_dir / "b.jpg").unlink()
    focus(source.path)

    _start(kodi)

    assert _played(kodi, library_db, source) == ["a.jpg", "c.jpg"]


def test_album_without_an_accessible_file_plays_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Every file of the album unreachable (its Source disconnected): a notice, nothing started.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    kodi.disconnect(source.path)
    _focus_album(focus, "system.all-pictures")

    _start(kodi)

    assert _notifications(kodi) == [NOTHING_TO_PLAY]
    assert kodi.builtins == []
    assert not _token_folder(kodi).exists() or list(_token_folder(kodi).iterdir()) == []


# --- video clips (FR-041) --------------------------------------------------------------------


def _mixed(make_source: Callable[..., Source], jpeg: JpegBuilder, mp4: Mp4Builder) -> Source:
    """Create and scan a Source of two images and two video clips, interleaved by path.

    Args:
        make_source: The Source builder.
        jpeg: The JPEG builder.
        mp4: The MP4 builder.

    Returns:
        The Source: ``1.jpg``, ``2.mp4``, ``3.jpg``, ``4.mov``.
    """
    tree = {"1.jpg": jpeg(), "2.mp4": mp4(3_800_000_000), "3.jpg": jpeg(), "4.mov": mp4(1)}
    source = make_source(tree)
    scan([source.path])
    return source


def test_videos_are_left_out_and_counted_when_the_setting_is_on(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    focus: Focus,
) -> None:
    """With "Exclude videos in the slideshow" on, images only play; the clips left out are counted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        focus: Opens the menu on an item.
    """
    source = _mixed(make_source, jpeg_bytes, mp4_bytes)
    kodi.settings["slideshow_exclude_videos"] = True
    focus(source.path)

    _start(kodi)

    assert _played(kodi, library_db, source) == ["1.jpg", "3.jpg"]
    assert _notifications(kodi) == ["2 video clips left out of the slideshow"]


def test_videos_play_in_order_without_a_notice_when_the_setting_is_off(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    focus: Focus,
) -> None:
    """With "Exclude videos in the slideshow" off, clips play in their place; nothing is said.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        focus: Opens the menu on an item.
    """
    source = _mixed(make_source, jpeg_bytes, mp4_bytes)
    kodi.settings["slideshow_exclude_videos"] = False
    focus(source.path)

    _start(kodi)

    assert _played(kodi, library_db, source) == ["1.jpg", "2.mp4", "3.jpg", "4.mov"]
    assert _notifications(kodi) == []


def test_inaccessible_video_is_not_counted_as_left_out(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    focus: Focus,
) -> None:
    """A clip gone from the disk would not have played anyway: the count is 1, not 2.

    Breaks if videos are counted before the validity check.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        focus: Opens the menu on an item.
    """
    source = _mixed(make_source, jpeg_bytes, mp4_bytes)
    (source.local_dir / "4.mov").unlink()
    kodi.settings["slideshow_exclude_videos"] = True
    focus(source.path)

    _start(kodi)

    assert _notifications(kodi) == ["1 video clips left out of the slideshow"]


def test_folder_of_videos_only_with_the_setting_on_plays_nothing(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    mp4_bytes: Mp4Builder,
    focus: Focus,
) -> None:
    """Every clip left out: both notices, in that order, and nothing started.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        mp4_bytes: The MP4 builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"a.mp4": mp4_bytes(1), "b.mp4": mp4_bytes(2)})
    scan([source.path])
    kodi.settings["slideshow_exclude_videos"] = True
    focus(source.path)

    _start(kodi)

    assert _notifications(kodi) == ["2 video clips left out of the slideshow", NOTHING_TO_PLAY]
    assert kodi.builtins == []


def test_folder_without_registered_pictures_plays_nothing(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """A folder of a Source that was never scanned: one notice, nothing started.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"new/a.jpg": jpeg_bytes()})
    focus(f"{source.path}new/")

    _start(kodi)

    assert _notifications(kodi) == [NOTHING_TO_PLAY]
    assert kodi.builtins == []


# --- the builtin -----------------------------------------------------------------------------


def test_builtin_opens_the_internal_list_with_no_shuffle_option(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Exactly ``SlideShow(<internal path>)``: no ``notrandom``, ``random`` or ``recursive``.

    Without an option Kodi applies the user's shuffle setting (PRD §7.12, research R13); a
    ``notrandom`` would override it. The token is the name of the one token file.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    focus(source.path)

    _start(kodi)

    [file] = list(_token_folder(kodi).iterdir())
    assert file.suffix == ".json"
    assert kodi.builtins == [
        f"SlideShow(plugin://script.picturelib/internal/slideshow?token={file.stem})"
    ]


def test_video_notice_shows_before_the_slideshow_starts(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    focus: Focus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The notice is sent before the builtin, so it is not lost behind the slideshow.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        focus: Opens the menu on an item.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _mixed(make_source, jpeg_bytes, mp4_bytes)
    kodi.settings["slideshow_exclude_videos"] = True
    focus(source.path)
    seen_at_start: list[list[str]] = []
    run = xbmc.executebuiltin

    def spy(function: str, wait: bool = False) -> None:
        """Note the notifications shown when the builtin runs, then run it.

        Args:
            function: The builtin.
            wait: Whether to wait for it.
        """
        seen_at_start.append(_notifications(kodi))
        run(function, wait)

    monkeypatch.setattr(xbmc, "executebuiltin", spy)

    _start(kodi)

    assert seen_at_start == [["2 video clips left out of the slideshow"]]


def test_slideshow_writes_nothing_to_the_library(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Building and starting the list changes no table and requests no write job (PRD §7.9).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    before = list(library_db.iterdump())
    focus(source.path)

    _start(kodi)

    assert len(kodi.builtins) == 1
    assert list(library_db.iterdump()) == before


# --- the token file --------------------------------------------------------------------------


def test_token_file_holds_the_picture_ids_only(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """No path and no credential of an inline-credential SMB Source reaches the disk (const. III).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    a, b = (
        int(row[0])
        for row in library_db.execute("SELECT id FROM picture ORDER BY identity_key").fetchall()
    )
    focus(source.path)

    _start(kodi)

    [file] = list(_token_folder(kodi).iterdir())
    text = file.read_text(encoding="utf-8")
    assert json.loads(text) == {"ids": [a, b]}
    for leak in ("smb", "user", "pw", "nas", "/", "a.jpg"):
        assert leak not in text


def test_written_token_reads_back_its_ids_in_order() -> None:
    """``read_token`` gives what ``write_token`` wrote, order kept, for a fresh token each time.

    Breaks if the order is lost or two lists share a token.
    """
    first = playlist.write_token([30, 4, 1000])
    second = playlist.write_token([])

    assert playlist.read_token(first) == [30, 4, 1000]
    assert playlist.read_token(second) == []
    assert first != second


def test_token_is_32_lower_case_hex_digits() -> None:
    """A token is a UUID4 in hex: safe in a URL and as a file name, and hard to guess."""
    assert re.fullmatch(r"[0-9a-f]{32}", playlist.write_token([1]))


@pytest.mark.parametrize(
    ("token", "planted"),
    [
        ("../x", "../x.json"),
        ("..", "...json"),
        ("", ".json"),
        ("A" * 32, "A" * 32 + ".json"),
        ("0" * 31, "0" * 31 + ".json"),
        ("0" * 33, "0" * 33 + ".json"),
        ("0" * 31 + "g", "0" * 31 + "g.json"),
        ("x/../" + "0" * 32, "0" * 32 + ".json"),
        ("0" * 32 + "\n", "0" * 32 + "\n.json"),
    ],
    ids=[
        "dotdot-file",
        "dotdot",
        "blank",
        "upper",
        "short",
        "long",
        "non-hex",
        "nested",
        "newline",
    ],
)
def test_malformed_token_is_refused_even_if_its_file_exists(
    kodi: fakekodi.State, token: str, planted: str
) -> None:
    """Only a 32-digit lower-case hex token is read: no path traversal (constitution III).

    A token file is planted where the token would lead if it were used as a path.

    Args:
        kodi: The fake Kodi state.
        token: The token.
        planted: Where its file is planted, relative to the token folder.
    """
    folder = _token_folder(kodi)
    folder.mkdir(parents=True)
    (folder / planted).write_text('{"ids": [1]}', encoding="utf-8")

    assert playlist.read_token(token) is None


def test_unknown_token_reads_as_none() -> None:
    """A well-formed token without a file (purged, or never written) reads as ``None``."""
    assert playlist.read_token("0123456789abcdef0123456789abcdef") is None


@pytest.mark.parametrize(
    "text",
    ["", "not json", "[1, 2]", '{"ids": "1"}', '{"ids": [1, "2"]}', '{"ids": [true]}', "{}"],
    ids=["empty", "not-json", "list", "ids-text", "id-text", "id-bool", "no-ids"],
)
def test_unreadable_token_file_reads_as_none(kodi: fakekodi.State, text: str) -> None:
    """A damaged token file is no list: ``None``, no exception.

    Args:
        kodi: The fake Kodi state.
        text: The file's content.
    """
    token = "0123456789abcdef0123456789abcdef"
    folder = _token_folder(kodi)
    folder.mkdir(parents=True)
    (folder / f"{token}.json").write_text(text, encoding="utf-8")

    assert playlist.read_token(token) is None


def _token_file(kodi: fakekodi.State, name: str, age: float) -> Path:
    """Plant a token file of a given age.

    Args:
        kodi: The fake Kodi state.
        name: The file name.
        age: Seconds between its modification time and :data:`NOW`.

    Returns:
        The file.
    """
    folder = _token_folder(kodi)
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / name
    file.write_text('{"ids": [1]}', encoding="utf-8")
    os.utime(file, (NOW - age, NOW - age))
    return file


@pytest.mark.parametrize(
    ("age", "kept"),
    [(DAY, False), (DAY + 3600, False), (DAY - 1, True), (0, True)],
    ids=["one-day", "older", "just-under", "new"],
)
def test_purge_deletes_token_files_a_day_old(kodi: fakekodi.State, age: float, kept: bool) -> None:
    """A token file whose modification time is a day or more before ``now`` is deleted.

    Args:
        kodi: The fake Kodi state.
        age: The file's age in seconds.
        kept: Whether it stays.
    """
    file = _token_file(kodi, "0123456789abcdef0123456789abcdef.json", age)

    playlist.purge_old_tokens(NOW)

    assert file.exists() == kept


def test_purge_without_a_token_folder_does_nothing() -> None:
    """The first slideshow ever has no folder yet: no error."""
    playlist.purge_old_tokens(NOW)


def test_purge_goes_on_past_a_file_it_cannot_delete(kodi: fakekodi.State) -> None:
    """An undeletable entry (here a folder) is skipped; the other old files are deleted.

    Args:
        kodi: The fake Kodi state.
    """
    stuck = _token_folder(kodi) / "cccccccccccccccccccccccccccccccc.json"
    (stuck / "inside").mkdir(parents=True)
    os.utime(stuck, (NOW - 2 * DAY, NOW - 2 * DAY))
    old = _token_file(kodi, "dddddddddddddddddddddddddddddddd.json", 2 * DAY)

    playlist.purge_old_tokens(NOW)

    assert not old.exists()
    assert stuck.exists()


def test_next_start_deletes_the_day_old_token_and_keeps_the_fresh_one(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Each start purges with the clock's time: one day old goes, younger stays (research R13).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    old = _token_file(kodi, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.json", DAY)
    fresh = _token_file(kodi, "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.json", DAY - 1)
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    kodi.set_time(NOW)
    focus(source.path)

    _start(kodi)

    assert not old.exists()
    assert fresh.exists()
    assert len(kodi.builtins) == 1


# --- the target ------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/elsewhere/trip/", "smb://other/share/x/"])
def test_path_in_no_source_says_so_and_starts_nothing(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    path: str,
) -> None:
    """Outside every Picture Source: the library menu's notice, no list, no token.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        path: The item's path.
    """
    make_source({"a.jpg": jpeg_bytes()})
    focus(path)
    name = path.rstrip("/").rsplit("/", 1)[-1]

    _start(kodi)

    assert _notifications(kodi) == [f"Not in a picture source: {name}"]
    assert kodi.builtins == []
    assert not _token_folder(kodi).exists() or list(_token_folder(kodi).iterdir()) == []


def test_item_without_the_album_kind_is_a_folder(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """A public ID alone does not make an album: only ``picturelib.kind=album`` does.

    Breaks if the album is chosen by the public ID property alone.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    scan([source.path])
    focus(
        f"{source.path}trip/",
        picturelib_kind="folder",
        picturelib_public_id="system.all-pictures",
    )

    _start(kodi)

    assert _played(kodi, library_db, source) == ["trip/a.jpg"]


def test_without_an_item_the_script_does_nothing(kodi: fakekodi.State) -> None:
    """Started without ``sys.listitem`` (not from a context menu), it shows and starts nothing.

    Args:
        kodi: The fake Kodi state.
    """
    assert not hasattr(sys, "listitem")

    _start(kodi)

    assert kodi.dialog_calls == []
    assert kodi.builtins == []


def test_library_that_cannot_be_opened_is_reported_and_starts_nothing(
    kodi: fakekodi.State, focus: Focus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library is opened first, as for the library menu; if it cannot be, its notice shows.

    Args:
        kodi: The fake Kodi state.
        focus: Opens the menu on an item.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def busy() -> sqlite3.Connection:
        """Fail as a library held by another writer does.

        Raises:
            db.DatabaseBusyError: Always.
        """
        raise db.DatabaseBusyError("database is locked")

    monkeypatch.setattr(db, "open_library", busy)
    focus("/elsewhere/trip/")

    _start(kodi)

    assert _notifications(kodi) == ["Library is in use. Try again later."]
    assert kodi.builtins == []
