"""Tests for the internal slideshow list ``/internal/slideshow?token=`` (tasks T104, research R13).

Kodi's slideshow reads this plug-in directory and sorts its items by label (PoC S2, S3), so each
label starts with the item's place in the list, zero-padded: ``"{n:0{w}d} {file name}"`` with
``w = max(4, digits of the item count)``. Each item's path is the path Kodi opens the file with
now, credentials included for an inline-credential Source (PRD §9.4: this list is not the
external lookup contract). What is checked:

- labels and order follow the token file; IDs whose record is gone are skipped, and so are records
  of a Source no longer in ``sources.xml``; numbering counts the items listed;
- a missing, unknown or malformed token, and any other ``/internal/`` route, fail the listing;
- no ``/v1/`` list links to ``/internal/``; the ``lookup.request`` log line has no token.

The plug-in is invoked through ``lookup.router.route`` as Kodi invokes ``default.py``, against the
real library, files and ``sources.xml`` of the fake Kodi. Every expected value is a hand-written
literal.
"""

from __future__ import annotations

import sqlite3
import sys
import unicodedata
from typing import Callable, NamedTuple, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source
from picturelib.library.scan import scan
from picturelib.lookup import internal, router
from picturelib.slideshow import playlist

HANDLE = 7
BASE = "plugin://script.picturelib"
SAJIN_NFC = "사진"  # "사진" (photo)
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN_NFC)
PERF_REQUEST = "[script.picturelib] PERF lookup.request "

JpegBuilder = Callable[..., bytes]
Mp4Builder = Callable[..., bytes]


class Entry(NamedTuple):
    """One directory item as Kodi received it.

    Attributes:
        label: The label.
        path: The URL.
        is_folder: Whether it is a folder.
    """

    label: str
    path: str
    is_folder: bool


class Listing(NamedTuple):
    """What one invocation sent to Kodi.

    Attributes:
        succeeded: The ``succeeded`` of the one ``endOfDirectory``.
        entries: The items, in order.
    """

    succeeded: bool
    entries: list[Entry]


