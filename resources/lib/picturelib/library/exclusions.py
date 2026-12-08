r"""Scan exclusion rules: glob patterns and exclusion paths (PRD §7.3.3, tasks T056).

There are two glob settings with the same syntax. File patterns (``exclude_file_globs``) match
files; path patterns (``exclude_path_globs``) match folders and exclude every file below a matching
folder, at any depth. A file pattern never matches a folder, a path pattern never a file name.

Glob patterns are translated to regular expressions here rather than with ``fnmatch``, whose ``*``
crosses ``/`` and which has no ``**``:

- ``*`` is any text without ``/``; ``?`` is one character other than ``/``.
- ``[...]`` is a character set with ``a-z`` ranges; ``[!...]`` negates it and never matches ``/``.
  A ``]`` right after ``[`` or ``[!`` is a member; ``^`` and ``\`` are plain members.
- ``**`` as a whole segment is zero or more folders (``**/x``, ``a/**/b``); as the last segment
  (``a/**``) it is everything below. Elsewhere (``a**b``) it is the same as ``*``.
- Matching is on NFC text, case-sensitive unless the caller asks to ignore case (the
  ``exclude_case_sensitive`` setting, for both glob settings): a file pattern without ``/`` must
  match the whole file name, one with ``/`` the whole path relative to the owning Source root
  (``2024/Seoul/a.jpg``). Below nested Sources the scan decides each owning Source with its own
  relative path (research R6).
- One leading ``/`` anchors a pattern at the owning Source root, as in ``.gitignore``, and is
  dropped for matching: ``/2024/*.jpg`` is ``2024/*.jpg``. The pattern still counts as having a
  ``/``, so ``/a.jpg`` is the root-level ``a.jpg`` only and ``/**`` every file. Only one ``/`` is
  dropped: ``//2024/*.jpg`` matches nothing, as relative paths never start with ``/``.
- A path pattern first loses one trailing ``/`` (``raw/`` is ``raw``, ``/2024/raw/`` is
  ``/2024/raw``); one left empty (``/``) excludes nothing and is not reported. Then, as for files,
  one without ``/`` must match the whole name of a folder, one with ``/`` the whole path of a folder
  relative to the owning Source root (``2024/raw``). The folders of ``a/b/c.jpg`` are ``a`` and
  ``a/b``: the Source root itself is never one, and ``raw//`` (``raw/`` once dropped) matches none.
- A pattern that is not valid (an unclosed ``[``, a reversed range such as ``[z-a]``, ``/`` inside
  a set) is reported as written and ignored.

Exclusion paths are identity keys (research R6) compared exactly: a key excludes itself and,
as a folder, everything below it. Characters such as ``*`` and ``[`` in a key are plain.
"""

from __future__ import annotations

import re
import unicodedata
from typing import AbstractSet, NamedTuple, Sequence

_ANY_TEXT = "[^/]*"
_ONE_CHAR = "[^/]"
_ZERO_OR_MORE_FOLDERS = "(?:[^/]+/)*"
_EVERYTHING_BELOW = ".+"
_GLOBSTAR = "**"


class Glob(NamedTuple):
    """One compiled glob pattern.

    Attributes:
        pattern: The pattern as matched: as the user wrote it, a path pattern without its
            trailing ``/``.
        regex: The pattern as a regular expression, matched against whole NFC text.
        on_path: True when the pattern has a ``/`` (a leading one included) and applies to the
            relative path, False when it applies to the file or folder name.
    """

    pattern: str
    regex: re.Pattern[str]
    on_path: bool


def _translate_set(segment: str, start: int) -> tuple[str, int] | None:
    """Translate the character set whose ``[`` is just before ``start``.

    Args:
        segment: One ``/``-free segment of a pattern.
        start: The index right after the ``[``.

    Returns:
        The set as a regular expression and the index after its ``]``; None if it is not closed.
    """
    negated = segment.startswith("!", start)
    first = start + 1 if negated else start
    end = segment.find("]", first + 1)
    if end < 0:
        return None
    members = segment[first:end]
    last = len(members) - 1
    body = "".join(
        "-" if char == "-" and 0 < index < last else re.escape(char)
        for index, char in enumerate(members)
    )
    return ("[^/" if negated else "[") + body + "]", end + 1


def _translate_segment(segment: str) -> str | None:
    """Translate one ``/``-free segment of a pattern.

    Args:
        segment: The segment.

    Returns:
        The regular expression; None if the segment has an unclosed ``[``.
    """
    parts = []
    index = 0
    while index < len(segment):
        char = segment[index]
        index += 1
        if char == "*":
            parts.append(_ANY_TEXT)
        elif char == "?":
            parts.append(_ONE_CHAR)
        elif char == "[":
            translated = _translate_set(segment, index)
            if translated is None:
                return None
            body, index = translated
            parts.append(body)
        else:
            parts.append(re.escape(char))
    return "".join(parts)


def _translate(pattern: str) -> str | None:
    """Translate a glob pattern to a regular expression, segment by segment.

    One leading ``/`` is dropped: it anchors the pattern at the owning Source root, where a path
    pattern already starts. ``**`` is a globstar in any pattern with a ``/``, ``/**`` included.

    Args:
        pattern: The pattern, NFC.

    Returns:
        The regular expression for a whole match; None if the pattern has an unclosed ``[``.
    """
    on_path = "/" in pattern
    segments = (pattern[1:] if pattern.startswith("/") else pattern).split("/")
    last = len(segments) - 1
    parts = []
    for index, segment in enumerate(segments):
        if segment == _GLOBSTAR and on_path:
            parts.append(_EVERYTHING_BELOW if index == last else _ZERO_OR_MORE_FOLDERS)
            continue
        translated = _translate_segment(segment)
        if translated is None:
            return None
        parts.append(translated if index == last else translated + "/")
    return "".join(parts)


