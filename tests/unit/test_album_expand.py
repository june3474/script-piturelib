"""Tests for standard album expansion and the album cycle check (tasks T086).

Rules come from spec FR-026 and FR-028, PRD §7.5 and §7.7 and research R17:

- Members expand in the order they were added; a folder member expands to the pictures below it,
  recursively, in natural path order; a member album expands depth-first, in its own order.
- The same picture is kept only at its first position. "The same picture" is decided by the
  identity key, so two records of one file (nested Sources) are one picture.
- The cycle check is a DFS over the saved dependency graph (standard album members plus smart
  album "album" conditions) with the edited album's edges replaced by its new ones, and it names
  the albums of the cycle.

Every expected value is a hand-written literal (a ``range`` for the long chains).
"""

from __future__ import annotations

from typing import Callable, Iterable, Iterator, Mapping, Optional, Sequence

import pytest
from picturelib.domain.albums import (
    Folder,
    FolderCache,
    Member,
    MemberAlbum,
    Picture,
    expand,
    find_cycle,
)

DEEP = 2000  # longer than the default recursion limit of 1000

MembersOf = Callable[[int], Optional[Sequence[Member]]]
FolderPictures = Callable[[str], Iterable[Picture]]


def _members(table: Mapping[int, Sequence[Member]]) -> MembersOf:
    """Build a ``members_of`` that answers from a table and None for an unknown album.

    Args:
        table: Members of each album, in the order added.

    Returns:
        The lookup.
    """
    return table.get


def _folders(
    table: Mapping[str, Sequence[Picture]], log: list[str] | None = None
) -> FolderPictures:
    """Build a ``folder_pictures`` that answers from a table and nothing for other folders.

    Args:
        table: Pictures below each folder, in the order the storage happens to return them.
        log: If given, every folder asked for is appended to it, in call order.

    Returns:
        The lookup.
    """

    def lookup(path: str) -> Sequence[Picture]:
        """Answer a folder from the table, logging the read.

        Args:
            path: The folder's identity key.

        Returns:
            Its pictures, in table order.
        """
        if log is not None:
            log.append(path)
        return table.get(path, ())

    return lookup


NO_FOLDERS = _folders({})


# --- expand: member order ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("members", "want"),
    [
        pytest.param([], [], id="empty-album"),
        pytest.param(
            [Picture(30, "/p/c.jpg"), Picture(10, "/p/a.jpg"), Picture(20, "/p/b.jpg")],
            [30, 10, 20],
            id="added-order-not-id-or-path-order",
        ),
        pytest.param(
            [Picture(1, "/p/a.jpg"), Folder("/empty"), Picture(2, "/p/b.jpg")],
            [1, 2],
            id="folder-without-pictures-adds-nothing",
        ),
        pytest.param(
            [Picture(1, "/p/a.jpg"), MemberAlbum(99), Picture(2, "/p/b.jpg")],
            [1, 2],
            id="unknown-member-album-adds-nothing",
        ),
    ],
)
def test_expand_keeps_members_in_added_order(members: list[Member], want: list[int]) -> None:
    """Members expand in the order added; members that give no pictures are passed over.

    Args:
        members: Members of album 1, in the order added.
        want: Hand-derived picture IDs.
    """
    assert expand(1, _members({1: members}), NO_FOLDERS) == want


def test_expand_unknown_album_is_empty() -> None:
    """An album ID that no longer exists expands to no pictures instead of raising."""
    assert expand(7, _members({}), NO_FOLDERS) == []


def test_expand_order_follows_members_added_in_steps() -> None:
    """Members appended in later steps come after the earlier ones; a repeat keeps its place."""
    members: list[Member] = [Picture(5, "/p/e.jpg"), Picture(3, "/p/c.jpg")]
    members_of = _members({1: members})
    first = expand(1, members_of, NO_FOLDERS)
    members.append(Picture(1, "/p/a.jpg"))
    second = expand(1, members_of, NO_FOLDERS)
    members.extend([MemberAlbum(2), Picture(4, "/p/d.jpg")])
    third = expand(
        1, _members({1: members, 2: [Picture(5, "/p/e.jpg"), Picture(2, "/p/b.jpg")]}), NO_FOLDERS
    )

    assert (first, second, third) == ([5, 3], [5, 3, 1], [5, 3, 1, 2, 4])


