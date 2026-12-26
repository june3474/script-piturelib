"""Tests for the plug-in router ``lookup/router.py`` (tasks T070, contracts/external-lookup.md).

What the router owns:

- Parsing ``plugin://script.picturelib/<version>/<route>?<query>``: query values are UTF-8
  percent-decoded, a repeated parameter keeps its first value, and a blank value is kept.
- Dispatch by the first path segment: ``v1`` and ``v2`` to the external lookup contract,
  ``internal`` to a separate handler seam (the slideshow list of US4, tested in
  ``test_internal_slideshow.py``),
  anything else (``v3``, unknown) ends the listing with ``succeeded=False`` (external-lookup §3).
- Spec FR-035: a value that could become SQL or a file path (public ID, folder path, name, country,
  city) reaches the repository and service functions only as a plain function argument; a value
  that must be a number (``year``, ``limit``, ``offset``) is checked first and, if malformed,
  answered with a successful empty list without any repository call.
- An unexpected error in a handler ends the listing once with ``succeeded=False`` and logs a
  traceback with credentials hidden.

The repository layer is replaced here by recording stand-ins with the real signatures (the one
place a test double is appropriate: the test is about what reaches it). Everything else is real:
the library file in the fake ``addon_data``, the plug-in output in the fake ``xbmcplugin``.
"""

from __future__ import annotations

import sqlite3
import sys
from typing import Collection, Mapping, NamedTuple, Sequence, Tuple, cast
from urllib.parse import quote

import fakekodi
import pytest
import xbmc
import xbmcaddon
from picturelib.kodi import plugin
from picturelib.kodi.plugin import Item
from picturelib.library import albums
from picturelib.lookup import router
from picturelib.storage import browse, db, readmodels
from picturelib.storage.browse import City
from picturelib.storage.readmodels import AlbumRow, FolderView

HANDLE = 3
ROOT = "/m/P"  # the one Source root of the stand-in library
BASE = "plugin://script.picturelib"
HOSTILE = [
    "'; DROP TABLE picture;--",
    "%' OR '1'='1",
    "../..",
    "../../../../etc/passwd",
    "a\x00b",
    "x" * 100_000,
    "smb://user:pw@nas/share",
]
HOSTILE_IDS = ["sql", "sql-like", "dotdot", "traversal", "nul", "over-long", "credentials"]
# The plug-in root, as Pictures > Add-ons > PictureLib and the add-on's run button open it.
PLUGIN_ROOTS = [f"{BASE}/", BASE, f"{BASE}/?x=1", f"{BASE}?x=1"]
PLUGIN_ROOT_IDS = ["slash", "no-slash", "slash-query", "no-slash-query"]

Call = Tuple[str, Tuple[object, ...]]


class Listing(NamedTuple):
    """What one invocation sent to Kodi.

    Attributes:
        succeeded: The ``succeeded`` of the one ``endOfDirectory``.
        urls: The item URLs, in order.
    """

    succeeded: bool
    urls: list[str]


