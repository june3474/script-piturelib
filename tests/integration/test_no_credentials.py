"""No credential of a Source is stored, logged or listed after any write (T141, SC-005, AC 10).

One SMB picture Source carries its credentials in its ``sources.xml`` path, URL-encoded as Kodi
writes them, and no password-store entry: the fake opens it only through those credentials. The
export goes to a second share of the same server, picked in Kodi's browser with the credentials in
its path. Then every write operation runs the way the user starts it:

- scan ("Scan recursively" on the Source in the context menu), add one picture ("Add to
  PictureLib" on the file), remove a folder with "Remove, never add again";
- albums: a standard album with a folder and a picture member and a poster, edited (renamed), a
  smart album, and an album deletion, each in its write job as the album managers run them (the
  windows themselves are left out: they only pass the library's own credential-free keys);
- export to the second share, import of that file back (after the album deletion, so the import
  adds it again);
- clean library, after a file was deleted from the share;
- recursive slideshows of a folder and of an album from their context menu, and Kodi reading
  each slideshow's ``/internal/`` list.

Then every ``/v1/`` list is read, starting from ``/v1/`` and following every folder item, and the
credential strings are searched in: the database file bytes and its WAL (kept by a connection held
open), the backups, the slideshow token files, the export file, the whole fake log, every
``/v1/`` output, every progress dialog's ``create`` and ``update`` texts; and also the dialogs,
the builtins and the window properties, which are just as visible.

The strings searched are the user name, the password raw, URL-encoded and URL-encoded twice, and
an alphanumeric run of the password that every percent-encoding keeps; case is ignored, since
identity keys lower-case the authority. What the search cannot see: a credential stored in an
encoding other than UTF-8 and percent-encoding (base64, UTF-16), or split across two strings.

Each location must also hold the content it is expected to hold (the credential-free path of the
Source, the file names, the record IDs), so an empty or never-written location cannot pass; and
the ``/internal/`` slideshow list, which Kodi alone reads, must hold the credentials (PRD §9.4),
which shows that they reached the add-on and were used.
"""

from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path
from typing import Callable, Dict, Iterator, List, NamedTuple

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source
from picturelib import entry
from picturelib.domain.albums import Folder, Member, Picture
from picturelib.domain.smart import Condition
from picturelib.library import albums, writer
from picturelib.lookup import router
from picturelib.slideshow import launch
from picturelib.storage import db
from picturelib.ui import transfer

from integration.library_builder import smart_query

USER = "plUserQ7x"
PASSWORD = "Kq3TmV8x?Zw@9#p"
ENCODED = "Kq3TmV8x%3FZw%409%23p"  # PASSWORD with each reserved character percent-encoded
CREDENTIALS = f"{USER}:{ENCODED}"
# Every form the credentials could be stored in; "Kq3TmV8x" survives any percent-encoding.
NEEDLES = (USER, PASSWORD, ENCODED, "Kq3TmV8x%253FZw%25409%2523p", "Kq3TmV8x")
SHARE = "가족사진"  # "family photos"
EXPORT_SHARE = "내보내기"  # "export"
KEY_ROOT = f"smb://nas/{SHARE}"  # the Source's identity root: no credentials
ADDON_DATA = ("addon_data", "script.picturelib")
BASE = "plugin://script.picturelib"
SEOUL = (37.5665, 126.978)

JpegBuilder = Callable[..., bytes]
Mp4Builder = Callable[..., bytes]
Texts = Dict[str, List[str]]


class Found(NamedTuple):
    """Everything the add-on left where a credential could end up.

    Attributes:
        database: The database file, its WAL and shared memory, by file name.
        backups: The backup files, by file name.
        tokens: The slideshow token files, by file name.
        exports: The export files written to the export share, by file name.
        log: Every line of the fake log.
        v1: Every string of every ``/v1/`` listing, by URL.
        progress: Every progress dialog's heading and texts, ``create`` and ``update``.
        shown: Every dialog argument, builtin and window property.
        internal: Every string of the ``/internal/`` slideshow listings.
    """

    database: dict[str, bytes]
    backups: dict[str, bytes]
    tokens: dict[str, bytes]
    exports: dict[str, bytes]
    log: list[str]
    v1: Texts
    progress: list[str]
    shown: list[str]
    internal: list[str]