# --- expand: folders ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("folder", "pictures", "want"),
    [
        pytest.param(
            "/pics/trip",
            [
                Picture(1, "/pics/trip/10.jpg"),
                Picture(2, "/pics/trip/day 2/a.jpg"),
                Picture(3, "/pics/trip/2.jpg"),
                Picture(4, "/pics/trip/Day 10/a.jpg"),
                Picture(5, "/pics/trip/day 2/B.jpg"),
            ],
            [3, 1, 2, 5, 4],
            id="numbers-numeric-case-ignored-recursive",
        ),
        pytest.param(
            "/사진/여행",
            [
                Picture(1, "/사진/여행/서울 10.jpg"),
                Picture(2, "/사진/여행/서울 9.jpg"),
                Picture(3, "/사진/여행/부산/1.jpg"),
            ],
            [3, 2, 1],
            id="cjk-path",
        ),
    ],
)
def test_expand_folder_in_natural_path_order(
    folder: str, pictures: list[Picture], want: list[int]
) -> None:
    """A folder member expands to every picture below it in natural path order (FR-028, FR-053).

    Args:
        folder: The folder member's identity key.
        pictures: The pictures below it, in storage order.
        want: Hand-derived picture IDs.
    """
    assert expand(1, _members({1: [Folder(folder)]}), _folders({folder: pictures})) == want


@pytest.mark.parametrize(
    "pictures",
    [
        pytest.param(
            [Picture(9, "/f/a.jpg"), Picture(4, "/f/a.jpg"), Picture(2, "/f/b.jpg")],
            id="larger-id-first",
        ),
        pytest.param(
            [Picture(2, "/f/b.jpg"), Picture(4, "/f/a.jpg"), Picture(9, "/f/a.jpg")],
            id="smaller-id-first",
        ),
    ],
)
def test_expand_folder_keeps_smallest_record_of_one_file(pictures: list[Picture]) -> None:
    """Two records of one file below a folder give one picture, the record with the smaller ID.

    Args:
        pictures: The records below the folder, in storage order.
    """
    assert expand(1, _members({1: [Folder("/f")]}), _folders({"/f": pictures})) == [4, 2]


# --- expand: nested albums ---------------------------------------------------------------------


def test_expand_nested_album_depth_first() -> None:
    """A member album expands in place, its own member albums before its later members."""
    table: dict[int, Sequence[Member]] = {
        1: [Picture(10, "/p/a1.jpg"), MemberAlbum(2), Picture(11, "/p/a2.jpg")],
        2: [Picture(20, "/p/b1.jpg"), MemberAlbum(3), Picture(21, "/p/b2.jpg")],
        3: [Picture(30, "/p/c1.jpg")],
    }

    assert expand(1, _members(table), NO_FOLDERS) == [10, 20, 30, 21, 11]


def test_expand_nested_folder_inside_member_album() -> None:
    """A folder member of a member album expands at that album's position."""
    table: dict[int, Sequence[Member]] = {
        1: [MemberAlbum(2), Picture(1, "/p/z.jpg")],
        2: [Folder("/f")],
    }
    folders = _folders({"/f": [Picture(3, "/f/b.jpg"), Picture(2, "/f/a.jpg")]})

    assert expand(1, _members(table), folders) == [2, 3, 1]


def test_expand_deep_chain_of_albums() -> None:
    """A chain of 2,000 nested albums expands without exhausting the recursion limit."""
    table: dict[int, Sequence[Member]] = {
        i: [Picture(i, f"/p/{i}.jpg"), MemberAlbum(i + 1)] for i in range(DEEP - 1)
    }
    table[DEEP - 1] = [Picture(DEEP - 1, f"/p/{DEEP - 1}.jpg")]

    assert expand(0, _members(table), NO_FOLDERS) == list(range(DEEP))


