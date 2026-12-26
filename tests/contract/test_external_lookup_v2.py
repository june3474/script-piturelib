"""Contract tests of the external lookup ``/v2/`` (task T276, contracts/external-lookup.md §8).

``/v2/`` is ``/v1/`` with two differences: picture items have no ``picturelib.added_at``, and
``kind=folder`` items get the art of §8.2, chosen in the order of Kodi's folder thumbnails. The
first section compares whole trees of lists of both versions; the others check the differences.

Every test invokes the plug-in as Kodi does (``default.py``) and reads what it sent to the fake
``xbmcplugin``. Records are written as a scan would store them; what a scan saw of a folder's files
(``folder_art``) likewise, except where the scan itself is under test. Expected values are
hand-written literals.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import unicodedata
from typing import Callable, Mapping, NamedTuple, cast
from urllib.parse import quote

import fakekodi
import pytest
import xbmc
import xbmcgui
import xbmcvfs
from fakekodi import Source, SourceEntry
from integration.library_builder import (
    add,
    add_records,
    record,
    smart_album,
    smart_query,
    user_album,
)
from picturelib import entry
from picturelib.domain.smart import Condition
from picturelib.library.scan import scan
from picturelib.storage import db, folder_art

BASE = "plugin://script.picturelib"
HANDLE = 9
KODI_21 = "21.3 (21.3.0) Git:20251031-a1b2c3d4"
KODI_20 = "20.5 (20.5.0) Git:20240303-f7d2fc2d"
VERSION_LABEL = "System.BuildVersion"
SAJIN = "사진"  # "photo", NFC
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN)
P = "/m/P"
PROPERTIES = (
    "kind", "count", "public_id", "album_type", "folder_path", "media_type", "added_at", "date",
    "year", "taken_at", "last_folder", "folder1", "folder2", "folder3", "folder4", "folder5",
    "country", "city", "latitude", "longitude",
)  # fmt: skip

SourceBuilder = Callable[..., Source]


class Shown(NamedTuple):
    """One entry of a listing.

    Attributes:
        label: The label.
        url: The URL passed with the item.
        is_folder: Whether it was added as a folder.
        art: The ``thumb``, ``poster`` and ``fanart`` that are set.
        properties: The ``picturelib.*`` properties that are set, without the prefix.
    """

    label: str
    url: str
    is_folder: bool
    art: dict[str, str]
    properties: dict[str, str]


Get = Callable[[str], "list[Shown] | None"]


def _shown(url: str, item: xbmcgui.ListItem, is_folder: bool) -> Shown:
    """Read one entry.

    Args:
        url: The URL passed with the item.
        item: The item.
        is_folder: Whether it was added as a folder.

    Returns:
        The entry.
    """
    art = {name: item.getArt(name) for name in ("thumb", "poster", "fanart") if item.getArt(name)}
    values = {name: item.getProperty(f"picturelib.{name}") for name in PROPERTIES}
    return Shown(
        item.getLabel(), url, is_folder, art, {name: text for name, text in values.items() if text}
    )


@pytest.fixture
def get(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Get:
    """Give the test a function that requests a plug-in URL as Kodi does, in Kodi 21.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``get(url)``: a full URL or a path below :data:`BASE`; gives the entries, ``None`` if the
        listing failed.
    """
    kodi.info_labels[VERSION_LABEL] = KODI_21

    def request(url: str) -> list[Shown] | None:
        """Invoke ``default.py`` for one URL.

        Args:
            url: The URL, or its part after :data:`BASE`.

        Returns:
            The entries; ``None`` if the listing failed.
        """
        full = url if url.startswith("plugin://") else BASE + url
        path, _, query = full.partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        kodi.plugin_calls.clear()
        entry.run_default()
        (end,) = [c.args for c in kodi.plugin_calls if c.function == "endOfDirectory"]
        if not end["succeeded"]:
            return None
        added = [c.args["items"] for c in kodi.plugin_calls if c.function == "addDirectoryItems"]
        items = [
            found
            for chunk in added
            for found in cast("list[tuple[str, xbmcgui.ListItem, bool]]", chunk)
        ]
        return [_shown(*found) for found in items]

    return request


def _open(get: Get, url: str) -> list[Shown]:
    """Request a list that must succeed.

    Args:
        get: The request function.
        url: The URL.

    Returns:
        The entries.
    """
    listing = get(url)
    assert listing is not None
    return listing


def _folder_url(path: str, version: str = "v2") -> str:
    """Give the URL of a folder's list.

    Args:
        path: The folder path.
        version: The contract version.

    Returns:
        The part after :data:`BASE`.
    """
    return f"/{version}/folders?path={quote(path, safe='')}"


def _art(get: Get, url: str) -> dict[str, dict[str, str]]:
    """Request a list and give the art of its ``folder`` items.

    Args:
        get: The request function.
        url: The URL.

    Returns:
        The art by label.
    """
    found = _open(get, url)
    return {e.label: e.art for e in found if e.properties.get("kind") == "folder"}


def _same(path: str) -> dict[str, str]:
    """Give the art of an item whose three images are one.

    Args:
        path: The image.

    Returns:
        The art.
    """
    return {"thumb": path, "poster": path, "fanart": path}


def _picked(path: str, fanart: str) -> dict[str, str]:
    """Give the art of a folder with an image of its own.

    Args:
        path: The ``thumb`` and ``poster``.
        fanart: The representative picture.

    Returns:
        The art.
    """
    return {"thumb": path, "poster": path, "fanart": fanart}


def _sources(kodi: fakekodi.State, *roots: str) -> None:
    """Define picture Sources whose files are not needed.

    Args:
        kodi: The fake Kodi state.
        *roots: Their paths.
    """
    kodi.write_sources(
        *(SourceEntry(root.rstrip("/").rsplit("/", 1)[-1], (root,)) for root in roots)
    )


def _saw(conn: sqlite3.Connection, **names: str) -> None:
    """Store the ``folder.jpg`` a scan saw in folders of :data:`P`.

    Args:
        conn: A library connection.
        **names: The file's name by folder name; ``root`` is :data:`P` itself.
    """
    rows = {
        P if folder == "root" else f"{P}/{folder}": folder_art.FolderArt(name, "x")
        for folder, name in names.items()
    }
    with db.transaction(conn):
        folder_art.store(conn, rows)


# --- what is the same as in v1 -------------------------------------------------------------------


def _everything(conn: sqlite3.Connection, kodi: fakekodi.State, make_source: SourceBuilder) -> None:
    """Create a library with every kind of item, places shown.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    kodi.settings["location_enabled"] = True
    kodi.settings["location_geocode"] = True
    files = [f"{SAJIN}/{n}.jpg" for n in range(5)] + [f"{SAJIN}/b/c.jpg", f"{SAJIN}/clip.mp4"]
    source = make_source({name: b"x" for name in files}, name="P")
    root = str(source.local_dir)
    place = {"country": "대한민국", "city": "서울", "latitude": 37.5, "longitude": 127.0}
    ids = add(
        conn,
        *(
            record(f"{root}/{name}", root, taken_at="2024-05-03 11:58:21", **place)
            for name in files
        ),
    )
    trip = user_album(conn, "Trip", poster=ids[f"{root}/{SAJIN}/1.jpg"])
    assert trip
    inside = Condition("items", "in", f"{root}/{SAJIN}")
    smart_album(conn, "Box", smart_query({"path": [inside]}))