@pytest.fixture
def request_list(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Callable[[str], Listing]:
    """Give the test a way to invoke the plug-in as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        Invokes a path below ``plugin://script.picturelib`` and reads the directory it sent.
    """

    def invoke(url: str) -> Listing:
        """Route one plug-in URL and read the directory.

        Args:
            url: The path with its query, such as ``/internal/slideshow?token=...``.

        Returns:
            The listing.
        """
        kodi.plugin_calls.clear()
        path, _, query = (BASE + url).partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        router.route(BASE + url)
        ends = [call.args for call in kodi.plugin_calls if call.function == "endOfDirectory"]
        assert len(ends) == 1
        entries: list[Entry] = []
        for call in kodi.plugin_calls:
            if call.function == "addDirectoryItems":
                items = cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"])
                entries += [Entry(item.getLabel(), url, folder) for url, item, folder in items]
        return Listing(bool(ends[0]["succeeded"]), entries)

    return invoke


def _ids(conn: sqlite3.Connection, source: Source, *names: str) -> list[int]:
    """Give the record IDs of files of a Source.

    Args:
        conn: A library connection.
        source: The Source.
        *names: The files' paths below it, as stored.

    Returns:
        Their IDs, in the order given.
    """
    query = "SELECT id FROM picture WHERE source_root = ? AND rel_path = ?"
    root = str(source.local_dir) if source.path.startswith("/") else source.path.rstrip("/")
    root = fakekodi.strip_credentials(root)
    return [int(conn.execute(query, (root, name)).fetchone()[0]) for name in names]


def _slideshow(token: str) -> str:
    """Build the internal path of a token.

    Args:
        token: The token.

    Returns:
        ``/internal/slideshow?token=<token>``.
    """
    return f"/internal/slideshow?token={token}"


# --- labels, order and paths -----------------------------------------------------------------


def test_items_are_numbered_in_token_order_with_their_file_paths(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
) -> None:
    """Labels ``0001 b.jpg``, ... follow the token, not the path order; paths are the files.

    Breaks if the list is re-sorted, numbered from 0, or labelled without the number.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes(), "가.jpg": jpeg_bytes()})
    scan([source.path])
    token = playlist.write_token(_ids(library_db, source, "b.jpg", "가.jpg", "a.jpg"))

    listing = request_list(_slideshow(token))

    folder = source.local_dir
    assert listing == Listing(
        True,
        [
            Entry("0001 b.jpg", f"{folder}/b.jpg", False),
            Entry("0002 가.jpg", f"{folder}/가.jpg", False),
            Entry("0003 a.jpg", f"{folder}/a.jpg", False),
        ],
    )


def test_slideshow_list_offers_no_sort_methods(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
    kodi: fakekodi.State,
) -> None:
    """The numbered labels carry the slideshow's order: Kodi must not offer another one.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        kodi: The fake Kodi state.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])

    listing = request_list(_slideshow(playlist.write_token(_ids(library_db, source, "a.jpg"))))

    assert len(listing.entries) == 1
    assert [c for c in kodi.plugin_calls if c.function == "addSortMethod"] == []


@pytest.mark.parametrize(
    ("position", "count", "label"),
    [
        (1, 1, "0001 a.jpg"),
        (1, 9999, "0001 a.jpg"),
        (9999, 9999, "9999 a.jpg"),
        (1, 10000, "00001 a.jpg"),
        (10000, 10000, "10000 a.jpg"),
        (7, 123456, "000007 a.jpg"),
    ],
    ids=["one", "first-of-9999", "last-of-9999", "first-of-10000", "last-of-10000", "six-digits"],
)
def test_label_number_width_is_four_or_the_digits_of_the_count(
    position: int, count: int, label: str
) -> None:
    """``w = max(4, digits of the count)``: 9,999 items use 4 digits, 10,000 use 5 (R13).

    A fixed width of 4 would sort ``10000`` before ``9999`` in Kodi's label sort.

    Args:
        position: The item's place, from 1.
        count: How many items the list has.
        label: The expected label.
    """
    assert internal.label(position, count, "a.jpg") == label


def test_label_has_the_file_name_in_nfc_and_the_path_keeps_the_disk_spelling(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
) -> None:
    """A name stored in NFD (macOS) shows in NFC; the path keeps NFD so the file opens (R6).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = make_source({f"{SAJIN_NFD}.jpg": jpeg_bytes()})
    scan([source.path])
    token = playlist.write_token(_ids(library_db, source, f"{SAJIN_NFD}.jpg"))

    listing = request_list(_slideshow(token))

    assert listing.entries == [Entry("0001 사진.jpg", f"{source.local_dir}/{SAJIN_NFD}.jpg", False)]


def test_inline_credential_source_keeps_its_credentials_in_the_item_paths(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
) -> None:
    """Kodi opens the files with these paths, so an SMB root's ``user:pw@`` stays (PRD §9.4).

    Breaks if the external lookup's credential stripping is reused here.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    token = playlist.write_token(_ids(library_db, source, "trip/a.jpg"))

    listing = request_list(_slideshow(token))

    assert listing.entries == [Entry("0001 a.jpg", "smb://user:pw@nas/pics1/trip/a.jpg", False)]


def test_video_clip_is_listed_as_a_file_item(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    request_list: Callable[[str], Listing],
) -> None:
    """A clip in the token plays in its place: Kodi tells it from a picture by its extension.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        request_list: Invokes the plug-in.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.mp4": mp4_bytes(1)})
    scan([source.path])
    token = playlist.write_token(_ids(library_db, source, "b.mp4", "a.jpg"))

    listing = request_list(_slideshow(token))

    assert listing.entries == [
        Entry("0001 b.mp4", f"{source.local_dir}/b.mp4", False),
        Entry("0002 a.jpg", f"{source.local_dir}/a.jpg", False),
    ]


# --- what is skipped -------------------------------------------------------------------------


def test_items_carry_the_stored_file_size_and_an_unknown_one_none(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    request_list: Callable[[str], Listing],
) -> None:
    """The slideshow's info window shows each item's size: images and videos get theirs (T252).

    A record without a size (migrated, not scanned since) leaves the item at Kodi's 0.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        request_list: Invokes the plug-in.
    """
    jpeg = jpeg_bytes()
    mp4 = mp4_bytes(3_797_582_301)
    source = make_source({"a.jpg": jpeg, "b.mp4": mp4, "c.jpg": jpeg + b"\x00"})
    scan([source.path])
    library_db.execute("UPDATE picture SET file_size = NULL WHERE file_name = 'c.jpg'")
    token = playlist.write_token(_ids(library_db, source, "a.jpg", "b.mp4", "c.jpg"))

    request_list(_slideshow(token))

    sizes = [
        (listitem.getLabel(), listitem.fake_size)
        for call in kodi.plugin_calls
        if call.function == "addDirectoryItems"
        for _, listitem, _ in cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"])
    ]
    assert sizes == [("0001 a.jpg", len(jpeg)), ("0002 b.mp4", len(mp4)), ("0003 c.jpg", 0)]


def test_picture_deleted_since_the_token_was_written_is_skipped_and_not_numbered(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
) -> None:
    """A gone ID leaves no gap: the next item is ``0002``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    scan([source.path])
    a, b = _ids(library_db, source, "a.jpg", "b.jpg")
    token = playlist.write_token([a, 999_999, b])

    listing = request_list(_slideshow(token))

    assert [entry.label for entry in listing.entries] == ["0001 a.jpg", "0002 b.jpg"]


def test_picture_of_a_source_gone_from_sources_xml_is_skipped(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
) -> None:
    """Its record is still there, but no current root gives it a path: it is left out.

    Breaks if the missing root fails the whole list (a ``KeyError``).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    gone = make_source({"a.jpg": jpeg_bytes()})
    kept = make_source({"b.jpg": jpeg_bytes()})
    scan([gone.path, kept.path])
    token = playlist.write_token(_ids(library_db, gone, "a.jpg") + _ids(library_db, kept, "b.jpg"))
    kodi.sources.remove(gone)
    kodi.add_source({}, name="other")  # rewrites sources.xml without the first Source

    listing = request_list(_slideshow(token))

    assert listing == Listing(True, [Entry("0001 b.jpg", f"{kept.local_dir}/b.jpg", False)])


# --- failures --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        _slideshow("0123456789abcdef0123456789abcdef"),
        "/internal/slideshow",
        _slideshow(""),
        _slideshow("../x"),
        "/internal/other?token={token}",
        "/internal/slideshow/more?token={token}",
        "/internal?token={token}",
    ],
    ids=["unknown-token", "no-token", "blank-token", "traversal", "other", "deeper", "bare"],
)
def test_request_without_a_readable_list_fails(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
    url: str,
) -> None:
    """The listing ends with ``succeeded=False`` and no item, even when a valid token exists.

    For ``../x`` a token file is planted at ``addon_data/script.picturelib/x.json``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        url: The path with its query.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    ids = _ids(library_db, source, "a.jpg")
    token = playlist.write_token(ids)
    addon_data = kodi.special["profile"] / "addon_data" / "script.picturelib"
    (addon_data / "x.json").write_text(f'{{"ids": {ids}}}', encoding="utf-8")

    listing = request_list(url.format(token=token))

    assert listing == Listing(False, [])


def test_no_v1_list_links_to_an_internal_path(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    request_list: Callable[[str], Listing],
) -> None:
    """Every ``/v1/`` list reachable from ``/v1/`` (all folders followed) has no internal URL.

    The internal list is not part of the external lookup contract (PRD §9.4, research R13).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        request_list: Invokes the plug-in.
    """
    tree = {"2024/a.jpg": jpeg_bytes(taken="2024:05:03 11:58:21"), "b.mp4": mp4_bytes(1)}
    source = make_source(tree)
    scan([source.path])
    playlist.write_token(_ids(library_db, source, "2024/a.jpg"))
    pending, seen, urls = [f"{BASE}/v1/"], set(), []
    while pending:
        url = pending.pop()
        if url in seen:
            continue
        seen.add(url)
        listing = request_list(url[len(BASE) :])
        urls += [entry.path for entry in listing.entries]
        pending += [entry.path for entry in listing.entries if entry.is_folder]

    assert len(seen) > 10  # entry points, albums, folders, last folders, dates
    assert [url for url in urls if "internal" in url] == []


def test_request_log_line_has_no_token(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    request_list: Callable[[str], Listing],
) -> None:
    """``lookup.request`` names the route and the item count, never the token (const. III).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    token = playlist.write_token(_ids(library_db, source, "a.jpg"))
    kodi.log.clear()

    request_list(_slideshow(token))

    requests = [line for line, _ in kodi.log if line.startswith(PERF_REQUEST)]
    assert len(requests) == 1
    assert requests[0].startswith(f"{PERF_REQUEST}route=internal/slideshow items=1 ok=1 ms=")
    assert [line for line, _ in kodi.log if token in line] == []