# --- expand: first position only ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("table", "folders", "want"),
    [
        pytest.param(
            {1: [Picture(5, "/f/b.jpg"), Folder("/f")]},
            {"/f": [Picture(4, "/f/a.jpg"), Picture(5, "/f/b.jpg"), Picture(6, "/f/c.jpg")]},
            [5, 4, 6],
            id="picture-then-its-folder",
        ),
        pytest.param(
            {1: [Folder("/f"), MemberAlbum(2)], 2: [Picture(7, "/z.jpg"), Picture(4, "/f/a.jpg")]},
            {"/f": [Picture(4, "/f/a.jpg")]},
            [4, 7],
            id="folder-then-album-with-the-picture",
        ),
        pytest.param(
            {1: [Picture(7, "/pics/x.jpg"), MemberAlbum(2)],
             2: [Picture(3, "/pics/x.jpg"), Picture(8, "/pics/y.jpg")]},
            {},
            [7, 8],
            id="two-records-of-one-file",
        ),
    ],
)  # fmt: skip
def test_expand_keeps_a_picture_only_at_its_first_position(
    table: dict[int, Sequence[Member]], folders: dict[str, Sequence[Picture]], want: list[int]
) -> None:
    """A picture reached again, by any member or record of the same file, is dropped (FR-026).

    Args:
        table: Members of each album.
        folders: Pictures below each folder.
        want: Hand-derived picture IDs.
    """
    assert expand(1, _members(table), _folders(folders)) == want


def test_expand_diamond_expands_shared_album_once() -> None:
    """An album reached twice contributes only at its first position, from a single expansion.

    Album 4 answers differently on each call, as a randomly sorted, limited smart album would; a
    second expansion would add picture 41.
    """
    answers: Iterator[Sequence[Member]] = iter(
        [[Picture(40, "/p/d.jpg")], [Picture(41, "/p/e.jpg")]]
    )
    table: dict[int, Sequence[Member]] = {
        1: [MemberAlbum(2), MemberAlbum(3)],
        2: [Picture(20, "/p/b.jpg"), MemberAlbum(4)],
        3: [MemberAlbum(4), Picture(30, "/p/c.jpg")],
    }

    def members_of(album_id: int) -> Sequence[Member] | None:
        """Answer album 4 from the changing answers and the others from the table.

        Args:
            album_id: The album.

        Returns:
            Its members.
        """
        return next(answers) if album_id == 4 else table.get(album_id)

    assert expand(1, members_of, NO_FOLDERS) == [20, 40, 30]


@pytest.mark.parametrize(
    ("table", "want"),
    [
        pytest.param({1: [MemberAlbum(1), Picture(1, "/p/a.jpg")]}, [1], id="self"),
        pytest.param(
            {1: [Picture(1, "/p/a.jpg"), MemberAlbum(2)],
             2: [Picture(2, "/p/b.jpg"), MemberAlbum(1), Picture(3, "/p/c.jpg")]},
            [1, 2, 3],
            id="indirect",
        ),
    ],
)  # fmt: skip
def test_expand_stops_at_a_stored_cycle(
    table: dict[int, Sequence[Member]], want: list[int]
) -> None:
    """A cycle in a damaged database does not loop: an album already being expanded is skipped.

    Args:
        table: Members of each album, with a cycle.
        want: Hand-derived picture IDs.
    """
    assert expand(1, _members(table), NO_FOLDERS) == want


# --- expand: the caller's folder cache (T205) ---------------------------------------------------

# Album 2 holds folder /b, a picture and album 1; album 1 holds folders /a and /b. Expanding 2
# reaches /b twice (directly and through album 1), and expanding 1 after it reaches /a and /b again.
SHARED_TABLE: dict[int, Sequence[Member]] = {
    1: [Folder("/a"), Folder("/b")],
    2: [Folder("/b"), Picture(9, "/p/q.jpg"), MemberAlbum(1)],
}
SHARED_FOLDERS: dict[str, Sequence[Picture]] = {
    "/a": [Picture(2, "/a/y.jpg"), Picture(1, "/a/x.jpg")],
    "/b": [Picture(3, "/b/z.jpg")],
}


