"""The Picture Source roots from Kodi's ``sources.xml`` (research R4, tasks T057).

- A profile whose ``<hassources>`` in ``special://masterprofile/profiles.xml`` is false shares
  the master's Sources: only ``special://masterprofile/sources.xml`` is read, as Kodi does
  (``CMediaSourceSettings::GetSourcesFile``, T193). Otherwise ``special://profile/sources.xml`` is
  read when it exists, else the master's. Only ``<pictures>`` is read; Kodi also reads the
  legacy ``<bookmark>`` element as a Source (``CMediaSourceSettings::GetSources``).
- Kodi stores a multipath Source as one ``<path>`` element per path
  (``CMediaSourceSettings::SetSources``). A ``multipath://`` path is split as well, each part
  URL-decoded (``%XX`` as UTF-8, ``+`` as a space). Every path is a root of its own (PRD §4.1).
- ``special://`` paths are translated. Virtual paths (``plugin://``, ``upnp://``, ``addons://``,
  ``*db://``) give no root; they are returned, without credentials, for the scan to report.
- A root keeps its access path as written, credentials included, in memory only; its identity key
  has none (constitution III). A root that appears twice keeps its first definition.

The JSON-RPC ``Files.GetSources`` does not give the roots: it removes SMB credentials (docs/poc.md
C1a). It only tells which Sources are locked now: :func:`restrictions` (T246) gives the roots
the lists treat as not there, those of a Source that does not allow sharing or has a
``<lockmode>`` and is locked, and whether any Source can be restricted at all. Kodi refuses
``Files.GetDirectory`` for both (``CFileUtils::RemoteAccessAllowed``, by the deepest matching
Source), but ``xbmcvfs.exists`` checks neither.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Iterable, Iterator, NamedTuple, Sequence
from urllib.parse import unquote_plus

from ..domain import paths
from ..kodi import jsonrpc, log, vfs

_SOURCES_FILES = ("special://profile/sources.xml", "special://masterprofile/sources.xml")
_PROFILES_FILE = "special://masterprofile/profiles.xml"
_PROFILE_FOLDER = "special://profile/"
_MASTER_FOLDER = "special://masterprofile/"
_SOURCE_TAGS = ("source", "bookmark")
_MULTIPATH = "multipath://"
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*)://")
_VIRTUAL_SCHEMES = ("plugin", "upnp", "addons")
_DATABASE_SCHEME_SUFFIX = "db"
_FALSE_WORDS = ("off", "no", "disabled", "false", "0")  # Kodi's XMLUtils::GetBoolean


class SourceRoot(NamedTuple):
    """One root of a Picture Source.

    Attributes:
        identity_root: The root's identity key (research R6), without credentials.
        access_root: The root as Kodi defines it, credentials included; never store or log it.
        label: The Source name.
    """

    identity_root: str
    access_root: str
    label: str


class Sources(NamedTuple):
    """The Picture Sources currently defined.

    Attributes:
        roots: The roots, in ``sources.xml`` order.
        skipped: The virtual paths left out, without credentials, in ``sources.xml`` order.
    """

    roots: list[SourceRoot]
    skipped: list[str]


def _profile_has_sources() -> bool | None:
    """Tell whether the current profile has its own Sources, as ``profiles.xml`` says (T193).

    The current profile is the ``<profile>`` whose ``<directory>`` is the folder of
    ``special://profile/``, compared as normalised local paths (a trailing ``/`` or not). A
    directory that is not a ``special://`` or absolute path is relative to the master's folder
    (``CProfileManager::GetProfileUserDataFolder``). A missing ``<hassources>`` means true
    (``CProfile::Load``).

    Returns:
        The current profile's ``<hassources>``; None when ``profiles.xml`` is missing, malformed,
        or has no entry for the current profile.
    """
    if not vfs.exists(_PROFILES_FILE):
        return None
    try:
        profiles = ET.fromstring(vfs.read_text(_PROFILES_FILE))
    except ET.ParseError:
        return None
    master = vfs.translate(_MASTER_FOLDER)
    current = os.path.normpath(vfs.translate(_PROFILE_FOLDER))
    for profile in profiles.iter("profile"):
        directory = vfs.translate(profile.findtext("directory", default=""))
        if os.path.normpath(os.path.join(master, directory)) == current:
            return profile.findtext("hassources", default="").strip().lower() != "false"
    return None


def _sources_file_text() -> str | None:
    """Read the ``sources.xml`` Kodi uses for the current profile (research R4, T193).

    Like ``CMediaSourceSettings::GetSourcesFile``, a profile that shares the master's Sources
    reads only the master's file, even when an old ``sources.xml`` is left in its own folder.
    Otherwise the profile's file is read when it exists, else the master's. For a profile with
    its own Sources Kodi itself has no master fallback; it is kept for safety, and also covers
    a ``profiles.xml`` that cannot tell.

    Returns:
        The file's text, or None when the file to read does not exist.
    """
    files = _SOURCES_FILES[1:] if _profile_has_sources() is False else _SOURCES_FILES
    for path in files:
        if vfs.exists(path):
            return vfs.read_text(path)
    return None


def _picture_sources() -> Iterator[ET.Element]:
    """List the ``<source>`` (and legacy ``<bookmark>``) elements of the picture Sources.

    Yields:
        The elements, in file order.

    Raises:
        xml.etree.ElementTree.ParseError: If the file is not well-formed XML.
    """
    text = _sources_file_text()
    if text is None:
        return
    pictures = ET.fromstring(text).find("pictures")
    if pictures is None:
        return
    yield from (source for source in pictures if source.tag in _SOURCE_TAGS)


def _written_paths(source: ET.Element) -> list[str]:
    """Give the non-empty ``<path>`` values of a Source.

    Args:
        source: A ``<source>`` element.

    Returns:
        The values, in file order.
    """
    return [element.text for element in source.findall("path") if element.text]


def _picture_paths() -> Iterator[tuple[str, str]]:
    """List the ``<path>`` values of the picture Sources.

    Yields:
        ``(label, path)`` for every non-empty ``<path>``, in file order.

    Raises:
        xml.etree.ElementTree.ParseError: If the file is not well-formed XML.
    """
    for source in _picture_sources():
        label = source.findtext("name", default="")
        for path in _written_paths(source):
            yield label, path


def split_multipath(path: str) -> list[str]:
    """Split a ``multipath://`` path into its URL-decoded parts.

    Args:
        path: A Source path, or the path of a Pictures window item (T195).

    Returns:
        The decoded parts, without empty ones; any other path alone.
    """
    if not path.startswith(_MULTIPATH):
        return [path]
    parts = path[len(_MULTIPATH) :].split("/")
    return [unquote_plus(part) for part in parts if part]


def _is_virtual(path: str) -> bool:
    """Tell whether a path is a virtual path that cannot be scanned (research R4).

    Args:
        path: A Source path.

    Returns:
        True for ``plugin://``, ``upnp://``, ``addons://`` and ``*db://``, in any case.
    """
    match = _SCHEME.match(path)
    if match is None:
        return False
    scheme = match.group(1).lower()
    return scheme in _VIRTUAL_SCHEMES or scheme.endswith(_DATABASE_SCHEME_SUFFIX)


def load_sources() -> Sources:
    """Read the current Picture Source roots.

    Returns:
        The roots and the skipped virtual paths. Empty when there is no ``sources.xml``.

    Raises:
        xml.etree.ElementTree.ParseError: If ``sources.xml`` is not well-formed, so that a broken
            file is never taken for "no Sources".
    """
    roots: list[SourceRoot] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for label, written in _picture_paths():
        for path in split_multipath(written):
            if _is_virtual(path):
                skipped.append(paths.strip_credentials(path))
                continue
            access_root = vfs.translate(path)
            identity_root = paths.identity_key(access_root)
            if identity_root not in seen:
                seen.add(identity_root)
                roots.append(SourceRoot(identity_root, access_root, label))
    return Sources(roots, skipped)


class _Access(NamedTuple):
    """What one ``<source>`` says about access to its roots (T246).

    Attributes:
        roots: The identity keys of its paths, virtual ones left out.
        shared: Whether ``<allowsharing>`` is not one of Kodi's false words.
        lockable: Whether it has a ``<lockmode>`` element: Kodi starts with it locked.
    """

    roots: frozenset[str]
    shared: bool
    lockable: bool


def _identity_roots(written: Iterable[str]) -> frozenset[str]:
    """Give the identity keys of Source paths as :func:`load_sources` makes them.

    Args:
        written: Paths as ``sources.xml`` or ``Files.GetSources`` has them; a ``multipath://``
            is split, ``special://`` translated.

    Returns:
        The identity keys, virtual paths left out.
    """
    parts = (part for path in written for part in split_multipath(path))
    return frozenset(paths.identity_key(vfs.translate(p)) for p in parts if not _is_virtual(p))


def _accesses() -> list[_Access]:
    """Read the access settings of every picture Source.

    Returns:
        One entry per ``<source>``, in file order.

    Raises:
        xml.etree.ElementTree.ParseError: If ``sources.xml`` is not well-formed.
    """
    return [
        _Access(
            _identity_roots(_written_paths(source)),
            (source.findtext("allowsharing") or "").lower() not in _FALSE_WORDS,
            source.find("lockmode") is not None,
        )
        for source in _picture_sources()
    ]


def _locked_roots(accesses: Sequence[_Access]) -> set[str]:
    """Find the roots of a ``<lockmode>`` Source that is locked now.

    Kodi lists every Source but the locked ones (``Files.GetSources``). A root defined by several
    Sources is locked when fewer of the listed Sources hold it than ``sources.xml`` defines: one
    of its definitions was left out.

    Args:
        accesses: The access settings of every picture Source; one has ``<lockmode>``.

    Returns:
        The identity keys; every ``<lockmode>`` root if Kodi cannot say (fail closed).
    """
    lockable = {root for access in accesses if access.lockable for root in access.roots}
    try:
        listed = [_identity_roots([path]) for path in jsonrpc.get_sources("pictures")]
    except jsonrpc.SourcesUnavailable as error:
        log.warning(f"sources: {error}; every Source with a lock is hidden")
        return lockable
    defined = Counter(root for access in accesses for root in access.roots)
    shown = Counter(root for roots in listed for root in roots)
    return {root for root in lockable if shown[root] < defined[root]}


class Restrictions(NamedTuple):
    """Which picture Sources are restricted (T246).

    Attributes:
        roots: The identity keys of the roots restricted now.
        possible: Whether any picture Source has a ``<lockmode>`` or does not allow sharing,
            restricted now or not: a list made while it is open must not be saved by Kodi.
    """

    roots: frozenset[str]
    possible: bool


def restrictions() -> Restrictions:
    """Find the Source roots that the lists treat as not there (T246, user decision 2026-12-04).

    A root is restricted when a Source defining it does not allow sharing, or has a
    ``<lockmode>`` and is locked now (:func:`_locked_roots`). Each part of a multipath Source gets
    its Source's settings. Kodi is asked only while a Source has a ``<lockmode>``.

    Returns:
        The restricted roots, and whether a Source can be restricted at all.

    Raises:
        xml.etree.ElementTree.ParseError: If ``sources.xml`` is not well-formed.
    """
    accesses = _accesses()
    restricted = {root for access in accesses if not access.shared for root in access.roots}
    lockable = any(access.lockable for access in accesses)
    if lockable:
        restricted |= _locked_roots(accesses)
    possible = lockable or any(not access.shared for access in accesses)
    return Restrictions(frozenset(restricted), possible)


def restricted_roots() -> frozenset[str]:
    """Find the Source roots that the lists treat as not there (:func:`restrictions`).

    Returns:
        The identity keys of the restricted roots.

    Raises:
        xml.etree.ElementTree.ParseError: If ``sources.xml`` is not well-formed.
    """
    return restrictions().roots


def roots_for(identity_key: str) -> list[SourceRoot]:
    """Find every current Source root that contains a path (PRD §4.1, research R6).

    A picture has a record for each of these roots (its owning Sources). Reads ``sources.xml`` on
    every call; for many paths, call :func:`load_sources` once and use
    ``domain.paths.containing_roots``.

    Args:
        identity_key: The identity key of a picture or folder.

    Returns:
        The roots containing the path (a root contains itself), in ``sources.xml`` order; empty
        when none does.
    """
    by_identity = {root.identity_root: root for root in load_sources().roots}
    return [by_identity[key] for key in paths.containing_roots(by_identity, identity_key)]