def _run(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, url: str) -> Listing:
    """Route one plug-in URL as Kodi would invoke it, and read the directory sent.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        url: The full plug-in URL with its query.

    Returns:
        The listing.
    """
    path, _, query = url.partition("?")
    monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
    router.route(url)
    ends = [call.args for call in kodi.plugin_calls if call.function == "endOfDirectory"]
    assert len(ends) == 1, f"endOfDirectory called {len(ends)} times"
    assert ends[0]["handle"] == HANDLE
    urls: list[str] = []
    for call in kodi.plugin_calls:
        if call.function == "addDirectoryItems":
            entries = cast("list[tuple[str, object, bool]]", call.args["items"])
            urls += [item_url for item_url, _, _ in entries]
        elif call.function == "addDirectoryItem":
            urls.append(str(call.args["url"]))
    return Listing(bool(ends[0]["succeeded"]), urls)


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning-level log lines.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> list[Call]:
    """Replace the repository and service functions the lookup reads through with recorders.

    Each stand-in has the real signature, records the arguments after the connection and the
    current Source roots, and answers like the real function does for a library with the one
    Source root :data:`ROOT`, in which every folder exists but holds nothing.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        ``(function name, arguments)`` per call, in call order.
    """
    calls: list[Call] = []

    def find_album(conn: sqlite3.Connection, public_id: str) -> AlbumRow | None:
        """Record an album look-up; no album exists.

        Args:
            conn: The connection.
            public_id: The public ID.

        Returns:
            ``None``: no such album.
        """
        calls.append(("find_album", (public_id,)))
        return None

    def source_root_folders(conn: sqlite3.Connection, roots: Collection[str]) -> list[FolderView]:
        """Record a Source root listing.

        Args:
            conn: The connection.
            roots: The current Source roots.

        Returns:
            The root :data:`ROOT`.
        """
        calls.append(("source_root_folders", ()))
        return [FolderView(ROOT, "P", None, 1, None, 1)]

    def folder_view(
        conn: sqlite3.Connection, roots: Collection[str], folder_key: str
    ) -> FolderView | None:
        """Record a folder look-up; every folder exists.

        Args:
            conn: The connection.
            roots: The current Source roots.
            folder_key: The folder's identity key.

        Returns:
            A folder with one picture.
        """
        calls.append(("folder_view", (folder_key,)))
        return FolderView(folder_key, "f", None, 1, None, 1)

    def child_folders(
        conn: sqlite3.Connection, roots: Collection[str], folder_key: str
    ) -> list[FolderView]:
        """Record a subfolder listing.

        Args:
            conn: The connection.
            roots: The current Source roots.
            folder_key: The folder's identity key.

        Returns:
            No subfolders.
        """
        calls.append(("child_folders", (folder_key,)))
        return []

    def pictures_in(
        conn: sqlite3.Connection,
        roots: Collection[str],
        folder_key: str,
        direct_only: bool = True,
    ) -> list[int]:
        """Record a folder's picture listing.

        Args:
            conn: The connection.
            roots: The current Source roots.
            folder_key: The folder's identity key.
            direct_only: Only the pictures directly in it.

        Returns:
            No pictures.
        """
        calls.append(("pictures_in", (folder_key, direct_only)))
        return []

    def pictures_in_last_folder(
        conn: sqlite3.Connection, roots: Collection[str], name: str
    ) -> list[int]:
        """Record a last-folder picture listing.

        Args:
            conn: The connection.
            roots: The current Source roots.
            name: The last folder name.

        Returns:
            No pictures.
        """
        calls.append(("pictures_in_last_folder", (name,)))
        return []

    def pictures_in_year(conn: sqlite3.Connection, roots: Collection[str], year: int) -> list[int]:
        """Record a year's picture listing.

        Args:
            conn: The connection.
            roots: The current Source roots.
            year: The year.

        Returns:
            No pictures.
        """
        calls.append(("pictures_in_year", (year,)))
        return []

    def cities(conn: sqlite3.Connection, roots: Collection[str]) -> list[City]:
        """Record a city listing.

        Args:
            conn: The connection.
            roots: The current Source roots.

        Returns:
            No cities.
        """
        calls.append(("cities", ()))
        return []

    def pictures_in_city(
        conn: sqlite3.Connection, roots: Collection[str], country: str, city: str
    ) -> list[int]:
        """Record a city's picture listing.

        Args:
            conn: The connection.
            roots: The current Source roots.
            country: The country.
            city: The city.

        Returns:
            No pictures.
        """
        calls.append(("pictures_in_city", (country, city)))
        return []

    monkeypatch.setattr(albums, "find_album", find_album)
    monkeypatch.setattr(readmodels, "folder_view", folder_view)
    monkeypatch.setattr(browse, "source_root_folders", source_root_folders)
    monkeypatch.setattr(browse, "child_folders", child_folders)
    monkeypatch.setattr(browse, "pictures_in", pictures_in)
    monkeypatch.setattr(browse, "pictures_in_last_folder", pictures_in_last_folder)
    monkeypatch.setattr(browse, "pictures_in_year", pictures_in_year)
    monkeypatch.setattr(browse, "cities", cities)
    monkeypatch.setattr(browse, "pictures_in_city", pictures_in_city)
    return calls


# --- parsing ---------------------------------------------------------------------------------