def test_expand_with_a_shared_cache_reads_each_folder_once() -> None:
    """Two expansions sharing one cache read /b and /a once in all, with the uncached results.

    Album 2: /b gives 3, then 9, then album 1: /a gives 1, 2 (x before y), /b adds nothing.
    """
    log: list[str] = []
    cache: FolderCache = {}
    folders = _folders(SHARED_FOLDERS, log)

    second = expand(2, _members(SHARED_TABLE), folders, cache)
    first = expand(1, _members(SHARED_TABLE), folders, cache)

    assert (second, first, log) == ([3, 9, 1, 2], [1, 2, 3], ["/b", "/a"])


def test_expand_without_a_cache_reads_every_folder_member_again() -> None:
    """Without a cache nothing is remembered, not even within one expansion (no hidden state)."""
    log: list[str] = []
    folders = _folders(SHARED_FOLDERS, log)

    second = expand(2, _members(SHARED_TABLE), folders)
    first = expand(1, _members(SHARED_TABLE), folders)

    assert (second, first, log) == ([3, 9, 1, 2], [1, 2, 3], ["/b", "/a", "/b", "/a", "/b"])


def test_expand_lists_a_cached_folder_in_album_order() -> None:
    """A folder served from the cache is still in natural order, ties by record ID.

    The lookup answers img10 first and the two records of img2 larger ID first: in album order
    img2 (record 6, the smaller ID) comes before img10 (record 5).
    """
    folders = _folders(
        {"/f": [Picture(5, "/f/img10.jpg"), Picture(7, "/f/img2.jpg"), Picture(6, "/f/img2.jpg")]}
    )
    table: dict[int, Sequence[Member]] = {1: [Folder("/f")], 2: [Folder("/f")]}
    cache: FolderCache = {}

    expand(1, _members(table), folders, cache)

    assert expand(2, _members(table), folders, cache) == [6, 5]


@pytest.mark.parametrize("cache_use", ["none", "fresh", "warm"])
@pytest.mark.parametrize(
    ("table", "folders", "want"),
    [
        pytest.param(
            {1: [Folder("/f/sub"), Folder("/f")]},
            {"/f": [Picture(1, "/f/b.jpg"), Picture(2, "/f/sub/a.jpg"), Picture(3, "/f/a.jpg")],
             "/f/sub": [Picture(2, "/f/sub/a.jpg")]},
            [2, 3, 1],
            id="folder-and-its-sub-folder",
        ),
        pytest.param(
            {1: [MemberAlbum(2), MemberAlbum(3)],
             2: [Folder("/d"), MemberAlbum(4)],
             3: [MemberAlbum(4), Picture(30, "/p/c.jpg")],
             4: [Folder("/d"), Picture(40, "/p/e.jpg")]},
            {"/d": [Picture(10, "/d/10.jpg"), Picture(11, "/d/2.jpg")]},
            [11, 10, 40, 30],
            id="diamond-of-albums-sharing-a-folder",
        ),
        pytest.param(
            {1: [Picture(2, "/g/b.jpg"), Folder("/g"), MemberAlbum(2)],
             2: [Folder("/g"), Picture(5, "/z.jpg")]},
            {"/g": [Picture(2, "/g/b.jpg"), Picture(1, "/g/a.jpg")]},
            [2, 1, 5],
            id="picture-also-inside-a-folder-member",
        ),
    ],
)  # fmt: skip
def test_expand_with_a_cache_keeps_the_uncached_result(
    table: dict[int, Sequence[Member]],
    folders: dict[str, Sequence[Picture]],
    want: list[int],
    cache_use: str,
) -> None:
    """Overlapping folders, diamonds and repeated pictures give the same list with a cache.

    Args:
        table: Members of each album.
        folders: Pictures below each folder, in storage order.
        want: Hand-derived picture IDs, the same with and without a cache.
        cache_use: ``none``; ``fresh`` (an empty cache); ``warm`` (one the same album filled).
    """
    cache: FolderCache | None = None if cache_use == "none" else {}
    if cache_use == "warm":
        expand(1, _members(table), _folders(folders), cache)

    assert expand(1, _members(table), _folders(folders), cache) == want


