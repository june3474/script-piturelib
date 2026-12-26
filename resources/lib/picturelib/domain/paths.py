"""Path identity keys, Source containment, folder levels, natural sort keys and network paths.

Identity keys follow research R6: credentials removed, scheme and host lower-cased, Windows drive
paths in ``/`` form, one ``/`` per separator, no trailing separator, NFC. Containment is decided
per path segment. Sort keys follow research R7 so that a BINARY comparison of the stored keys is
the natural order of spec FR-053. A network path is a URL-shaped one other than ``special://``
(spec FR-057).

:func:`picturefolder_url` is Kodi's art URL for its picture of a folder. It is built here because
the lookup shows it and the scan deletes the cached one, and both must give the same text (T277).
"""

from __future__ import annotations

import functools
import re
import string
import unicodedata
from typing import AbstractSet, Iterable, Optional, Tuple

_URL = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*://)([^/]*)(.*)", re.DOTALL)
_WINDOWS_DRIVE = re.compile(r"[A-Za-z]:[\\/]")
_WINDOWS_BACKSLASH_ROOT = re.compile(r"[A-Za-z]:\\")
_SEPARATOR_RUN = re.compile(r"/{2,}")
_DIGITS = re.compile(r"[0-9]+")
_SPECIAL = "special://"
# ``CURL::Encode`` keeps ASCII letters, digits and these; every other byte becomes ``%xx``.
_URL_SAFE = frozenset((string.ascii_letters + string.digits + "-._!()").encode("ascii"))
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)

_SEGMENT_SEPARATOR = "\x01"
_NUMBER_MARK = "\x02"
_TAIL_SEPARATOR = "\x01\x01"
# The natural sort keys kept: an album list sorts the same folder's pictures for every album
# that reaches it (T202). Bounded (about 15 MB when full), since the service process is
# long-lived; three times the supported 10,000 pictures, so such a list hits the cache.
_SORT_KEY_CACHE = 32768

FolderLevels = Tuple[str, Optional[str], Optional[str], Optional[str], Optional[str], str]


def strip_credentials(path: str) -> str:
    """Remove the user info (``user:pass@`` or ``user@``) from a URL-form path.

    Args:
        path: Any Kodi path.

    Returns:
        The path without user info; other paths are returned unchanged.
    """
    match = _URL.match(path)
    if match is None:
        return path
    scheme, authority, rest = match.groups()
    return scheme + authority.rpartition("@")[2] + rest


def is_network(path: str) -> bool:
    """Tell whether a Source path is a network connection (PRD §9.2, spec FR-057).

    Args:
        path: A Source path as Kodi defines it, credentials allowed.

    Returns:
        True for a URL-shaped ``<scheme>://`` path other than ``special://``, in any case.
    """
    match = _URL.match(path)
    return match is not None and match.group(1).lower() != _SPECIAL


def identity_key(path: str) -> str:
    """Normalise a path to its identity key (research R6).

    ``special://`` paths must be translated by the caller first; this module has no Kodi access.

    Args:
        path: Path as Kodi or the disk reports it, credentials allowed.

    Returns:
        The identity key: no credentials, lower-case scheme and host (port kept), Windows drive
        paths with ``/`` and an upper-case drive letter, each run of ``/`` in the path part as one
        (the scheme's ``//`` stays), no trailing separator, NFC. Percent encoding and the case of
        the path part are kept.
    """
    path = strip_credentials(path)
    head = ""
    match = _URL.match(path)
    if match is not None:
        scheme, authority, path = match.groups()
        head = scheme.lower() + authority.lower()
    elif _WINDOWS_DRIVE.match(path):
        path = path[0].upper() + path[1:].replace("\\", "/")
    path = head + _SEPARATOR_RUN.sub("/", path)
    return unicodedata.normalize("NFC", path.rstrip("/"))


def is_under(root: str, path: str) -> bool:
    """Tell whether a path lies strictly below a root, comparing whole segments.

    Args:
        root: Identity key of the ancestor folder.
        path: Identity key to test.

    Returns:
        True when ``path`` starts with ``root + "/"``.
    """
    return path.startswith(root + "/")