def test_query_values_are_utf8_percent_decoded(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call]
) -> None:
    """``%EC%84%9C%EC%9A%B8`` reaches the repository as "서울" ("Seoul"), ``%2B`` as ``+``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
    """
    url = f"{BASE}/v1/folders?path=%2Fm%2FP%2F%EC%84%9C%EC%9A%B8%20a%2Bb"

    assert _run(monkeypatch, kodi, url).succeeded

    assert ("folder_view", ("/m/P/서울 a+b",)) in repo


def test_plus_in_a_query_value_is_a_space(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call]
) -> None:
    """Form encoding: a literal ``+`` in the query is a space, as Kodi addons usually build it.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
    """
    _run(monkeypatch, kodi, f"{BASE}/v1/lastfolders?name=Family+trip")

    assert repo == [("pictures_in_last_folder", ("Family trip",))]


def test_invalid_utf8_is_decoded_to_replacement_characters(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call]
) -> None:
    """A byte sequence that is not UTF-8 does not crash the router; it becomes U+FFFD data.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
    """
    listing = _run(monkeypatch, kodi, f"{BASE}/v1/lastfolders?name=%FF%FEx")

    assert listing.succeeded
    assert repo == [("pictures_in_last_folder", ("\ufffd\ufffdx",))]


def test_repeated_parameter_keeps_its_first_value(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call]
) -> None:
    """``id=first&id=second`` looks up ``first`` only.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
    """
    _run(monkeypatch, kodi, f"{BASE}/v1/albums?id=first&id=second")

    assert repo == [("find_album", ("first",))]


def test_blank_city_is_a_blank_value_not_a_missing_parameter(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call]
) -> None:
    """A present but blank ``city`` reaches the repository as ``""`` (no "No city" bucket now).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
    """
    _run(monkeypatch, kodi, f"{BASE}/v1/places?country=Korea&city=")

    assert repo == [("pictures_in_city", ("Korea", ""))]


# --- version and route dispatch ----------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        f"{BASE}/v3/albums?id=system.random",
        f"{BASE}/v3/",
        f"{BASE}/V1/albums",
        f"{BASE}/v1/nothing",
        f"{BASE}/v1/albums/extra",
        f"{BASE}/v1//albums",
    ],
    ids=["v3", "v3-root", "upper-case", "unknown", "too-deep", "empty-seg"],
)
def test_unsupported_version_or_unknown_route_fails_without_reading_the_library(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], url: str
) -> None:
    """Paths outside the contract end the listing with ``succeeded=False`` (external-lookup §3).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        url: The plug-in URL.
    """
    assert _run(monkeypatch, kodi, url) == Listing(False, [])
    assert repo == []