# --- find_cycle --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("graph", "edited", "new_edges", "want"),
    [
        pytest.param({}, 1, [], None, id="no-edges"),
        pytest.param({}, 1, [1], [1, 1], id="direct-self"),
        pytest.param({2: [3], 3: [1]}, 1, [2], [1, 2, 3, 1], id="indirect"),
        pytest.param({2: [4], 3: [4], 4: []}, 1, [2, 3], None, id="diamond-is-not-a-cycle"),
        pytest.param({2: [], 3: [4], 4: [1]}, 1, [2, 3], [1, 3, 4, 1], id="cycle-via-later-edge"),
        pytest.param({2: [1], 3: [1]}, 1, [3, 2], [1, 3, 1], id="first-cycle-in-edge-order"),
        pytest.param({1: [], 2: [1]}, 1, [2], [1, 2, 1], id="new-edge-closes-saved-path"),
        pytest.param({1: [2], 2: [1]}, 1, [], None, id="saved-edges-of-edited-replaced"),
        pytest.param({2: [3]}, 9, [2], None, id="new-album-not-in-graph"),
        pytest.param({2: [3], 3: [2]}, 1, [2], [2, 3, 2], id="damaged-cycle-below-edited"),
    ],
)
def test_find_cycle(
    graph: dict[int, list[int]], edited: int, new_edges: list[int], want: list[int] | None
) -> None:
    """The check runs on the saved graph with the edited album's edges replaced by the new ones.

    Args:
        graph: Saved dependency edges (members and smart "album" conditions).
        edited: The album being saved.
        new_edges: Its dependencies after the edit.
        want: Hand-derived cycle, first album repeated at the end, or None.
    """
    assert find_cycle(graph, edited, new_edges) == want


def test_find_cycle_deep_chain() -> None:
    """A cycle through a chain of 2,000 albums is found without exhausting the recursion limit."""
    graph = {i: [i + 1] for i in range(1, DEEP)}

    assert find_cycle(graph, DEEP, [1]) == [DEEP] + list(range(1, DEEP + 1))


def test_find_cycle_deep_chain_without_cycle() -> None:
    """A 2,000-album chain without a way back to the edited album is not a cycle."""
    graph = {i: [i + 1] for i in range(1, DEEP)}

    assert find_cycle(graph, 0, [1]) is None


class _ReadCountingGraph(Mapping[int, Sequence[int]]):
    """A dependency graph that records every album whose edges are read."""

    def __init__(self, edges: dict[int, Sequence[int]]) -> None:
        """Keep the edges.

        Args:
            edges: Dependencies of each album.
        """
        self._edges = edges
        self.reads: list[int] = []

    def __getitem__(self, album: int) -> Sequence[int]:
        """Give an album's edges and record the read.

        Args:
            album: The album.

        Returns:
            Its dependencies.
        """
        self.reads.append(album)
        return self._edges[album]

    def __iter__(self) -> Iterator[int]:
        """Iterate over the albums.

        Returns:
            The albums with edges.
        """
        return iter(self._edges)

    def __len__(self) -> int:
        """Count the albums.

        Returns:
            The number of albums with edges.
        """
        return len(self._edges)


def test_find_cycle_reads_each_shared_album_once() -> None:
    """Albums shared by many paths are searched once, so the check stays linear in the graph.

    Album ``i`` depends on ``i + 1`` and ``i + 2`` (a ladder of diamonds): there are about 75,000
    paths through albums 1 to 25, but each album's edges are read only once.
    """
    graph = _ReadCountingGraph({i: [j for j in (i + 1, i + 2) if j <= 25] for i in range(1, 26)})

    assert find_cycle(graph, 0, [1]) is None
    assert sorted(graph.reads) == list(range(1, 26))
