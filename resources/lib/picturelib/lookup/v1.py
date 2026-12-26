"""The routes of the external lookup contract (tasks T077, T276, contracts/external-lookup.md).

:func:`handle` answers one ``/v1/`` request with its items, or ``None`` for a route the contract
does not have (the router then fails the listing, §3). :func:`handle_v2` answers ``/v2/``, which has
the same routes, parameters, errors and notices: what is said of ``/v1/`` below holds for both.

- The versions differ in three things (§8): the URLs of the items stay in the version asked for,
  the pictures of ``/v2/`` have no ``picturelib.added_at``, and its ``folder`` items get the art
  :mod:`.folder_art` picks instead of the representative picture.
- Values that select data (public ID, folder path, name, country, city) reach the ``storage`` and
  ``library`` functions only as arguments (spec FR-035). ``year`` must be four ASCII digits and
  ``limit`` and ``offset`` plain ASCII numbers; anything else is a successful empty list with a
  warning, checked before any query (§3).
- ``/v1/albums`` (PRD §7.6.1): without ``id`` and ``name``, the album nodes
  (``picturelib.kind=node``) in their fixed order, then every user album as the User albums node
  lists them; no system album. ``id`` is a node's public ID (``library.album_nodes``) or an
  album's: a node lists its folders and ignores every other parameter (folder lists have no
  pages); an album lists its pictures. Without ``id``, ``name`` opens the user album of that name
  as its ``id`` would (compared as album names are; never a system album or node; T265). The All
  and System albums nodes list the system items (the five system
  albums, then the Recently added, Random, Years and Places nodes) before the user albums where
  the list has both; Albums by years lists the years as ``/v1/dates`` does, Albums by places the
  cities as ``/v1/places`` does (nothing while places are hidden). A node's ``picturelib.count``
  is the number of entries its list shows (three queries per listing). Only the albums a list
  shows are counted and expanded.
- ``/v1/dates`` lists the years of the representative dates, newest first, and a year's pictures
  newest first; ``/v1/places`` lists the cities (one per country and city, named "city, country"
  where the same name is in another country) by name, and a city's pictures newest first. A
  country without a city, or a city without a country, is a successful empty list with a warning.
- ``limit`` and ``offset`` apply to accessible pictures (PRD §7.9); folder items are never checked
  (§1). A smart album's own ``limit`` caps its accessible pictures: its pages end there
  (smart-album-query §5). In ``/v1/folders?path=`` the subfolders come only on the page with
  ``offset=0``. On routes that list folders only, ``limit`` and ``offset`` mean nothing and are
  ignored like any unknown parameter.
- A folder path must be a Source root of the library (a current Source that owns records) or
  below one; any other value (blank, a prefix above the roots, a Source gone from
  ``sources.xml``) is an unknown folder.
- Every list and count reads the library with the current Source roots: a file below nested
  Sources is listed and counted once, by its representative record (PRD §7.2), and records of
  Sources gone from ``sources.xml`` are not shown (external-lookup §2).
- Restricted Sources (``library.sources.restrictions``: not shared, or locked now; T246) are
  treated as not there. The deepest current Source roots containing a file or folder decide, as
  in Kodi: an open Source nested in a restricted one is shown (decision 2026-12-05). Roots contain
  it with ASCII case ignored, and of equally deep ones any restricted one hides it
  (``paths.kodi_refuses``, T251). Every query
  leaves out the files a restricted root decides, whichever Source owns the record, so no
  picture, count, ``thumb``, folder, year, city or poster comes from them and no file of theirs
  is checked; a shown file is listed through a record of an open owner only, whose access root is
  the only one used. Restricted roots, and every folder one decides, are neither root folders nor
  subfolders, and ``path=`` into one is an unknown folder. A designated poster, read by ID, is
  replaced by its file's shown record. While any picture Source has a ``<lockmode>`` or does not
  allow sharing, Kodi is told not to save the list (``cacheToDisc``): a saved list is shown
  without asking the add-on, so one made while the Source was open would outlive the lock.
- Places are shown only while both location settings are on (PRD §7.14): with locations off, or
  without the country/city conversion, ``/v1/places`` is empty and not an entry point.
- Picture rows are read in chunks, so a short page of a long list reads few rows. Folder
  representatives are read in one query per listing.
- An album's poster (PRD §7.5) is its designated image if accessible, else the first accessible
  image of its final list; video clips are skipped, since they have no ``thumb`` (§4).
- While a current network Source (a URL-shaped root such as ``smb://``) has records, the first
  list of a known route opened in a media window (``Window.IsMedia``, such as Pictures) shows a
  notice that such lists can take long to open, once per Kodi session (spec FR-057). A list a
  skin widget loads on Home neither shows nor uses up the notice. Once shown, the check costs one
  home-property read; the window is queried last (it takes Kodi's GUI lock), only while a network
  Source has records.
- A list with at least one picture or video clip offers Kodi's sort methods
  (``plugin.add_sort_methods``), the list's own order first. Lists of folders alone offer none:
  folders have no size or date to sort by.
- An album (``/v1/albums?id=``) whose first page is empty although its database result is not
  (the validity check left out every picture) shows a notice that a Source may be unreachable,
  on every such opening in a media window (PRD §7.11.1). Lists with pictures, albums empty in the
  database and later pages never query the window.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from typing import Callable, Iterable, Iterator, List, Mapping, NamedTuple, Sequence

from ..domain import paths
from ..kodi import log, plugin, session, settings, ui
from ..kodi.plugin import Item
from ..library import album_nodes, albums, sources, validity
from ..storage import browse, db, pictures, readmodels, representative, smart
from ..storage.readmodels import AlbumRow, AlbumView, FolderView, LocationMode, PictureRow
from . import folder_art, items

LIMIT_MAX = 10000
_CHUNK = 500
_NUMBER = re.compile(r"[0-9]{1,12}")
_YEAR = re.compile(r"[0-9]{4}")

_ALBUMS = 30205
_FOLDERS = 30128
_LAST_FOLDERS = 30129
_DATES = 30130
_PLACES = 30131
_CITY_OF_COUNTRY = 30257
_NETWORK_LISTS = 30135
_NETWORK_NOTICE = "browse"
_UNREACHABLE = 30238
_MEDIA_TYPES = frozenset(("image", "video"))


class _Request(NamedTuple):
    """One request with what every route reads.

    Attributes:
        conn: A library connection.
        params: The query parameters.
        mode: The location mode of the current settings.
        roots: The access roots of the current Sources by identity key; its keys are the current
            Source roots every query is given.
        hidden: The identity keys of the restricted Source roots (T246): every query leaves out
            what they decide (``storage.representative.hide_below``); a poster read by ID is
            replaced by its file's shown record.
        version: The version asked for: ``items.V1`` or ``items.V2``.
    """

    conn: db.Connection
    params: Mapping[str, str]
    mode: LocationMode
    roots: dict[str, str]
    hidden: frozenset[str]
    version: str


class _Page(NamedTuple):
    """The page of a picture list.

    Attributes:
        limit: How many accessible pictures at most, 1-10000.
        offset: How many accessible pictures to skip.
    """

    limit: int
    offset: int


class _Group(NamedTuple):
    """A folder item to build.

    Attributes:
        label: The shown name.
        url: The URL it opens.
        picture_count: The registered picture count.
        thumb_id: The representative picture, or ``None``.
        properties: More ``picturelib.*`` properties, by name without the prefix.
    """

    label: str
    url: str
    picture_count: int
    thumb_id: int | None
    properties: Mapping[str, str] | None = None


Route = Callable[[_Request], List[Item]]


def _number(params: Mapping[str, str], name: str, default: int) -> int | None:
    """Read a whole-number parameter.

    Args:
        params: The query parameters.
        name: The parameter.
        default: The value when it is absent.

    Returns:
        The number, or ``None`` unless it is 1-12 ASCII digits.
    """
    text = params.get(name)
    if text is None:
        return default
    return int(text) if _NUMBER.fullmatch(text) else None


def _page(params: Mapping[str, str]) -> _Page | None:
    """Read ``limit`` and ``offset``.

    Args:
        params: The query parameters.

    Returns:
        The page, or ``None`` (with a warning) if either is invalid.
    """
    limit = _number(params, "limit", LIMIT_MAX)
    offset = _number(params, "offset", 0)
    if limit is None or offset is None or not 1 <= limit <= LIMIT_MAX:
        log.warning(f"invalid limit {params.get('limit')!r} or offset {params.get('offset')!r}")
        return None
    return _Page(limit, offset)


def _rows(request: _Request, ids: Sequence[int]) -> Iterator[PictureRow]:
    """Read the rows of pictures lazily, in order.

    Args:
        request: The request.
        ids: The picture IDs.

    Yields:
        The rows, one chunk read at a time.
    """
    for start in range(0, len(ids), _CHUNK):
        yield from readmodels.picture_rows(request.conn, ids[start : start + _CHUNK], request.mode)


def _picture_page(request: _Request, ids: Sequence[int], page: _Page) -> list[Item]:
    """Build one page of the accessible pictures of a list.

    Args:
        request: The request.
        ids: The list, in display order.
        page: The page.

    Returns:
        The picture items.
    """
    rows = validity.filter_accessible(_rows(request, ids), limit=page.limit, offset=page.offset)
    return [items.picture_item(row, request.roots, request.version) for row in rows]


def _pictures(request: _Request, find: Callable[[], Sequence[int]]) -> list[Item]:
    """Build the requested page of a picture list.

    Args:
        request: The request.
        find: Gives the list; called only if the page is valid.

    Returns:
        The picture items; none if ``limit`` or ``offset`` is invalid.
    """
    page = _page(request.params)
    return [] if page is None else _picture_page(request, find(), page)


def _first_image(request: _Request, ids: Sequence[int]) -> PictureRow | None:
    """Find the first accessible image of a list.

    Args:
        request: The request.
        ids: The list, in display order: records the connection shows.

    Returns:
        The image, or ``None``.
    """
    images = (row for row in _rows(request, ids) if row.media_type == "image")
    found = validity.filter_accessible(images, limit=1, offset=0)
    return found[0] if found else None


def _designated(request: _Request, poster_id: int | None) -> list[int]:
    """Give an album's designated poster as a record the connection shows.

    With a restricted Source the poster, a record read by ID, may be owned by a restricted root
    or be of a file that is not there: it is replaced by its file's shown record, if any (T246).

    Args:
        request: The request.
        poster_id: The designated poster, or ``None``.

    Returns:
        The poster's record, or none.
    """
    if poster_id is None:
        return []
    if not request.hidden:
        return [poster_id]
    rows = readmodels.picture_rows(request.conn, [poster_id], LocationMode.OFF)
    shown = [
        representative.record_of(request.conn, request.roots, row.identity_key) for row in rows
    ]
    return [record for record in shown if record is not None]


def _thumbs(request: _Request, groups: Iterable[_Group]) -> dict[int | None, str]:
    """Give the paths of representative pictures, without checking access (§1).

    Args:
        request: The request.
        groups: The folder items to be.

    Returns:
        The path by picture ID.
    """
    wanted = [group.thumb_id for group in groups if group.thumb_id is not None]
    rows = readmodels.picture_rows(request.conn, wanted, request.mode)
    return {row.id: items.picture_path(row, request.roots) for row in rows}


def _group_items(
    request: _Request,
    groups: Sequence[_Group],
    kind: str,
    arts: Sequence[dict[str, str] | None] | None = None,
) -> list[Item]:
    """Build folder items with their art.

    Args:
        request: The request.
        groups: The folder items to be.
        kind: Their ``picturelib.kind``.
        arts: The art of each item; ``None`` shows their representatives.

    Returns:
        The items, in order.
    """
    if arts is None:
        thumbs = _thumbs(request, groups)
        arts = [items.same_art(thumbs.get(group.thumb_id)) for group in groups]
    return [
        items.folder_item(
            group.label,
            group.url,
            kind,
            group.picture_count,
            art,
            **(group.properties or {}),
        )
        for group, art in zip(groups, arts)
    ]


# --- /v1/ ------------------------------------------------------------------------------------


def _entry_points(request: _Request) -> list[Item]:
    """List the entry points of ``/v1/``.

    Args:
        request: The request.

    Returns:
        Albums, Folders, Last folders, Dates and, while places are shown, Places.
    """
    points = [(_ALBUMS, "albums"), (_FOLDERS, "folders"), (_LAST_FOLDERS, "lastfolders")]
    points.append((_DATES, "dates"))
    if request.mode == LocationMode.PLACES:
        points.append((_PLACES, "places"))
    return [items.entry_point(ui.tr(label), route, request.version) for label, route in points]


# --- /v1/albums ------------------------------------------------------------------------------


def _poster(request: _Request, album: AlbumView, ids: Sequence[int] | None) -> int | None:
    """Pick an album's poster (PRD §7.5).

    Args:
        request: The request.
        album: The album.
        ids: The album's final list if already resolved; ``None`` resolves it if needed.

    Returns:
        The designated poster if it is an accessible image, else the first accessible image of
        the album's final list; ``None`` if there is none.
    """
    row = _first_image(request, _designated(request, album.poster_id))
    if row is None:
        if ids is None:
            ids = albums.resolve_album(request.conn, request.roots, album.public_id)
        row = _first_image(request, ids)
    return None if row is None else row.id


def _album_items(request: _Request, rows: Sequence[AlbumRow]) -> list[Item]:
    """Build album folders; a standard album's poster comes from the list that gave its count.

    Args:
        request: The request.
        rows: The albums, in list order.

    Returns:
        The album items.
    """
    groups = [
        _Group(
            albums.display_name(album),
            items.lookup_url("albums", request.version, id=album.public_id),
            album.picture_count,
            _poster(request, album, ids),
            {"public_id": album.public_id, "album_type": album.type},
        )
        for album, ids in albums.album_entries(request.conn, request.roots, rows)
    ]
    return _group_items(request, groups, "album")


def _node_items(request: _Request, nodes: Sequence[str]) -> list[Item]:
    """Build album node folders, each counting the entries its list shows.

    Args:
        request: The request.
        nodes: The nodes, in order.

    Returns:
        The node items, without art.
    """
    counts = album_nodes.counts(request.conn, request.roots, request.mode)
    groups = [
        _Group(
            album_nodes.name(node),
            items.node_url(node, request.version),
            counts[node],
            None,
            {"public_id": album_nodes.public_id(node)},
        )
        for node in nodes
    ]
    return _group_items(request, groups, "node")


def _system_items(request: _Request) -> list[Item]:
    """List the system items: the system albums, then the nodes among them.

    Args:
        request: The request.

    Returns:
        The items of the System albums node.
    """
    rows = [row for row in albums.listed_rows(request.conn) if row.type == "system"]
    nodes = album_nodes.system_nodes(request.mode)
    return _album_items(request, rows) + _node_items(request, nodes)


def _user_list(node: str, request: _Request) -> list[Item]:
    """List the user albums of the ``user``, ``recent`` or ``random`` node.

    Args:
        node: The node.
        request: The request.

    Returns:
        The album items.
    """
    return _album_items(request, album_nodes.user_albums(request.conn, node))


def _all_list(request: _Request) -> list[Item]:
    """List the system items, then the user albums by name.

    Args:
        request: The request.

    Returns:
        The items of the All albums node.
    """
    return _system_items(request) + _user_list(album_nodes.USER, request)


def _albums(request: _Request) -> list[Item]:
    """Answer ``/v1/albums``: its root, or by ``id`` a node's folders or an album's pictures.

    The root, without ``id`` and ``name``, lists the shown nodes, then every user album (standard
    and smart) by name, as the User albums node does; ``limit`` and ``offset`` are ignored.
    Without ``id``, ``name`` opens a user album as its ``id`` would (T265); with ``id`` it is
    ignored.

    Args:
        request: The request.

    Returns:
        The items.
    """
    public_id = request.params.get("id")
    if public_id is None:
        name = request.params.get("name")
        if name is not None:
            return _album(request, functools.partial(albums.find_user_album, request.conn, name))
        # The user albums follow the nodes so that a skin gets them all from the root itself; the
        # User albums node's own list keeps the items and their order the same in both places.
        nodes = _node_items(request, album_nodes.shown(request.mode))
        return nodes + _user_list(album_nodes.USER, request)
    node = album_nodes.node_of(public_id)
    if node is None:
        return _album(request, functools.partial(albums.find_album, request.conn, public_id))
    return _NODE_LISTS[node](request)


def _capped(page: _Page, cap: int | None) -> _Page:
    """Keep a page within the first ``cap`` accessible pictures of a list.

    Args:
        page: The requested page.
        cap: The album's limit on its accessible pictures (a smart album's), or ``None``.

    Returns:
        The page, cut where it crosses the cap; one of no pictures if it starts at or beyond it.
    """
    if cap is None:
        return page
    return page._replace(limit=min(page.limit, cap - page.offset))


def _album(request: _Request, find: Callable[[], AlbumRow | None]) -> list[Item]:
    """List a page of an album's accessible pictures, saying so if it opens empty (PRD §7.11.1).

    The directory's category is the album's display name, as the album list shows it: Kodi names
    a plugin directory after the add-on, and skins such as Estuary show the category after that
    name (Tier 2, 2026-11-18). It is set on every valid page; an unknown album sets none.

    The notice is due when the first page is empty although the album's database result is not:
    the validity check left out every picture. A later page may be empty only for being past the
    end, so it never notifies. The window is queried last (it takes Kodi's GUI lock), only then.

    Args:
        request: The request.
        find: Reads the album the ``id`` or ``name`` value names (``None``, with a warning, if
            none); called only once the page is valid.

    Returns:
        The picture items; none if ``limit`` or ``offset`` is invalid or no album is found.
    """
    page = _page(request.params)
    if page is None:
        return []
    album = find()
    if album is None:
        return []
    plugin.set_category(albums.display_name(album))
    found = albums.resolve(request.conn, request.roots, album)
    path_definition = None
    if album.type == "smart":
        query = smart.load_smart(request.conn, album.id)
        path_definition = None if query is None else albums.path_in(query)
    if path_definition is None:
        answer = _picture_page(
            request, found, _capped(page, albums.result_limit(request.conn, album))
        )
    else:
        folder, media_type = path_definition
        folders = []
        if page.offset == 0:
            folders = _folder_items(
                request,
                browse.child_folders(request.conn, request.roots, folder, media_type),
                media_type,
            )
        answer = folders + _picture_page(request, found, page)
    if not answer and found and page.offset == 0 and plugin.opened_in_media_window():
        ui.notify(_UNREACHABLE)
    return answer


# --- /v1/folders -----------------------------------------------------------------------------


def _folder_items(
    request: _Request, views: Sequence[FolderView], media_type: str | None = None
) -> list[Item]:
    """Build folder items.

    Args:
        request: The request.
        views: The folders.
        media_type: Recognized media filter to propagate into each URL.

    Returns:
        The items, in order.
    """
    groups = [
        _Group(
            view.name,
            items.lookup_url(
                "folders",
                request.version,
                **({"path": view.key, "media": media_type} if media_type else {"path": view.key}),
            ),
            view.picture_count,
            view.thumb_id,
            {"folder_path": view.key},
        )
        for view in views
    ]
    # Every ``folder`` item of both versions is built here, and only their art differs (§8.2).
    arts = None
    if request.version == items.V2:
        arts = folder_art.arts(request.conn, request.roots, views)
    return _group_items(request, groups, "folder", arts)


def _known_folder(request: _Request, key: str) -> FolderView | None:
    """Find a folder of the hierarchy: a Source root of the library or a folder below one.

    Args:
        request: The request.
        key: The folder's identity key, NFC.

    Returns:
        The folder, or ``None``.
    """
    roots = [view.key for view in browse.source_root_folders(request.conn, request.roots)]
    if not paths.containing_roots(roots, key):
        return None
    return readmodels.folder_view(request.conn, request.roots, key)


def _folder(request: _Request, path: str) -> list[Item]:
    """List a folder: its subfolders (first page only), then a page of its own pictures.

    Args:
        request: The request.
        path: The ``path`` value.

    Returns:
        The items; none, with a warning, for an unknown folder.
    """
    page = _page(request.params)
    if page is None:
        return []
    key = unicodedata.normalize("NFC", path)
    if _known_folder(request, key) is None:
        log.warning(f"no folder {path!r}")
        return []
    requested_media = request.params.get("media")
    media_type = requested_media if requested_media in _MEDIA_TYPES else None
    folders = []
    if page.offset == 0:
        children = (
            browse.child_folders(request.conn, request.roots, key)
            if media_type is None
            else browse.child_folders(request.conn, request.roots, key, media_type)
        )
        folders = _folder_items(
            request,
            children,
            media_type,
        )
    found = (
        browse.pictures_in(request.conn, request.roots, key)
        if media_type is None
        else browse.pictures_in(request.conn, request.roots, key, media_type=media_type)
    )
    return folders + _picture_page(request, found, page)


def _folders(request: _Request) -> list[Item]:
    """Answer ``/v1/folders``: the Source roots, or a folder by ``path``.

    Args:
        request: The request.

    Returns:
        The items.
    """
    path = request.params.get("path")
    if path is None:
        return _folder_items(request, browse.source_root_folders(request.conn, request.roots))
    return _folder(request, path)


# --- /v1/lastfolders -------------------------------------------------------------------------


def _last_folders(request: _Request) -> list[Item]:
    """Answer ``/v1/lastfolders``: the last folder names, or the pictures of one by ``name``.

    Args:
        request: The request.

    Returns:
        The items.
    """
    name = request.params.get("name")
    if name is not None:
        return _pictures(
            request, lambda: browse.pictures_in_last_folder(request.conn, request.roots, name)
        )
    groups = [
        _Group(
            str(group.name),
            items.lookup_url("lastfolders", request.version, name=str(group.name)),
            group.picture_count,
            group.thumb_id,
        )
        for group in browse.last_folders(request.conn, request.roots)
    ]
    return _group_items(request, groups, "lastfolder")


# --- /v1/dates -------------------------------------------------------------------------------


def _year_group(request: _Request, year: browse.Year) -> _Group:
    """Build the folder item of a year.

    Args:
        request: The request.
        year: The year.

    Returns:
        The folder item to be.
    """
    label = f"{year.year:04d}"
    url = items.lookup_url("dates", request.version, year=label)
    return _Group(label, url, year.picture_count, year.thumb_id)


def _years(request: _Request) -> list[Item]:
    """List the years of the representative dates, newest first.

    Args:
        request: The request.

    Returns:
        The year items.
    """
    groups = [_year_group(request, year) for year in browse.years(request.conn, request.roots)]
    return _group_items(request, groups, "year")


def _dates(request: _Request) -> list[Item]:
    """Answer ``/v1/dates``: the years, or the pictures of one by ``year``.

    Args:
        request: The request.

    Returns:
        The items; none, with a warning, for a ``year`` that is not four digits.
    """
    text = request.params.get("year")
    if text is None:
        return _years(request)
    if not _YEAR.fullmatch(text):
        log.warning(f"invalid year {text!r}")
        return []
    year = int(text)
    return _pictures(request, lambda: browse.pictures_in_year(request.conn, request.roots, year))


# --- /v1/places ------------------------------------------------------------------------------


def _city_group(request: _Request, city: browse.City) -> _Group:
    """Build the folder item of a city: its name, with its country if the name is ambiguous.

    Args:
        request: The request.
        city: The city.

    Returns:
        The folder item to be.
    """
    label = city.city
    if city.ambiguous:
        label = ui.tr(_CITY_OF_COUNTRY).format(city=city.city, country=city.country)
    url = items.lookup_url("places", request.version, country=city.country, city=city.city)
    return _Group(label, url, city.picture_count, city.thumb_id)


def _cities(request: _Request) -> list[Item]:
    """List the cities by label, naturally.

    Args:
        request: The request.

    Returns:
        The city items.
    """
    groups = [_city_group(request, city) for city in browse.cities(request.conn, request.roots)]
    groups.sort(key=lambda group: paths.name_sort_key(group.label, group.label))
    return _group_items(request, groups, "city")


def _shown_cities(request: _Request) -> list[Item]:
    """List the cities while places are shown.

    Args:
        request: The request.

    Returns:
        The city items; none while places are hidden.
    """
    return _cities(request) if request.mode == LocationMode.PLACES else []


def _places(request: _Request) -> list[Item]:
    """Answer ``/v1/places``: the cities, or a city's pictures by ``country`` and ``city``.

    Args:
        request: The request.

    Returns:
        The items; none while places are hidden, and none, with a warning, for a ``country``
        without a ``city`` or the reverse.
    """
    if request.mode != LocationMode.PLACES:
        return []
    country = request.params.get("country")
    city = request.params.get("city")
    if country is None and city is None:
        return _cities(request)
    if country is None or city is None:
        log.warning(f"places need a country and a city, not {country!r} and {city!r}")
        return []
    return _pictures(
        request, lambda: browse.pictures_in_city(request.conn, request.roots, country, city)
    )


# The folder list of each node, by the node's internal name.
_NODE_LISTS: dict[str, Route] = {
    album_nodes.ALL: _all_list,
    album_nodes.SYSTEM: _system_items,
    album_nodes.USER: functools.partial(_user_list, album_nodes.USER),
    album_nodes.RECENT: functools.partial(_user_list, album_nodes.RECENT),
    album_nodes.RANDOM: functools.partial(_user_list, album_nodes.RANDOM),
    album_nodes.YEARS: _years,
    album_nodes.PLACES: _shown_cities,
}

_ROUTES: dict[str, Route] = {
    "": _entry_points,
    "albums": _albums,
    "folders": _folders,
    "lastfolders": _last_folders,
    "dates": _dates,
    "places": _places,
}


def _notify_network(conn: db.Connection, roots: Mapping[str, str], hidden: frozenset[str]) -> None:
    """Say that lists can take long to open while a network Source has records (spec FR-057).

    Shown once per Kodi session, only for a list opened in a media window: a skin widget on Home
    neither sees it nor uses it up. The checks go from cheap to costly: the claim (one property
    read), the network roots, their records (indexed lookups), and last the window, whose query
    waits for Kodi's GUI lock. A local-only library, or network Sources without records, never
    query the window.

    Args:
        conn: A library connection.
        roots: The current Source roots, identity key to access path.
        hidden: The restricted Source roots: a root Kodi refuses because of them is not there
            (``paths.kodi_refuses``, T246, T251); an open network root nested in one is.
    """
    if session.notice_shown(_NETWORK_NOTICE):
        return
    network = [
        key
        for key, access in roots.items()
        if paths.is_network(access) and not paths.kodi_refuses(hidden, roots, key)
    ]
    if not any(pictures.has_records(conn, key) for key in network):
        return
    if plugin.opened_in_media_window() and session.claim_notice(_NETWORK_NOTICE):
        ui.notify(_NETWORK_LISTS)


def _answer(
    version: str, conn: db.Connection, route: Sequence[str], params: Mapping[str, str]
) -> plugin.Listing | None:
    """Answer one request of a version.

    Args:
        version: ``items.V1`` or ``items.V2``.
        conn: A library connection.
        route: The path segments below the version; none for its root.
        params: The query parameters, decoded; unknown ones are ignored.

    Returns:
        The items, Kodi not to save them while a Source can be restricted; ``None`` if the
        contract has no such route.
    """
    if len(route) > 1:
        return None
    answer = _ROUTES.get(route[0] if route else "")
    if answer is None:
        return None
    mode = readmodels.location_mode(settings.location_enabled(), settings.location_geocode())
    roots = {root.identity_root: root.access_root for root in sources.load_sources().roots}
    restricted = sources.restrictions()
    representative.hide_below(conn, restricted.roots, roots)
    _notify_network(conn, roots, restricted.roots)
    items = answer(_Request(conn, params, mode, roots, restricted.roots, version))
    # Here, not in the router, so the slideshow's ``/internal/`` list, whose labels carry its
    # order, never offers another one.
    if any(not item.is_folder for item in items):
        plugin.add_sort_methods()
    return plugin.Listing(items, not restricted.possible)


# The router's handlers, one per version.
handle = functools.partial(_answer, items.V1)
handle_v2 = functools.partial(_answer, items.V2)