def test_v1_root_is_routed_without_a_trailing_slash_too(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """``/v1`` and ``/v1/`` both list the entry points.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    listing = _run(monkeypatch, kodi, f"{BASE}/v1")

    assert listing.succeeded
    assert listing.urls[0] == f"{BASE}/v1/albums"


@pytest.mark.parametrize(
    "path",
    ["slideshow?token=abc", "albums?id=system.all-pictures", "dates?year=2024", ""],
    ids=["slideshow", "v1-albums", "v1-dates", "root"],
)
def test_internal_paths_serve_no_v1_route_and_no_malformed_token(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], path: str
) -> None:
    """``/internal/`` is not contract v1: v1 route names there are not served, nor a bad token.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        path: The path below ``/internal/``.
    """
    listing = _run(monkeypatch, kodi, f"{BASE}/internal/{path}")

    assert listing == Listing(False, [])
    assert repo == []


def test_internal_paths_go_to_their_own_handler_seam(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """The ``internal`` handler gets the route below ``/internal/`` and the decoded query.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    seen: list[tuple[Sequence[str], dict[str, str]]] = []

    def internal(
        conn: sqlite3.Connection, route: Sequence[str], params: Mapping[str, str]
    ) -> plugin.Listing | None:
        """Record the request and list one item.

        Args:
            conn: The library connection.
            route: The path segments below ``/internal/``.
            params: The query parameters.

        Returns:
            One item, which Kodi may save.
        """
        seen.append((list(route), dict(params)))
        return plugin.Listing([Item("0001 a.jpg", "smb://user:pw@nas/a.jpg")], True)

    monkeypatch.setitem(router.HANDLERS, "internal", internal)

    listing = _run(monkeypatch, kodi, f"{BASE}/internal/slideshow?token=%EA%B0%80")

    assert seen == [(["slideshow"], {"token": "가"})]
    assert listing == Listing(True, ["smb://user:pw@nas/a.jpg"])


# --- the plug-in root: not a lookup, it opens the settings --------------------------------------


def _ends_seen_by_open_settings(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> list[list[bool]]:
    """Note, each time the settings dialog opens, how the directory had been ended so far.

    The fake ``openSettings`` still runs (and counts) after the note.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        Per ``openSettings`` call, the ``succeeded`` of every ``endOfDirectory`` sent before it.
    """
    seen: list[list[bool]] = []
    open_settings = xbmcaddon.Addon.openSettings

    def opening(addon: xbmcaddon.Addon) -> None:
        """Note the directory ends sent so far, then open the dialog.

        Args:
            addon: The addon.
        """
        ends = [call.args for call in kodi.plugin_calls if call.function == "endOfDirectory"]
        seen.append([bool(args["succeeded"]) for args in ends])
        open_settings(addon)

    monkeypatch.setattr(xbmcaddon.Addon, "openSettings", opening)
    return seen


@pytest.mark.parametrize("url", PLUGIN_ROOTS, ids=PLUGIN_ROOT_IDS)
def test_plugin_root_ends_the_listing_failed_and_opens_the_settings_once(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, url: str
) -> None:
    """The root lists nothing: one ``succeeded=False`` end, then the settings dialog, once.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        url: The plug-in root URL.
    """
    assert _run(monkeypatch, kodi, url) == Listing(False, [])
    assert kodi.settings_opened == 1


def test_plugin_root_is_ended_before_the_settings_dialog_opens(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """The modal dialog blocks; Kodi's Pictures window must not still wait on the plug-in then.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    seen = _ends_seen_by_open_settings(monkeypatch, kodi)

    _run(monkeypatch, kodi, f"{BASE}/")

    assert seen == [[False]]


@pytest.mark.parametrize("url", PLUGIN_ROOTS, ids=PLUGIN_ROOT_IDS)
def test_plugin_root_does_not_open_the_library(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], url: str
) -> None:
    """Opening the settings is not a lookup: the library is neither opened nor read.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        url: The plug-in root URL.
    """
    opened: list[int] = []
    real_open = db.open_library

    def open_library() -> sqlite3.Connection:
        """Note the open, then open the real library.

        Returns:
            The connection.
        """
        opened.append(1)
        return real_open()

    monkeypatch.setattr(db, "open_library", open_library)

    _run(monkeypatch, kodi, url)

    assert (opened, repo) == ([], [])


@pytest.mark.parametrize("url", PLUGIN_ROOTS, ids=PLUGIN_ROOT_IDS)
def test_plugin_root_logs_no_warning(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, url: str
) -> None:
    """The root is a valid path, not a missing one.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        url: The plug-in root URL.
    """
    _run(monkeypatch, kodi, url)

    assert _warnings(kodi) == []


@pytest.mark.parametrize("url", PLUGIN_ROOTS, ids=PLUGIN_ROOT_IDS)
def test_plugin_root_logs_no_lookup_request_measurement(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, url: str
) -> None:
    """``tools/perf/measure.py`` counts ``lookup.request`` lines; opening the settings is none.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        url: The plug-in root URL.
    """
    _run(monkeypatch, kodi, url)

    assert [message for message, _ in kodi.log if "lookup.request" in message] == []


@pytest.mark.parametrize(
    "url",
    [
        f"{BASE}/v3/albums",
        f"{BASE}/foo",
        f"{BASE}/v1/nothing",
        f"{BASE}/internal/",
        f"{BASE}/v1/",
        f"{BASE}/v1/albums?id=system.random",
    ],
    ids=["v3", "unknown-first", "unknown-v1", "internal", "v1-root", "v1-albums"],
)
def test_paths_below_the_root_do_not_open_the_settings(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], url: str
) -> None:
    """Only the bare root opens the dialog; a failed or served lookup never does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        url: The plug-in URL.
    """
    _run(monkeypatch, kodi, url)

    assert kodi.settings_opened == 0


# --- FR-035: values reach the repository only as arguments ---------------------------------------


@pytest.mark.parametrize("value", HOSTILE, ids=HOSTILE_IDS)
@pytest.mark.parametrize(
    ("route", "param", "function"),
    [
        ("albums", "id", "find_album"),
        ("lastfolders", "name", "pictures_in_last_folder"),
    ],
    ids=["album-id", "last-folder"],
)
def test_text_values_reach_the_repository_as_plain_arguments(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    repo: list[Call],
    value: str,
    route: str,
    param: str,
    function: str,
) -> None:
    """A hostile text value is passed through unchanged as the argument, and nothing else runs.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        value: The hostile value.
        route: The v1 route.
        param: The query parameter that carries the value.
        function: The one function that receives it.
    """
    url = f"{BASE}/v1/{route}?{param}={quote(value, safe='')}"

    listing = _run(monkeypatch, kodi, url)

    assert listing == Listing(True, [])
    assert repo == [(function, (value,))]


@pytest.mark.parametrize("value", HOSTILE, ids=HOSTILE_IDS)
def test_folder_path_below_a_root_reaches_the_repository_as_a_plain_argument(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], value: str
) -> None:
    """A hostile path below a Source root is looked up, listed and read as given.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        value: The hostile value.
    """
    path = f"{ROOT}/{value}"

    listing = _run(monkeypatch, kodi, f"{BASE}/v1/folders?path={quote(path, safe='')}")

    assert listing == Listing(True, [])
    assert repo == [
        ("source_root_folders", ()),
        ("folder_view", (path,)),
        ("child_folders", (path,)),
        ("pictures_in", (path, True)),
    ]


@pytest.mark.parametrize(
    "path",
    HOSTILE + ["", "/", "/m", "/m/P2", "smb:"],
    ids=HOSTILE_IDS + ["blank", "slash", "above", "neighbour", "scheme"],
)
def test_folder_path_outside_every_root_is_an_unknown_folder(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], path: str
) -> None:
    """A path that is not a Source root or below one is never queried: empty, with a warning.

    ``/m`` would contain the root's pictures and ``/m/P2`` shares its prefix, yet neither is a
    folder of the hierarchy.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        path: The ``path`` value.
    """
    listing = _run(monkeypatch, kodi, f"{BASE}/v1/folders?path={quote(path, safe='')}")

    assert listing == Listing(True, [])
    assert repo == [("source_root_folders", ())]
    assert len(_warnings(kodi)) == 1


def test_folder_pictures_are_read_directly_in_the_folder(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call]
) -> None:
    """``/v1/folders?path=`` lists the folder's own pictures, not those of its subfolders.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
    """
    _run(monkeypatch, kodi, f"{BASE}/v1/folders?path=%2Fm%2FP")

    assert ("pictures_in", ("/m/P", True)) in repo


@pytest.mark.parametrize("value", HOSTILE, ids=HOSTILE_IDS)
def test_country_and_city_reach_the_repository_as_plain_arguments(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], value: str
) -> None:
    """A hostile country and city reach ``pictures_in_city`` unchanged.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        value: The hostile value.
    """
    encoded = quote(value, safe="")

    listing = _run(monkeypatch, kodi, f"{BASE}/v1/places?country={encoded}&city={encoded}")

    assert listing == Listing(True, [])
    assert repo == [("pictures_in_city", (value, value))]


@pytest.mark.parametrize("value", HOSTILE, ids=HOSTILE_IDS)
@pytest.mark.parametrize("param", ["country", "city"])
def test_country_or_city_alone_is_rejected_before_the_repository(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], param: str, value: str
) -> None:
    """There is no country level any more: one of the two alone is empty, with a warning.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        param: ``country`` or ``city``.
        value: The hostile value.
    """
    listing = _run(monkeypatch, kodi, f"{BASE}/v1/places?{param}={quote(value, safe='')}")

    assert listing == Listing(True, [])
    assert repo == []
    assert len(_warnings(kodi)) == 1


@pytest.mark.parametrize(
    "value",
    HOSTILE + ["all", "", "ALL", "year"],
    ids=HOSTILE_IDS + ["all", "blank", "case", "other"],
)
def test_album_list_parameter_is_ignored_and_lists_the_node_root(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], value: str
) -> None:
    """``list`` is no parameter any more: any value gives the node root, without a warning.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        value: The ``list`` value.
    """
    listing = _run(monkeypatch, kodi, f"{BASE}/v1/albums?list={quote(value, safe='')}")

    assert listing == Listing(
        True,
        [
            f"{BASE}/v1/albums?id=system.all-albums",
            f"{BASE}/v1/albums?id=system.system-albums",
            f"{BASE}/v1/albums?id=system.user-albums",
            f"{BASE}/v1/albums?id=system.recently-added-albums",
            f"{BASE}/v1/albums?id=system.random-albums",
            f"{BASE}/v1/albums?id=system.albums-by-years",
            f"{BASE}/v1/albums?id=system.albums-by-places",
        ],
    )
    assert _warnings(kodi) == []


@pytest.mark.parametrize(("year", "expected"), [("2024", 2024), ("0999", 999)], ids=str)
def test_year_reaches_the_repository_as_a_number(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    repo: list[Call],
    year: str,
    expected: int,
) -> None:
    """A four-digit year is passed as an ``int``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        year: The ``year`` value.
        expected: The argument the repository gets.
    """
    _run(monkeypatch, kodi, f"{BASE}/v1/dates?year={year}")

    assert repo == [("pictures_in_year", (expected,))]


@pytest.mark.parametrize(
    "year",
    HOSTILE
    + ["24", "20245", "-2024", "+2024", " 2024", "2024\n", "２０２４", "", "Unknown", "unknown"],
    ids=HOSTILE_IDS
    + [
        "short",
        "long",
        "minus",
        "plus",
        "space",
        "newline",
        "fullwidth",
        "blank",
        "case",
        "no-date",
    ],
)
def test_malformed_year_is_rejected_before_the_repository(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], year: str
) -> None:
    """Anything but four ASCII digits is a successful empty list with a warning (no "No date").

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        year: The ``year`` value.
    """
    listing = _run(monkeypatch, kodi, f"{BASE}/v1/dates?year={quote(year, safe='')}")

    assert listing == Listing(True, [])
    assert repo == []
    assert len(_warnings(kodi)) == 1


@pytest.mark.parametrize("param", ["limit", "offset"])
@pytest.mark.parametrize(
    "value",
    HOSTILE + ["-1", "1.5", "1e3", " 5", "５", "", "9" * 5000],
    ids=HOSTILE_IDS + ["negative", "fraction", "exponent", "space", "fullwidth", "blank", "huge"],
)
def test_malformed_paging_is_rejected_before_the_repository(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, repo: list[Call], param: str, value: str
) -> None:
    """A ``limit`` or ``offset`` that is not a plain number is rejected before any query.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        repo: The recorded repository calls.
        param: ``limit`` or ``offset``.
        value: The malformed value.
    """
    url = f"{BASE}/v1/albums?id=system.all-pictures&{param}={quote(value, safe='')}"

    listing = _run(monkeypatch, kodi, url)

    assert listing == Listing(True, [])
    assert repo == []
    assert len(_warnings(kodi)) == 1


# --- unexpected errors -------------------------------------------------------------------------


def test_unexpected_error_fails_the_listing_once_and_logs_a_redacted_traceback(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """A handler that raises ends the listing once, unsuccessful, and logs where it failed.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """

    def years(conn: sqlite3.Connection, roots: Collection[str]) -> list[object]:
        """Fail like a broken share would.

        Args:
            conn: The connection.
            roots: The current Source roots.

        Raises:
            RuntimeError: Always, with credentials in its message.
        """
        raise RuntimeError("cannot read smb://user:pw@nas/사진")

    monkeypatch.setattr(browse, "years", years)

    listing = _run(monkeypatch, kodi, f"{BASE}/v1/dates?reload=smb://user:pw@nas/x")

    assert listing == Listing(False, [])
    errors = [message for message, level in kodi.log if level == xbmc.LOGERROR]
    assert len(errors) == 1
    assert "Traceback" in errors[0]
    assert "RuntimeError: cannot read smb://<CRED>@nas/사진" in errors[0]
    assert "user:pw" not in "\n".join(message for message, _ in kodi.log)
    assert [call.function for call in kodi.plugin_calls] == ["endOfDirectory"]