def containing_roots(roots: Iterable[str], path: str) -> list[str]:
    """List every Source root that contains a path (PRD §4.1, research R6).

    With nested Sources a path lies below several roots; a picture has a record for each of them,
    so no root is preferred here.

    Args:
        roots: Identity keys of the Source roots.
        path: Identity key of a picture or folder. A root contains itself.

    Returns:
        The containing roots in the order of ``roots``; empty when no root contains the path.
    """
    return [root for root in roots if root == path or is_under(root, path)]


def without_ascii_case(text: str) -> str:
    """Fold the ASCII letters of a text to lower case, as Kodi's ``StringUtils::ToLowerAscii``.

    Args:
        text: Any text.

    Returns:
        The text with ``A``-``Z`` in lower case; every other character, ``Ä`` included, kept.
    """
    return text.translate(_ASCII_LOWER)


def kodi_refuses(restricted: AbstractSet[str], roots: Iterable[str], path: str) -> bool:
    """Tell whether Kodi may refuse to list a folder because of a restricted Source (T250).

    Kodi 21.3 picks the Source deciding a folder in ``CUtil::GetMatchingSource``: both paths end
    with ``/`` and are compared with ``StringUtils::StartsWithNoCase``, which folds only ASCII
    ``A``-``Z`` (``ToLowerAscii``: ``Ä`` and ``ä`` stay different); the longest Source path wins,
    the first of equally long ones. ``CFileUtils::RemoteAccessAllowed`` then refuses the folder
    when that Source is locked or not shared. Of equally long matches this counts any restricted
    one, whatever the order: never judge when in doubt. Clean judges no record of such a folder
    (T250); the lookup lists and the slideshow treat such a file or folder as not there (T251).

    Args:
        restricted: Identity keys of the restricted Source roots.
        roots: Identity keys of every current Source root.
        path: Identity key of the folder. A root contains itself.

    Returns:
        True when one of the longest roots containing the folder, ASCII case ignored, is
        restricted.
    """
    folded = without_ascii_case(path)
    found = [root for root in roots if containing_roots([without_ascii_case(root)], folded)]
    longest = max((len(root) for root in found), default=0)
    return any(len(root) == longest for root in found if root in restricted)


def relative_path(root: str, path: str) -> str:
    """Split the part of a path below its root.

    Args:
        root: Identity key of the owning Source root.
        path: Identity key below ``root``.

    Returns:
        The ``/``-separated path relative to ``root``.

    Raises:
        ValueError: If ``path`` is not below ``root``.
    """
    if not is_under(root, path):
        raise ValueError("path is not under root")
    return path[len(root) + 1 :]


def tail_segments(path: str, count: int) -> list[str]:
    r"""Take the last segments of a path as written, keeping its disk notation (NFD, case).

    Unlike :func:`relative_path` this works on the path as Kodi or the disk gives it, not on its
    identity key, so the segments still open the files.

    Args:
        path: A path, with or without a trailing separator; Windows drive paths may use ``\``.
            Doubled separators count as one, as in :func:`identity_key`.
        count: How many segments.

    Returns:
        The segments, outermost first; none for ``0``.
    """
    if count == 0:
        return []
    if _WINDOWS_DRIVE.match(path):
        path = path.replace("\\", "/")
    return [segment for segment in path.split("/") if segment][-count:]


def folder_levels(root: str, rel_path: str) -> FolderLevels:
    """Derive the folder levels of a picture (PRD §4.3).

    Args:
        root: Identity key of the owning Source root; its last segment is the first level.
        rel_path: ``/``-separated picture path relative to ``root``.

    Returns:
        ``(1st, 2nd, 3rd, 4th, 5th, last)``: the first five folders from the root folder down,
        None where a level does not exist, and the folder that directly holds the picture.
    """
    folders = [root.rsplit("/", 1)[-1]] + rel_path.split("/")[:-1]
    padded = folders[:5] + [None] * (5 - len(folders[:5]))
    return folders[0], padded[1], padded[2], padded[3], padded[4], folders[-1]


def access_path(source_access_root: str, rel_path: str) -> str:
    """Build the path used to reach a file now (research R6).

    Args:
        source_access_root: The Source root as Kodi currently defines it, credentials included.
        rel_path: Stored ``/``-separated relative path in disk notation.

    Returns:
        The root joined with the relative path, using the root's own separator.
    """
    separator = "\\" if _WINDOWS_BACKSLASH_ROOT.match(source_access_root) else "/"
    if not source_access_root.endswith(separator):
        source_access_root += separator
    return source_access_root + rel_path.replace("/", separator)