def _strings(value: object, seen: set[int] | None = None) -> Iterator[str]:
    """Yield every string inside a value: containers and the attributes of objects, deeply.

    Args:
        value: Any value, such as a ``ListItem`` or a plug-in call's arguments.
        seen: The IDs of the objects already walked, against cycles.

    Yields:
        The strings.
    """
    seen = set() if seen is None else seen
    if isinstance(value, str):
        yield value
        return
    if id(value) in seen or value is None or isinstance(value, (int, float, bytes)):
        return
    seen.add(id(value))
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from _strings(key, seen)
            yield from _strings(inner, seen)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for inner in value:
            yield from _strings(inner, seen)
    elif hasattr(value, "__dict__"):
        yield from _strings(vars(value), seen)


def _hits(texts: list[str]) -> list[str]:
    """List the texts that hold a credential string in any of its forms, case ignored.

    Args:
        texts: The texts.

    Returns:
        The texts that do.
    """
    return [text for text in texts if any(n.lower() in text.lower() for n in NEEDLES)]


def _byte_hits(files: dict[str, bytes]) -> list[str]:
    """List the files whose bytes hold a credential string in any of its forms, case ignored.

    Args:
        files: File name to bytes.

    Returns:
        ``"<file>: <needle>"`` per hit.
    """
    return [
        f"{name}: {needle}"
        for name, data in files.items()
        for needle in NEEDLES
        if needle.lower().encode("utf-8") in data.lower()
    ]


def _read_files(folder: Path, pattern: str) -> dict[str, bytes]:
    """Read the files of a folder that match a pattern.

    Args:
        folder: The folder.
        pattern: A glob pattern.

    Returns:
        File name to bytes; empty if the folder does not exist.
    """
    return {path.name: path.read_bytes() for path in sorted(folder.glob(pattern)) if path.is_file()}


def _focus(monkeypatch: pytest.MonkeyPatch, path: str, **properties: str) -> None:
    """Open the context menu on an item, as Kodi sets ``sys.listitem``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        path: The item's path, as the window has it (credentials included).
        **properties: Item properties, ``_`` standing for the first ``.``.
    """
    item = xbmcgui.ListItem(path=path)
    for name, value in properties.items():
        item.setProperty(name.replace("_", ".", 1), value)
    monkeypatch.setattr(sys, "listitem", item, raising=False)


def _list(kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, url: str) -> list[object]:
    """Invoke the plug-in on a URL as Kodi does and return the directory calls it made.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        url: The full plug-in URL.

    Returns:
        The ``xbmcplugin`` calls of this invocation.
    """
    before = len(kodi.plugin_calls)
    path, _, query = url.partition("?")
    monkeypatch.setattr(sys, "argv", [path, "7", f"?{query}" if query else ""])
    router.route(url)
    return list(kodi.plugin_calls[before:])


def _folder_urls(calls: list[object]) -> list[str]:
    """List the URLs of the folder items of one listing.

    Args:
        calls: The listing's ``xbmcplugin`` calls.

    Returns:
        The folder URLs, in order.
    """
    urls: list[str] = []
    for call in calls:
        assert isinstance(call, fakekodi.PluginCall)
        if call.function == "addDirectoryItems":
            items = call.args["items"]
            assert isinstance(items, list)
            urls += [url for url, _, is_folder in items if is_folder]
        elif call.function == "addDirectoryItem" and call.args["isFolder"]:
            urls.append(str(call.args["url"]))
    return urls


def _crawl_v1(kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch) -> Texts:
    """Read every ``/v1/`` list reachable from ``/v1/`` through folder items.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        Every string of each listing, by URL.
    """
    outputs: Texts = {}
    queue = [f"{BASE}/v1/"]
    while queue and len(outputs) < 500:
        url = queue.pop(0)
        if url in outputs or not url.startswith(f"{BASE}/v1/"):
            continue
        calls = _list(kodi, monkeypatch, url)
        outputs[url] = list(_strings(calls))
        queue += _folder_urls(calls)
    return outputs