def _tree(get: Get, version: str) -> dict[str, list[Shown]]:
    """Request every list reachable from a version's root.

    Args:
        get: The request function.
        version: ``v1`` or ``v2``.

    Returns:
        The entries by URL, with the version taken out of every URL.
    """
    pending, seen = [f"{BASE}/{version}/"], {}
    while pending:
        url = pending.pop()
        neutral = url.replace(f"{BASE}/{version}/", "")
        if neutral in seen:
            continue
        listing = _open(get, url)
        folders = [e.url for e in listing if e.is_folder]
        assert [u for u in folders if not u.startswith(f"{BASE}/{version}/")] == []
        pending += folders
        entries = [e._replace(url=e.url.replace(f"{BASE}/{version}/", "")) for e in listing]
        # The random lists have another order, and so another poster, every time.
        if "id=system.random" in neutral:
            entries.sort(key=lambda e: e.url)
        seen[neutral] = [
            e._replace(art={}) if e.url == "albums?id=system.random" else e for e in entries
        ]
    return seen


def test_every_list_is_that_of_v1_but_for_the_added_time_and_the_folder_art(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """Following every folder from ``/v2/`` never leaves it and shows what ``/v1/`` shows.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    _everything(library_db, kodi, make_source)

    old, new = _tree(get, "v1"), _tree(get, "v2")

    kinds = {e.properties.get("kind", "picture") for listing in new.values() for e in listing}
    assert kinds == {"node", "album", "folder", "lastfolder", "year", "city", "picture"}
    expected = {
        url: [
            e._replace(
                art={} if e.properties.get("kind") == "folder" else e.art,
                properties={k: v for k, v in e.properties.items() if k != "added_at"},
            )
            for e in listing
        ]
        for url, listing in old.items()
    }
    found = {
        url: [e._replace(art={}) if e.properties.get("kind") == "folder" else e for e in listing]
        for url, listing in new.items()
    }
    assert found == expected
    assert any("added_at" in e.properties for listing in old.values() for e in listing)


def test_albums_root_lists_the_nodes_then_the_user_albums_with_v2_urls(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """The root of ``/v2/albums``: seven nodes, then the smart ``Box`` and the standard ``Trip``.

    Breaks if an item, a user album above all, opens in ``/v1/``.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    _everything(library_db, kodi, make_source)
    query = "SELECT public_id FROM album WHERE name IN ('Box', 'Trip') ORDER BY name"
    box, trip = (str(row[0]) for row in library_db.execute(query))

    listing = _open(get, "/v2/albums")

    albums = f"{BASE}/v2/albums?id="
    assert [(e.label, e.url, e.properties.get("album_type")) for e in listing] == [
        ("All albums", f"{albums}system.all-albums", None),
        ("System albums", f"{albums}system.system-albums", None),
        ("User albums", f"{albums}system.user-albums", None),
        ("Recently added albums", f"{albums}system.recently-added-albums", None),
        ("Random albums", f"{albums}system.random-albums", None),
        ("Albums by years", f"{albums}system.albums-by-years", None),
        ("Albums by places", f"{albums}system.albums-by-places", None),
        ("Box", f"{albums}{box}", "smart"),
        ("Trip", f"{albums}{trip}", "standard"),
    ]


@pytest.mark.parametrize("url", ["/v2/nothing", "/v2/albums/extra", "/v3/", "/v3/albums"])
def test_unknown_route_or_version_fails(get: Get, url: str) -> None:
    """The errors of §3 hold below ``/v2/`` as well.

    Args:
        get: The request function.
        url: The path.
    """
    assert get(url) is None


def test_picture_items_have_no_added_time_and_a_video_has_no_art(
    get: Get, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """§8.1: everything else a ``/v1/`` picture has stays.

    Args:
        get: The request function.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"x", "b.mp4": b"x"}, name="P")
    root = str(source.local_dir)
    add(library_db, record(f"{root}/a.jpg", root), record(f"{root}/b.mp4", root))

    image, video = _open(get, _folder_url(root))

    assert image.art == _same(f"{root}/a.jpg")
    assert image.properties == {
        "media_type": "image", "date": "2024-01-01", "year": "2024", "last_folder": "P",
        "folder1": "P",
    }  # fmt: skip
    assert (video.art, "added_at" in video.properties) == ({}, False)


# --- §8.2 folder art -----------------------------------------------------------------------------

COMPOSITE = "image://picturefolder@%2fm%2fP%2fbox%2f/"
# Below ``box`` the representative picture is ``0/r.jpg``: ``0`` sorts before every direct picture,
# so each rule of the order gives another image.
DEEP = f"{P}/box/0/r.jpg"


@pytest.mark.parametrize(
    ("direct", "folder_jpg", "expected"),
    [
        (4, "Folder.JPG", _picked(f"{P}/box/Folder.JPG", DEEP)),
        (4, None, _picked(COMPOSITE, DEEP)),
        (5, None, _picked(COMPOSITE, DEEP)),
        (3, None, _picked(f"{P}/box/n2.jpg", DEEP)),
        (1, None, _picked(f"{P}/box/n2.jpg", DEEP)),
        (0, None, _same(DEEP)),
        (0, "folder.jpg", _picked(f"{P}/box/folder.jpg", DEEP)),
    ],
    ids=["folder-jpg", "four", "five", "three", "one", "none", "folder-jpg-alone"],
)
def test_folder_art_follows_kodis_order(
    get: Get,
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    direct: int,
    folder_jpg: str | None,
    expected: dict[str, str],
) -> None:
    """``folder.jpg``, then four direct pictures, then the first one, then the representative.

    ``n2`` comes before ``n10`` in natural order. A video is no direct picture.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        direct: How many images are directly in the folder.
        folder_jpg: The ``folder.jpg`` the scan saw.
        expected: The folder's art.
    """
    _sources(kodi, f"{P}/")
    names = ["n10.jpg", "n2.jpg", "n30.jpg", "n4.jpg", "n5.jpg"]
    if direct == 1:
        names = ["n2.jpg"]
    add(
        library_db,
        record(DEEP),
        record(f"{P}/box/a.mp4"),
        *(record(f"{P}/box/{name}") for name in names[:direct]),
    )
    if folder_jpg is not None:
        _saw(library_db, box=folder_jpg)

    assert _art(get, _folder_url(P)) == {"box": expected}


def test_folder_of_videos_has_only_a_folder_jpg_or_no_art(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Without an image below it a folder has no ``fanart``; ``folder.jpg`` still counts.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _sources(kodi, f"{P}/")
    add(library_db, record(f"{P}/bare/a.mp4"), record(f"{P}/named/sub/a.mp4"))
    _saw(library_db, named="folder.jpg")

    jpg = f"{P}/named/folder.jpg"
    assert _art(get, _folder_url(P)) == {"bare": {}, "named": {"thumb": jpg, "poster": jpg}}


@pytest.mark.parametrize("label", [KODI_20, "", "Busy"], ids=["20", "empty", "unreadable"])
def test_kodi_without_the_composite_shows_the_representative_instead(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State, label: str
) -> None:
    """Kodi 20 cannot load ``picturefolder``; the rules before and after it stay.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        label: ``System.BuildVersion``.
    """
    kodi.info_labels[VERSION_LABEL] = label
    _sources(kodi, f"{P}/")
    add(
        library_db,
        record(DEEP),
        *(record(f"{P}/box/{n}.jpg") for n in range(1, 5)),
        record(f"{P}/few/a/r.jpg"),
        record(f"{P}/few/b.jpg"),
        *(record(f"{P}/named/{n}.jpg") for n in range(1, 5)),
    )
    _saw(library_db, named="folder.jpg")

    assert _art(get, _folder_url(P)) == {
        "box": _same(DEEP),
        "few": _picked(f"{P}/few/b.jpg", f"{P}/few/a/r.jpg"),
        "named": _picked(f"{P}/named/folder.jpg", f"{P}/named/1.jpg"),
    }


def test_generate_thumbnails_off_leaves_only_the_representative(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Kodi then looks for no folder thumbnail at all, not even ``folder.jpg``.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    kodi.kodi_settings["pictures.generatethumbs"] = False
    _sources(kodi, f"{P}/")
    add(library_db, record(DEEP), *(record(f"{P}/box/{n}.jpg") for n in range(1, 5)))
    _saw(library_db, box="folder.jpg")

    assert _art(get, _folder_url(P)) == {"box": _same(DEEP)}


def test_unreadable_setting_counts_as_on_and_is_logged(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """On is Kodi's default.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    kodi.jsonrpc_errors.add("Settings.GetSettingValue")
    _sources(kodi, f"{P}/")
    add(library_db, record(DEEP), record(f"{P}/box/1.jpg"))

    assert _art(get, _folder_url(P)) == {"box": _picked(f"{P}/box/1.jpg", DEEP)}
    warnings = [message for message, level in kodi.log if level == xbmc.LOGWARNING]
    assert [m for m in warnings if "pictures.generatethumbs" in m] == warnings != []


def test_roots_and_are_in_albums_follow_the_order_too(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The Source root shows its ``folder.jpg``; the album's folder item its composite.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _sources(kodi, f"{P}/")
    add(library_db, record(DEEP), *(record(f"{P}/box/{n}.jpg") for n in range(1, 5)))
    _saw(library_db, root="folder.jpg")
    album = smart_album(library_db, "In", smart_query({"path": [Condition("items", "in", P)]}))

    assert _art(get, "/v2/folders") == {"P": _picked(f"{P}/folder.jpg", DEEP)}
    assert _art(get, f"/v2/albums?id={album}") == {"box": _picked(COMPOSITE, DEEP)}


@pytest.mark.parametrize("media", ["image", "video"])
def test_media_parameter_does_not_change_the_art(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State, media: str
) -> None:
    """A list of videos only still shows the folder as Kodi would.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        media: The ``media`` value.
    """
    _sources(kodi, f"{P}/")
    add(
        library_db,
        record(DEEP),
        record(f"{P}/box/v.mp4"),
        *(record(f"{P}/box/{n}.jpg") for n in range(1, 5)),
    )

    assert _art(get, f"{_folder_url(P)}&media={media}") == {"box": _picked(COMPOSITE, DEEP)}


def test_v1_folder_items_keep_the_representative_and_ask_kodi_nothing(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """``/v1/`` stays as it was, whatever the scan saw.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _sources(kodi, f"{P}/")
    add(library_db, record(DEEP), *(record(f"{P}/box/{n}.jpg") for n in range(1, 5)))
    _saw(library_db, box="folder.jpg")
    kodi.info_label_queries.clear()

    assert _art(get, _folder_url(P, "v1")) == {"box": _same(DEEP)}
    assert VERSION_LABEL not in kodi.info_label_queries


# --- the paths the art uses ----------------------------------------------------------------------


def test_art_paths_keep_the_disk_notation_and_lose_the_credentials(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The server knows the folder by its NFD name; the folder key is NFC.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    root = "smb://nas/pics"
    _sources(kodi, "smb://user:pw@NAS/pics/")
    files = [("four", n) for n in range(4)] + [("named", 0)]
    add(
        library_db,
        *(
            record(f"{root}/{SAJIN} {kind}/{n}.jpg", root, rel_path=f"{SAJIN_NFD} {kind}/{n}.jpg")
            for kind, n in files
        ),
    )
    with db.transaction(library_db):
        folder_art.store(
            library_db, {f"{root}/{SAJIN} named": folder_art.FolderArt("FOLDER.jpg", "x")}
        )

    art = _art(get, _folder_url(root))

    # 사진 in NFD: U+1109 U+1161 U+110C U+1175 U+11AB.
    nfd = "%e1%84%89%e1%85%a1%e1%84%8c%e1%85%b5%e1%86%ab"
    assert {label: found["thumb"] for label, found in art.items()} == {
        f"{SAJIN} four": f"image://picturefolder@smb%3a%2f%2fNAS%2fpics%2f{nfd}%20four%2f/",
        f"{SAJIN} named": f"smb://NAS/pics/{SAJIN_NFD} named/FOLDER.jpg",
    }


def test_a_file_of_two_sources_is_one_direct_picture(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Two files with two records each are two pictures: no composite.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _sources(kodi, f"{P}/", f"{P}/box/")
    names = ("a.jpg", "b.jpg")
    add_records(
        library_db,
        *(record(f"{P}/box/{name}", root) for root in (P, f"{P}/box") for name in names),
    )

    assert _art(get, _folder_url(P)) == {"box": _same(f"{P}/box/a.jpg")}


def test_folder_above_a_nested_source_gets_its_path_from_that_sources_record(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The file's shown record belongs to the inner Source, whose root is below the folder.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _sources(kodi, f"{P}/", f"{P}/box/in/")
    key = f"{P}/box/in/a.jpg"
    add_records(library_db, record(key, f"{P}/box/in"), record(key, P))
    _saw(library_db, box="folder.jpg")

    assert _art(get, _folder_url(P)) == {"box": _picked(f"{P}/box/folder.jpg", key)}


def test_restricted_source_never_supplies_a_path_or_a_picture(
    get: Get, library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The outer Source is not shared: its records come first but its access root is not used.

    The hidden part ``box/no`` of the open Source counts neither as a direct picture nor as its
    representative.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    kodi.write_sources(
        SourceEntry("P", ("smb://u:p@SECRET/P/",), allowsharing="false"),
        SourceEntry("open", ("smb://u:p@Secret/P/open/",)),
        SourceEntry("no", ("smb://u:p@secret/P/open/box/0/",), allowsharing="false"),
    )
    outer, inner = "smb://secret/P", "smb://secret/P/open"
    names = [f"box/{n}.jpg" for n in range(1, 5)]
    add_records(
        library_db,
        *(record(f"{inner}/{name}", outer) for name in names),
        *(record(f"{inner}/{name}", inner) for name in ["box/0/x.jpg", *names]),
    )
    with db.transaction(library_db):
        folder_art.store(library_db, {inner: folder_art.FolderArt("folder.jpg", "x")})

    first = "smb://Secret/P/open/box/1.jpg"
    composite = "image://picturefolder@smb%3a%2f%2fSecret%2fP%2fopen%2fbox%2f/"
    assert _art(get, "/v2/folders") == {"open": _picked("smb://Secret/P/open/folder.jpg", first)}
    assert _art(get, _folder_url(inner)) == {"box": _picked(composite, first)}


def test_folder_jpg_a_scan_saw_is_shown(
    get: Get, kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """End to end: the default patterns exclude ``Folder.jpg``, the scan still notes it.

    Args:
        get: The request function.
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    source = make_source(
        {f"{SAJIN_NFD}/a.jpg": b"x", f"{SAJIN_NFD}/Folder.jpg": b"x"}, kind="smb", name="P"
    )
    scan([source.path])

    folder = f"smb://nas/P/{SAJIN_NFD}"
    assert _art(get, _folder_url("smb://nas/P")) == {
        SAJIN: _picked(f"{folder}/Folder.jpg", f"{folder}/a.jpg")
    }


# --- what a listing costs ------------------------------------------------------------------------


class _Cost(NamedTuple):
    """What one listing asked for.

    Attributes:
        statements: The SQL statements but those of the folder views, which run one per folder.
        version_reads: How often Kodi's version was read.
        setting_reads: How often ``pictures.generatethumbs`` was read.
    """

    statements: int
    version_reads: int
    setting_reads: int


def _cost(get: Get, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, url: str) -> _Cost:
    """Request a list and count what it asked for.

    Args:
        get: The request function.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        url: The URL.

    Returns:
        The counts.
    """
    statements: list[str] = []
    requests: list[str] = []
    real_open, real_call = db.open_library, xbmc.executeJSONRPC

    def traced() -> sqlite3.Connection:
        """Open the library and record its statements.

        Returns:
            The connection.
        """
        conn = real_open()
        conn.set_trace_callback(statements.append)
        return conn

    def recording(command: str) -> str:
        """Note a JSON-RPC method, then let the fake answer.

        Args:
            command: The request.

        Returns:
            The answer.
        """
        requests.append(json.loads(command)["method"])
        return real_call(command)

    kodi.info_label_queries.clear()
    with monkeypatch.context() as patch:
        patch.setattr(db, "open_library", traced)
        patch.setattr(xbmc, "executeJSONRPC", recording)
        _open(get, url)
    views = "SELECT id, media_type, added_at FROM picture"
    return _Cost(
        sum(1 for s in statements if not s.startswith(views)),
        kodi.info_label_queries.count(VERSION_LABEL),
        requests.count("Settings.GetSettingValue"),
    )


def _boxes(conn: sqlite3.Connection, names: range) -> None:
    """Register folders with four pictures each.

    Args:
        conn: A library connection.
        names: The folder numbers.
    """
    add(conn, *(record(f"{P}/box{n}/{i}.jpg") for n in names for i in range(4)))


def test_a_listing_reads_settings_once_and_runs_no_query_per_folder(
    get: Get,
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Thirty folders cost the statements of three, beside the folder views of ``/v1/``.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _sources(kodi, f"{P}/")
    _boxes(library_db, range(3))
    few = _cost(get, kodi, monkeypatch, _folder_url(P))
    _boxes(library_db, range(3, 30))

    many = _cost(get, kodi, monkeypatch, _folder_url(P))

    assert many == few
    assert many[1:] == (1, 1)


@pytest.mark.parametrize("url", ["/v2/", "/v2/albums", "/v2/dates", _folder_url(f"{P}/box0")])
def test_a_list_without_folder_items_reads_no_kodi_setting(
    get: Get,
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    """Neither the version nor the setting is needed there.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        url: The list.
    """
    _sources(kodi, f"{P}/")
    _boxes(library_db, range(1))

    assert _cost(get, kodi, monkeypatch, url)[1:] == (0, 0)


def test_folder_items_never_touch_the_file_system(
    get: Get,
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A list of folders asks Kodi for nothing below the Source, which may be a slow server.

    Args:
        get: The request function.
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _sources(kodi, f"{P}/")
    _boxes(library_db, range(2))
    _saw(library_db, box0="folder.jpg")
    asked: list[str] = []

    def watch(name: str, real: Callable[..., object]) -> Callable[..., object]:
        """Record the paths a function is asked for.

        Args:
            name: The function's name.
            real: The function.

        Returns:
            The recording function.
        """

        def call(argument: str, *rest: object) -> object:
            """Note the call, then make it.

            Args:
                argument: The path or request.
                *rest: The other arguments.

            Returns:
                What the function gives.
            """
            if P in argument:
                asked.append(f"{name} {argument}")
            return real(argument, *rest)

        return call

    for name in ("exists", "listdir", "Stat"):
        monkeypatch.setattr(xbmcvfs, name, watch(name, getattr(xbmcvfs, name)))
    monkeypatch.setattr(xbmc, "executeJSONRPC", watch("JSON-RPC", xbmc.executeJSONRPC))

    art: Mapping[str, dict[str, str]] = _art(get, _folder_url(P))

    assert art["box0"]["thumb"] == f"{P}/box0/folder.jpg"
    assert asked == []