def folder_above(path: str, levels: int) -> str:
    """Give the folder some levels above a file, in the notation of the file's path.

    Args:
        path: The file's access path, as :func:`access_path` builds it.
        levels: How many segments to cut: 1 for the folder that holds the file.

    Returns:
        The folder, ending with the path's separator.
    """
    separator = "\\" if _WINDOWS_BACKSLASH_ROOT.match(path) else "/"
    for _ in range(levels):
        # A Source root may be written with doubled separators, which count as one.
        path = path.rstrip(separator).rpartition(separator)[0] + separator
    return path


def picturefolder_url(folder: str) -> str:
    """Give the art URL of Kodi's own picture of a folder, four of its pictures tiled.

    The text ``CTextureUtils::GetWrappedImageURL(folder, "picturefolder")`` gives in Kodi 21:
    Kodi's texture cache finds its picture by it. ``urllib``'s ``quote`` cannot build it: it
    writes upper-case hex and keeps ``~``.

    Args:
        folder: The folder's path without credentials, ending with its separator.

    Returns:
        ``image://picturefolder@<encoded folder>/``.
    """
    encoded = "".join(
        chr(byte) if byte in _URL_SAFE else f"%{byte:02x}" for byte in folder.encode("utf-8")
    )
    return f"image://picturefolder@{encoded}/"


def _number_key(match: re.Match[str]) -> str:
    r"""Encode a run of digits so that string order equals numeric order.

    Args:
        match: A match of a run of ASCII digits.

    Returns:
        ``\x02``, the digit count without leading zeros as three digits, and those digits.
    """
    digits = match.group().lstrip("0")
    return f"{_NUMBER_MARK}{len(digits):03d}{digits}"


def _segment_key(segment: str) -> str:
    """Build the natural sort key of one NFC path segment.

    Args:
        segment: One path segment or file name, already NFC.

    Returns:
        The case-folded text with every number replaced by its number key.
    """
    parts = []
    position = 0
    for match in _DIGITS.finditer(segment):
        parts.append(segment[position : match.start()].casefold())
        parts.append(_number_key(match))
        position = match.end()
    parts.append(segment[position:].casefold())
    return "".join(parts)


@functools.lru_cache(maxsize=_SORT_KEY_CACHE)
def _cached_path_sort_key(path: str) -> str:
    r"""Build the natural sort key of a path, keeping the last ones built.

    Args:
        path: Identity key of a picture or folder.

    Returns:
        Segment keys joined with ``\x01``, then ``\x01\x01`` and the NFC path as tie-break.
    """
    path = unicodedata.normalize("NFC", path)
    segments = _SEGMENT_SEPARATOR.join(_segment_key(s) for s in path.split("/"))
    return segments + _TAIL_SEPARATOR + path


def path_sort_key(path: str) -> str:
    r"""Build the natural sort key of a path (research R7, spec FR-053).

    The last :data:`_SORT_KEY_CACHE` keys asked for are kept, so a path sorted again costs a
    lookup. The cache sits behind this function so that callers keep its typed signature.

    Args:
        path: Identity key of a picture or folder.

    Returns:
        Segment keys joined with ``\x01``, then ``\x01\x01`` and the NFC path as tie-break.
    """
    return _cached_path_sort_key(path)


def name_sort_key(name: str, path: str) -> str:
    r"""Build the natural sort key of a file name, tie-broken by its path (spec FR-053).

    Args:
        name: File name.
        path: Identity key of the file.

    Returns:
        The name's segment key, ``\x01\x01`` and the NFC path.
    """
    name_key = _segment_key(unicodedata.normalize("NFC", name))
    return name_key + _TAIL_SEPARATOR + unicodedata.normalize("NFC", path)


def folder_range(folder_key: str) -> tuple[str, str]:
    """Give the ``identity_key`` range of the pictures below a folder (data-model §3).

    Args:
        folder_key: Identity key of the folder.

    Returns:
        ``(low, high)`` such that a key is below the folder iff ``low <= key < high``; ``"0"``
        is the character right after ``"/"``.
    """
    return folder_key + "/", folder_key + "0"