def _make_sources(
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> Source:
    """Create the inline-credential Source and the export share, with no password-store entry.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        tmp_path: pytest's per-test directory, for the export share.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.

    Returns:
        The picture Source.
    """
    monkeypatch.setattr(fakekodi, "SMB_CREDENTIALS", CREDENTIALS)
    taken = "2024:05:03 11:58:21"
    tree = {
        "2024/서울/a.jpg": jpeg_bytes(taken=taken, gps=SEOUL),
        "2024/서울/b.jpg": jpeg_bytes(taken=taken, gps=SEOUL),
        "2024/부산/c.mp4": mp4_bytes(3_800_000_000),
        "2023/old/d.jpg": jpeg_bytes(),
        "2023/old/e.jpg": jpeg_bytes(),
        "notes.txt": b"not a picture",
    }
    source = kodi.add_source(tree, kind="smb", credentials="inline", name=SHARE)
    (tmp_path / "export").mkdir()
    kodi.add_smb_share("nas", EXPORT_SHARE, tmp_path / "export")
    return source


def _scan_add_and_remove(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, source: Source, jpeg_bytes: JpegBuilder
) -> None:
    """Scan the Source, add a new picture, and remove a folder with "never add again".

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        source: The picture Source.
        jpeg_bytes: The JPEG builder.
    """
    _focus(monkeypatch, source.path)
    kodi.script_dialog("select", 0)  # Scan recursively
    entry.run_context_library()
    (source.local_dir / "2024" / "서울" / "new.jpg").write_bytes(jpeg_bytes(gps=SEOUL))
    _focus(monkeypatch, f"{source.path}2024/서울/new.jpg")
    kodi.script_dialog("select", 0)  # Add to PictureLib
    entry.run_context_library()
    _focus(monkeypatch, f"{source.path}2023/old/")
    kodi.script_dialog("select", 1)  # Remove from PictureLib
    kodi.script_dialog("yesnocustom", 0)  # Remove, never add again
    entry.run_context_library()


def _picture(rel_path: str) -> Picture:
    """Look a registered picture up by its path below the Source, as the album manager lists it.

    Not by its identity key: a key that kept the credentials must still reach the searches.

    Args:
        rel_path: The path below the Source root.

    Returns:
        The picture member, with its key as stored.
    """
    conn = db.open_library()
    try:
        picture_id, key = conn.execute(
            "SELECT id, identity_key FROM picture WHERE rel_path = ?", (rel_path,)
        ).fetchone()
    finally:
        conn.close()
    return Picture(int(picture_id), str(key))


def _edit_albums() -> tuple[str, str]:
    """Create, edit and delete albums in their write jobs, as the album managers do.

    Returns:
        The public IDs of the standard album and of the deleted smart album.
    """
    picture = _picture("2024/서울/a.jpg")
    members: list[Member] = [Folder(picture.identity_key.rsplit("/", 1)[0]), picture]
    saved = writer.run_write_job(
        "album_edit",
        30236,
        lambda job: albums.save_standard(job.conn, None, "가족 여행", picture.picture_id, members),
    )
    assert saved is not None
    renamed = writer.run_write_job(
        "album_edit",
        30236,
        lambda job: albums.save_standard(job.conn, saved.public_id, "서울 여행", None, members),
    )
    assert renamed is not None
    query = smart_query({"folder": [Condition("last_folder", "eq", "서울")]})
    smart = writer.run_write_job(
        "album_edit", 30236, lambda job: albums.save_smart(job.conn, None, "서울", None, query)
    )
    assert smart is not None
    return saved.public_id, smart.public_id


def _delete_album(public_id: str) -> None:
    """Delete a user album in its write job, as the album list does.

    Args:
        public_id: The album.
    """
    writer.run_write_job(
        "album_delete", 30208, lambda job: albums.delete_albums(job.conn, [public_id])
    )


def _slideshows(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, source: Source, album: str
) -> list[str]:
    """Play a folder and an album as recursive slideshows, and let Kodi read their lists.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        source: The picture Source.
        album: The public ID of an album to play.

    Returns:
        Every string of the ``/internal/`` listings Kodi read.
    """
    _focus(monkeypatch, f"{source.path}2024/")
    entry.run_context_slideshow()
    _focus(
        monkeypatch,
        f"{BASE}/v1/albums?id={album}",
        picturelib_kind="album",
        picturelib_public_id=album,
    )
    entry.run_context_slideshow()
    return [text for url in _played(kodi) for text in _strings(_list(kodi, monkeypatch, url))]


def _played(kodi: fakekodi.State) -> list[str]:
    """List the lists of the slideshows started so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The plug-in URL of each ``SlideShow`` builtin, in order.
    """
    return [b[len("SlideShow(") : -1] for b in kodi.builtins if b.startswith("SlideShow(")]


def _export_and_import(kodi: fakekodi.State, tmp_path: Path, smart: str) -> None:
    """Export to the export share, delete an album, then import the export back.

    Args:
        kodi: The fake Kodi state.
        tmp_path: pytest's per-test directory, holding the export share.
        smart: The album to delete between the two, so the import adds it again.
    """
    share = f"smb://{CREDENTIALS}@nas/{EXPORT_SHARE}/"
    kodi.script_dialog("browse", share)
    transfer.run_export()
    (written,) = (tmp_path / "export").glob("*.json")
    _delete_album(smart)
    kodi.script_dialog("browse", share + written.name)
    kodi.script_dialog("yesno", True)
    transfer.run_import()


def _clean(kodi: fakekodi.State, source: Source) -> None:
    """Delete a file from the share, as the user would, then clean the library.

    Args:
        kodi: The fake Kodi state.
        source: The picture Source.
    """
    (source.local_dir / "2024" / "서울" / "b.jpg").unlink()
    kodi.script_dialog("yesno", True)
    entry.ACTIONS["clean"]({"action": "clean"})


def _addon_data(kodi: fakekodi.State) -> Path:
    """Give the add-on's local data folder.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``special://profile/addon_data/script.picturelib`` as a local path.
    """
    return kodi.special["profile"].joinpath(*ADDON_DATA)


def _collect(kodi: fakekodi.State, tmp_path: Path, v1: Texts, internal: list[str]) -> Found:
    """Gather every location to search.

    Args:
        kodi: The fake Kodi state.
        tmp_path: pytest's per-test directory, holding the export share.
        v1: The ``/v1/`` outputs.
        internal: The ``/internal/`` outputs.

    Returns:
        The locations.
    """
    data = _addon_data(kodi)
    progress = [
        text
        for record in kodi.progress
        for text in [record.heading, record.message, *_strings(record.updates)]
    ]
    shown = list(_strings([call.args for call in kodi.dialog_calls]))
    shown += kodi.builtins + list(_strings(kodi.window_properties))
    return Found(
        database=_read_files(data, "MyPictures.db*"),
        backups=_read_files(data / "backups", "*"),
        tokens=_read_files(data / "slideshow", "*"),
        exports=_read_files(tmp_path / "export", "*"),
        log=[message for message, _ in kodi.log],
        v1=v1,
        progress=progress,
        shown=shown,
        internal=internal,
    )


@pytest.fixture
def found(
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> Iterator[Found]:
    """Run every write operation on the inline-credential Source and gather every location.

    A connection stays open from the start to the end, so the WAL file is never checkpointed
    away and its bytes are searched as written.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        tmp_path: pytest's per-test directory.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.

    Yields:
        The locations.
    """
    holder = db.open_library()
    try:
        source = _make_sources(kodi, monkeypatch, tmp_path, jpeg_bytes, mp4_bytes)
        _scan_add_and_remove(kodi, monkeypatch, source, jpeg_bytes)
        standard, smart = _edit_albums()
        internal = _slideshows(kodi, monkeypatch, source, standard)
        _export_and_import(kodi, tmp_path, smart)
        _clean(kodi, source)
        v1 = _crawl_v1(kodi, monkeypatch)
        yield _collect(kodi, tmp_path, v1, internal)
    finally:
        holder.close()


def _job_kinds(kodi: fakekodi.State) -> list[tuple[str, str]]:
    """List the write jobs of the library.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    conn = db.open_library()
    try:
        rows = conn.execute("SELECT kind, status FROM write_job ORDER BY id").fetchall()
    finally:
        conn.close()
    return [(str(kind), str(status)) for kind, status in rows]


def test_every_write_operation_ran_and_succeeded(kodi: fakekodi.State, found: Found) -> None:
    """The scenario did its work: each write job succeeded, so each location saw real data.

    Catches: a scenario step that silently did nothing (a wrong menu choice, a refused save),
    which would leave the searches below with nothing to find.

    Args:
        kodi: The fake Kodi state.
        found: The locations.
    """
    assert _job_kinds(kodi) == [
        ("scan", "succeeded"),
        ("add", "succeeded"),
        ("remove", "succeeded"),
        ("album_edit", "succeeded"),
        ("album_edit", "succeeded"),
        ("album_edit", "succeeded"),
        ("album_delete", "succeeded"),
        ("import", "succeeded"),
        ("clean", "succeeded"),
    ]
    assert [url.startswith(launch.SLIDESHOW_URL) for url in _played(kodi)] == [True, True]


def test_kodi_opened_the_source_through_its_credentials(found: Found) -> None:
    """The ``/internal/`` slideshow list carries the credentials: they reached the add-on.

    The share has no password-store entry, so nothing opened it without them; this list is what
    Kodi's slideshow opens the files with (PRD §9.4).

    Args:
        found: The locations.
    """
    expected = f"smb://{CREDENTIALS}@nas/{SHARE}/2024/서울/a.jpg"

    assert expected in found.internal


def test_database_and_its_wal_hold_the_source_but_no_credentials(found: Found) -> None:
    """The database file and the WAL hold the credential-free keys, never the credentials.

    The writes are still in the WAL: the connection held open keeps it from being checkpointed.

    Args:
        found: The locations.
    """
    key = f"{KEY_ROOT}/2024/서울".encode()

    assert sorted(found.database) == ["MyPictures.db", "MyPictures.db-shm", "MyPictures.db-wal"]
    assert key in found.database["MyPictures.db-wal"]
    assert _byte_hits(found.database) == []


def test_backups_hold_the_source_but_no_credentials(found: Found) -> None:
    """The import's backup copies the library with its keys, and no credentials.

    Args:
        found: The locations.
    """
    assert found.backups
    assert all(f"{KEY_ROOT}/2024".encode() in data for data in found.backups.values())
    assert _byte_hits(found.backups) == []


def test_token_files_hold_record_ids_but_no_credentials(found: Found) -> None:
    """Each slideshow token file holds the IDs it plays, and nothing that names a path.

    Args:
        found: The locations.
    """
    lists = [json.loads(data)["ids"] for data in found.tokens.values()]

    assert len(lists) == 2 and all(lists)
    assert _byte_hits(found.tokens) == []


def test_export_file_holds_the_keys_but_no_credentials(found: Found) -> None:
    """The export file lists the pictures by their credential-free keys.

    Args:
        found: The locations.
    """
    ((name, data),) = found.exports.items()
    keys = [picture["key"] for picture in json.loads(data)["pictures"]]

    assert f"{KEY_ROOT}/2024/서울/a.jpg" in keys
    assert _byte_hits(found.exports) == []


def test_log_names_the_source_without_credentials(found: Found) -> None:
    """The log names the export's credentialed path with the credentials hidden, nothing more.

    Args:
        found: The locations.
    """
    assert any(f"smb://<CRED>@nas/{EXPORT_SHARE}/" in line for line in found.log)
    assert _hits(found.log) == []


def test_every_v1_list_shows_the_pictures_without_credentials(found: Found) -> None:
    """The external lists show the Source's pictures by credential-free paths only.

    Args:
        found: The locations.
    """
    texts = [text for listing in found.v1.values() for text in listing]

    assert len(found.v1) > 10
    assert f"{KEY_ROOT}/2024/서울/a.jpg" in texts
    assert {url: hits for url, hits in ((u, _hits(t)) for u, t in found.v1.items()) if hits} == {}


def test_progress_dialogs_show_the_work_without_credentials(found: Found) -> None:
    """The progress dialogs name the Source's folders, never its credentials.

    Every ``create`` and ``update`` text is searched.

    Args:
        found: The locations.
    """
    assert any("서울" in text for text in found.progress)
    assert _hits(found.progress) == []


def test_dialogs_builtins_and_window_properties_show_no_credentials(found: Found) -> None:
    """What else the user or a skin sees: dialogs, builtins and window properties.

    Args:
        found: The locations.
    """
    assert found.shown
    assert _hits(found.shown) == []


def test_needles_are_found_in_the_credentialed_source_path() -> None:
    """The search finds each form of the credentials, also with another case.

    Catches: a needle list that cannot match what Kodi writes, which would pass every search.
    """
    path = f"smb://{CREDENTIALS}@nas/{SHARE}/"

    assert (
        _hits([path, path.lower(), urllib.parse.quote(path), PASSWORD]),
        _byte_hits({"x": urllib.parse.quote(path, safe="").upper().encode()}),
    ) == (
        [path, path.lower(), urllib.parse.quote(path), PASSWORD],
        [
            "x: plUserQ7x",
            "x: Kq3TmV8x%253FZw%25409%2523p",
            "x: Kq3TmV8x",
        ],
    )