def _compile(pattern: str, case_sensitive: bool) -> Glob | None:
    """Compile one glob pattern.

    Args:
        pattern: The pattern as the user wrote it.
        case_sensitive: Whether upper and lower case are told apart.

    Returns:
        The compiled pattern; None if it is not valid.
    """
    translated = _translate(unicodedata.normalize("NFC", pattern))
    if translated is None:
        return None
    flags = re.DOTALL if case_sensitive else re.DOTALL | re.IGNORECASE
    try:
        regex = re.compile(translated, flags)
    except re.error:
        return None
    return Glob(pattern, regex, "/" in pattern)


def _compile_all(
    text: str, drop_trailing_slash: bool, case_sensitive: bool
) -> tuple[list[Glob], list[str]]:
    """Compile ``|``-separated patterns, skipping the empty ones.

    Args:
        text: Patterns separated by ``|``.
        drop_trailing_slash: Whether one trailing ``/`` is dropped from each pattern first.
        case_sensitive: Whether upper and lower case are told apart.

    Returns:
        The valid patterns compiled, and the invalid patterns as written, in their order.
    """
    globs: list[Glob] = []
    invalid: list[str] = []
    for pattern in text.split("|"):
        matched = pattern[:-1] if drop_trailing_slash and pattern.endswith("/") else pattern
        if not matched:
            continue
        glob = _compile(matched, case_sensitive)
        if glob is None:
            invalid.append(pattern)
        else:
            globs.append(glob)
    return globs, invalid


def compile_globs(text: str, case_sensitive: bool = True) -> tuple[list[Glob], list[str]]:
    """Compile the ``exclude_file_globs`` setting.

    Args:
        text: Patterns separated by ``|``; empty pieces are ignored.
        case_sensitive: Whether upper and lower case are told apart (``exclude_case_sensitive``).

    Returns:
        The valid patterns compiled, and the invalid patterns as written, in their order.
    """
    return _compile_all(text, drop_trailing_slash=False, case_sensitive=case_sensitive)


def compile_path_globs(text: str, case_sensitive: bool = True) -> tuple[list[Glob], list[str]]:
    """Compile the ``exclude_path_globs`` setting.

    One trailing ``/`` is dropped before anything else; a pattern left empty is skipped.

    Args:
        text: Patterns separated by ``|``.
        case_sensitive: Whether upper and lower case are told apart (``exclude_case_sensitive``).

    Returns:
        The valid patterns compiled, and the invalid patterns as written, in their order.
    """
    return _compile_all(text, drop_trailing_slash=True, case_sensitive=case_sensitive)


def _excluded_by_key(identity_key: str, exclusion_keys: AbstractSet[str]) -> bool:
    """Tell whether an identity key or one of its ancestor folders is an exclusion path.

    Args:
        identity_key: The file's identity key.
        exclusion_keys: The exclusion paths' identity keys.

    Returns:
        Whether the key, or a prefix of it ending before a ``/``, is in ``exclusion_keys``.
    """
    if identity_key in exclusion_keys:
        return True
    end = identity_key.rfind("/")
    while end >= 0:
        if identity_key[:end] in exclusion_keys:
            return True
        end = identity_key.rfind("/", 0, end)
    return False


def _excluded_by_glob(rel_path: str, file_name: str, globs: Sequence[Glob]) -> bool:
    """Tell whether a glob pattern matches a file.

    Args:
        rel_path: The ``/``-separated path relative to the owning Source root.
        file_name: The file name.
        globs: The compiled patterns.

    Returns:
        Whether a path pattern (its leading ``/`` dropped) matches the whole path or a name
        pattern the whole name.
    """
    path = unicodedata.normalize("NFC", rel_path)
    name = unicodedata.normalize("NFC", file_name)
    return any(glob.regex.fullmatch(path if glob.on_path else name) for glob in globs)


def _excluded_by_folder(rel_path: str, folder_globs: Sequence[Glob]) -> bool:
    """Tell whether a path pattern matches one of a file's folders below the Source root.

    Args:
        rel_path: The ``/``-separated path relative to the owning Source root.
        folder_globs: The compiled path patterns.

    Returns:
        Whether a path pattern matches the whole path, or a name pattern the name, of a folder
        the file is in, at any depth; the root itself is not one of them.
    """
    if not folder_globs:
        return False
    path = unicodedata.normalize("NFC", rel_path)
    end = path.find("/")
    while end >= 0:
        folder = path[:end]
        name = folder[folder.rfind("/") + 1 :]
        if any(glob.regex.fullmatch(folder if glob.on_path else name) for glob in folder_globs):
            return True
        end = path.find("/", end + 1)
    return False


def is_excluded(
    rel_path: str,
    file_name: str,
    identity_key: str,
    globs: Sequence[Glob],
    exclusion_keys: AbstractSet[str],
    folder_globs: Sequence[Glob],
) -> bool:
    """Decide whether a scan leaves a file out (PRD §7.3.3).

    Args:
        rel_path: The ``/``-separated path relative to the owning Source root, as read from disk.
        file_name: The file name, as read from disk.
        identity_key: The file's identity key.
        globs: The compiled patterns from :func:`compile_globs`.
        exclusion_keys: The exclusion paths' identity keys; a set, so each lookup is direct.
        folder_globs: The compiled patterns from :func:`compile_path_globs`.

    Returns:
        Whether an exclusion path, a file pattern or a path pattern excludes the file.
    """
    return (
        _excluded_by_key(identity_key, exclusion_keys)
        or _excluded_by_glob(rel_path, file_name, globs)
        or _excluded_by_folder(rel_path, folder_globs)
    )
