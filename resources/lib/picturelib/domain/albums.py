"""Standard album expansion and the album dependency cycle check (PRD §7.5, §7.7, research R17).

- :func:`expand` turns a standard album into its ordered picture IDs: members in the order added,
  folders in natural path order (recursive), member albums depth-first, each file once at its
  first position, compared by identity key so that records of one file in nested Sources are one
  picture (spec FR-026, FR-028).
- :func:`find_cycle` checks the album dependency graph as it will be after saving an edit.

Both are pure: the storage and service layers inject lookups. A smart album member can be given
to :func:`expand` by having ``members_of`` answer its result as :class:`Picture` members.

:func:`expand` can share a :data:`FolderCache` between expansions (T205): each folder member is
then read and sorted once for all of them. The cache belongs to the caller, which must give it
only to expansions that read the same database state with the same Source roots, and must not
keep it beyond one request. Without one, nothing is remembered.
"""

from __future__ import annotations

from typing import (
    Callable,
    Iterable,
    Iterator,
    Mapping,
    MutableMapping,
    NamedTuple,
    Sequence,
    Union,
)

from . import paths


class Picture(NamedTuple):
    """A picture record: a picture member, or one picture below a folder member."""

    picture_id: int
    identity_key: str


class Folder(NamedTuple):
    """A folder member: the identity key of the folder."""

    path: str


class MemberAlbum(NamedTuple):
    """An album member: the internal ID of another user album."""

    album_id: int


Member = Union[Picture, Folder, MemberAlbum]

# A caller's cache of folder members' pictures in album order, by folder path (see the module).
FolderCache = MutableMapping[str, Sequence[Picture]]


def _in_album_order(pictures: Iterable[Picture]) -> list[Picture]:
    """Sort a folder's pictures into album order.

    Args:
        pictures: The pictures below a folder, in any order.

    Returns:
        The pictures in natural path order, ties by record ID.
    """
    return sorted(pictures, key=lambda p: (paths.path_sort_key(p.identity_key), p.picture_id))


def _member_pictures(
    member: Picture | Folder,
    folder_pictures: Callable[[str], Iterable[Picture]],
    folder_cache: FolderCache | None,
) -> Iterable[Picture]:
    """Give the pictures of a picture or folder member, in album order.

    Args:
        member: The member.
        folder_pictures: The pictures below a folder, recursively, in any order.
        folder_cache: The caller's cache of folders' pictures in album order, by folder path;
            a folder it lacks is read, sorted and stored as a tuple. None reads and sorts again.

    Returns:
        The picture itself, or the folder's pictures in natural path order, ties by record ID.
    """
    if isinstance(member, Picture):
        return (member,)
    if folder_cache is None:
        return _in_album_order(folder_pictures(member.path))
    ordered = folder_cache.get(member.path)
    if ordered is None:
        ordered = folder_cache[member.path] = tuple(_in_album_order(folder_pictures(member.path)))
    return ordered


def expand(
    album_id: int,
    members_of: Callable[[int], Sequence[Member] | None],
    folder_pictures: Callable[[str], Iterable[Picture]],
    folder_cache: FolderCache | None = None,
) -> list[int]:
    """Expand a standard album to its ordered picture IDs (FR-026, FR-028).

    Members expand in the order added and member albums depth-first, with an explicit stack so
    that a long chain of albums cannot exhaust the recursion limit. Each album is expanded once:
    one reached again (a diamond, or a cycle in a damaged database) adds nothing more.

    Args:
        album_id: The album to expand.
        members_of: The members of an album in the order added, or None for an album that does
            not exist (a dangling reference); such an album adds no pictures.
        folder_pictures: The pictures below a folder, recursively, in any order.
        folder_cache: A cache of folders' pictures in album order, by folder path, owned by the
            caller and shared by expansions of the same database state with the same roots
            within one request; a folder is read through ``folder_pictures`` only if it is
            missing. None (the default) remembers nothing, not even within this expansion.

    Returns:
        The picture IDs, each file once: the record at its first position.
    """
    result: list[int] = []
    seen_keys: set[str] = set()
    expanded = {album_id}
    stack: list[Iterator[Member]] = [iter(members_of(album_id) or ())]
    while stack:
        member = next(stack[-1], None)
        if member is None:
            stack.pop()
        elif isinstance(member, MemberAlbum):
            if member.album_id not in expanded:
                expanded.add(member.album_id)
                stack.append(iter(members_of(member.album_id) or ()))
        else:
            for picture in _member_pictures(member, folder_pictures, folder_cache):
                if picture.identity_key not in seen_keys:
                    seen_keys.add(picture.identity_key)
                    result.append(picture.picture_id)
    return result


def find_cycle(
    graph: Mapping[int, Sequence[int]], edited_album: int, new_edges: Sequence[int]
) -> list[int] | None:
    """Find an album dependency cycle in the state after saving an edit (FR-026, data-model §5).

    A depth-first search from the edited album over ``graph`` with the edited album's edges
    replaced by ``new_edges``, with an explicit stack so that a long chain of albums cannot exhaust
    the recursion limit. Every new cycle passes through the edited album, since only its edges
    change; a cycle already in a damaged ``graph`` below it is reported too.

    Args:
        graph: The saved dependency edges: for each album, the albums it depends on (standard
            album members and smart album "album" conditions), in a stable order.
        edited_album: The album being saved; it need not be in ``graph`` yet.
        new_edges: The albums the edited album will depend on, in member order.

    Returns:
        The first cycle found, following the edges in order, from the album where it closes
        back to that album (``[a, b, c, a]``; ``[a, a]`` for an album containing itself), or None.
    """
    path = [edited_album]
    on_path = {edited_album}
    finished: set[int] = set()
    stack: list[Iterator[int]] = [iter(new_edges)]
    while stack:
        target = next(stack[-1], None)
        if target is None:
            stack.pop()
            finished.add(path[-1])
            on_path.discard(path.pop())
        elif target in on_path:
            return path[path.index(target) :] + [target]
        elif target not in finished:
            # The edited album is always on the path, so its saved edges are never followed.
            path.append(target)
            on_path.add(target)
            stack.append(iter(graph.get(target, ())))
    return None
