"""Tests for the scan exclusion rules: glob patterns and exclusion paths (tasks T046).

Rules come from PRD §7.3.3:

- Patterns are separated by ``|``. ``*`` is any text without ``/``, ``?`` one character, ``[...]`` a
  character set and ``**`` zero or more folders. Matching tells case apart only while the
  ``exclude_case_sensitive`` setting is on (off by default, user decision 2026-12-06); the
  setting applies to both glob settings, never to exclusion paths.
- A pattern without ``/`` is matched against the file name, one with ``/`` against the path
  relative to the owning Source root. One leading ``/`` anchors a pattern at that root
  (gitignore-style) and is dropped for matching; the pattern stays a path pattern.
- An invalid pattern is reported and ignored; the other patterns still apply.
- Path patterns (``exclude_path_globs``, user decision 2026-11-17) match folders below the Source
  root, after one trailing ``/`` is dropped: without ``/`` a folder name at any depth, with ``/``
  the folder path. A matching folder excludes every file below it.
- Exclusion paths are exact identity keys (research R6): a folder excludes everything below it and
  ``*``, ``?``, ``[`` in a path are plain characters.

Every expected value is a hand-written literal.
"""

from __future__ import annotations

import unicodedata
from typing import AbstractSet, Sequence

import pytest
from picturelib.domain.paths import identity_key
from picturelib.kodi import settings
from picturelib.library.exclusions import Glob, compile_globs, compile_path_globs, is_excluded

SAJIN_NFC = "\uc0ac\uc9c4"  # "사진" (photo) as two precomposed Hangul syllables
SAJIN_NFD = "\u1109\u1161\u110c\u1175\u11ab"  # the same word as conjoining jamo
SA_NFD = "\u1109\u1161"  # "사" as two conjoining jamo
ROOT = "/media/Photos"
NO_KEYS: AbstractSet[str] = frozenset()
NO_FOLDERS: Sequence[Glob] = ()


def _globs_exclude(text: str, rel_path: str, case_sensitive: bool = True) -> bool:
    """Compile valid patterns and test a file below :data:`ROOT` against them only.

    Args:
        text: ``|``-separated patterns; all must be valid.
        rel_path: The file path relative to the owning Source root, as read from disk.
        case_sensitive: Whether the patterns tell upper and lower case apart.

    Returns:
        Whether the patterns exclude the file.
    """
    globs, invalid = compile_globs(text, case_sensitive=case_sensitive)
    assert invalid == []
    file_name = rel_path.rsplit("/", 1)[-1]
    key = unicodedata.normalize("NFC", f"{ROOT}/{rel_path}")
    return is_excluded(rel_path, file_name, key, globs, NO_KEYS, NO_FOLDERS)


def _keys_exclude(file_key: str, exclusion_keys: AbstractSet[str]) -> bool:
    """Test a file against exclusion paths only, with no glob patterns.

    Args:
        file_key: The file's identity key.
        exclusion_keys: Identity keys of the excluded files and folders.

    Returns:
        Whether the exclusion paths exclude the file.
    """
    globs, _ = compile_globs("")
    file_name = file_key.rsplit("/", 1)[-1]
    return is_excluded(
        "unused/" + file_name, file_name, file_key, globs, exclusion_keys, NO_FOLDERS
    )


def test_hangul_fixture_forms_differ_but_normalise_to_each_other() -> None:
    """Guard the fixtures: the NFD forms really are different strings with the same NFC form."""
    assert SAJIN_NFD != SAJIN_NFC
    assert unicodedata.normalize("NFC", SAJIN_NFD) == SAJIN_NFC
    assert unicodedata.normalize("NFC", SA_NFD) == "\uc0ac"


@pytest.mark.parametrize(
    ("pattern", "rel_path", "want"),
    [
        pytest.param("*.tmp", "a.tmp", True, id="star-name"),
        pytest.param("*.tmp", "2024/x/a.tmp", True, id="name-pattern-at-any-depth"),
        pytest.param("*.tmp", "a.tmp.jpg", False, id="whole-name-must-match"),
        pytest.param("*.tmp", "tmp", False, id="literal-dot-required"),
        pytest.param("a.jpg", "abjpg", False, id="dot-is-not-regex-any"),
        pytest.param("photo (1)+$.jpg", "photo (1)+$.jpg", True, id="regex-specials-literal"),
        pytest.param("photo (1)+$.jpg", "photo 1.jpg", False, id="parens-not-a-group"),
        pytest.param("a\\b.jpg", "a\\b.jpg", True, id="backslash-literal"),
        pytest.param("?.jpg", "a.jpg", True, id="question-one-char"),
        pytest.param("?.jpg", "ab.jpg", False, id="question-not-two"),
        pytest.param("?.jpg", ".jpg", False, id="question-not-zero"),
        pytest.param("[ab].jpg", "b.jpg", True, id="set-member"),
        pytest.param("[ab].jpg", "c.jpg", False, id="set-non-member"),
        pytest.param("[a-c]1.jpg", "b1.jpg", True, id="range-inside"),
        pytest.param("[a-c]1.jpg", "d1.jpg", False, id="range-outside"),
        pytest.param("[a-]1.jpg", "-1.jpg", True, id="trailing-dash-literal"),
        pytest.param("[!a]1.jpg", "b1.jpg", True, id="negated-set-other"),
        pytest.param("[!a]1.jpg", "a1.jpg", False, id="negated-set-member"),
        pytest.param("[!-a]x.jpg", "Bx.jpg", True, id="negated-leading-dash-not-a-range"),
        pytest.param("[!-a]x.jpg", "-x.jpg", False, id="negated-leading-dash-member"),
        pytest.param("x[!a]y/*.jpg", "x/y/a.jpg", False, id="negated-set-never-matches-slash"),
        pytest.param("[^a].jpg", "^.jpg", True, id="caret-literal-member"),
        pytest.param("[^a].jpg", "b.jpg", False, id="caret-not-negation"),
        pytest.param("[]]x.jpg", "]x.jpg", True, id="leading-bracket-member"),
        pytest.param("a[\\]b.jpg", "a\\b.jpg", True, id="backslash-in-set"),
        pytest.param("a]b.jpg", "a]b.jpg", True, id="lone-close-bracket-literal"),
        pytest.param("*.JPG", "a.jpg", False, id="case-sensitive-name"),
        pytest.param("*.JPG", "a.JPG", True, id="case-exact-name"),
        pytest.param("2024*", "2024/a.jpg", False, id="name-pattern-ignores-folders"),
        pytest.param("2024/*.jpg", "2024/a.jpg", True, id="path-star"),
        pytest.param("2024/*.jpg", "2024/x/a.jpg", False, id="star-does-not-cross-slash"),
        pytest.param("2024/*.jpg", "old/2024/a.jpg", False, id="path-pattern-from-root"),
        pytest.param("2024/*.jpg", "2023/a.jpg", False, id="path-other-folder"),
        pytest.param("Thumbs/*", "thumbs/a.jpg", False, id="case-sensitive-path"),
        pytest.param("x?y/*.jpg", "x/y/a.jpg", False, id="question-does-not-match-slash"),
        pytest.param("x/a**b.jpg", "x/aQQb.jpg", True, id="inner-double-star-as-star"),
        pytest.param("x/a**b.jpg", "x/a/b.jpg", False, id="inner-double-star-no-slash"),
        pytest.param("**/thumbs/*.jpg", "thumbs/a.jpg", True, id="globstar-zero-folders"),
        pytest.param("**/thumbs/*.jpg", "x/thumbs/a.jpg", True, id="globstar-one-folder"),
        pytest.param("**/thumbs/*.jpg", "x/y/thumbs/a.jpg", True, id="globstar-two-folders"),
        pytest.param("**/thumbs/*.jpg", "x/thumbs/z/a.jpg", False, id="globstar-then-star"),
        pytest.param("**/thumbs/*.jpg", "xthumbs/a.jpg", False, id="globstar-whole-segments"),
        pytest.param("a/**/b.jpg", "a/b.jpg", True, id="middle-globstar-zero"),
        pytest.param("a/**/b.jpg", "a/x/y/b.jpg", True, id="middle-globstar-two"),
        pytest.param("a/**/b.jpg", "a/xb.jpg", False, id="middle-globstar-segments"),
        pytest.param("thumbs/**", "thumbs/a.jpg", True, id="trailing-globstar-file"),
        pytest.param("thumbs/**", "thumbs/x/y/a.jpg", True, id="trailing-globstar-deep"),
        pytest.param("thumbs/**", "thumbsX/a.jpg", False, id="trailing-globstar-segment"),
        pytest.param("thumbs/**", "thumbs/a\nb.jpg", True, id="trailing-globstar-newline"),
        pytest.param("thumbs/**", "x/thumbs/a.jpg", False, id="trailing-globstar-from-root"),
    ],
)
def test_glob_pattern_matches(pattern: str, rel_path: str, want: bool) -> None:
    """Each glob construct matches exactly the files PRD §7.3.3 describes."""
    assert _globs_exclude(pattern, rel_path) is want


@pytest.mark.parametrize(
    ("pattern", "rel_path", "want"),
    [
        pytest.param("/2024/*.jpg", "2024/a.jpg", True, id="anchored-path"),
        pytest.param("/2024/*.jpg", "yerar/2024/a.jpg", False, id="anchored-not-deeper"),
        pytest.param("/2024/*.jpg", "x/2024/Seoul/a.jpg", False, id="anchored-not-nested"),
        pytest.param("/2024/*.jpg", "2024/Seoul/a.jpg", False, id="anchored-star-no-slash"),
        pytest.param("/2024/*.jpg", "2024/a.png", False, id="anchored-other-extension"),
        pytest.param("/2024/*.jpg", "2023/a.jpg", False, id="anchored-other-folder"),
        pytest.param("/a.jpg", "a.jpg", True, id="anchored-name-at-root"),
        pytest.param("/a.jpg", "2024/a.jpg", False, id="anchored-name-is-a-path-pattern"),
        pytest.param("/a.jpg", "yerar/2024/a.jpg", False, id="anchored-name-not-deep"),
        pytest.param("/**", "a.jpg", True, id="anchored-globstar-root-file"),
        pytest.param("/**", "x/y/b.jpg", True, id="anchored-globstar-deep-file"),
        pytest.param("/2024/**", "2024/x/a.jpg", True, id="anchored-trailing-globstar"),
        pytest.param("/2024/**", "2023/a.jpg", False, id="anchored-trailing-globstar-other"),
        pytest.param("/2024/**", "x/2024/a.jpg", False, id="anchored-trailing-globstar-deeper"),
        pytest.param("//2024/*.jpg", "2024/a.jpg", False, id="two-slashes-strip-one"),
        pytest.param(
            "/" + SAJIN_NFC + "/*.jpg", SAJIN_NFD + "/a.jpg", True, id="anchored-hangul-nfd"
        ),
        pytest.param(
            "/" + SAJIN_NFC + "/*.jpg",
            "x/" + SAJIN_NFC + "/a.jpg",
            False,
            id="anchored-hangul-deep",
        ),
    ],
)
def test_leading_slash_anchors_the_pattern_at_the_source_root(
    pattern: str, rel_path: str, want: bool
) -> None:
    """One leading ``/`` means the owning Source root, gitignore-style (PRD §7.3.3).

    The pattern stays a path pattern, so ``/a.jpg`` is the root-level file only.
    """
    assert _globs_exclude(pattern, rel_path) is want


def test_anchored_pattern_keeps_its_text_and_is_not_reported() -> None:
    """``/2024/*.jpg`` and ``//x`` are valid; the compiled pattern is the text as written."""
    globs, invalid = compile_globs("/2024/*.jpg|//x")

    assert invalid == []
    assert [glob.pattern for glob in globs] == ["/2024/*.jpg", "//x"]
    assert [glob.on_path for glob in globs] == [True, True]


@pytest.mark.parametrize(
    ("pattern", "rel_path"),
    [
        pytest.param(SAJIN_NFC + "*", SAJIN_NFD + "1.jpg", id="nfc-pattern-nfd-name"),
        pytest.param(SAJIN_NFD + "*", SAJIN_NFC + "1.jpg", id="nfd-pattern-nfc-name"),
        pytest.param(SAJIN_NFC + "/*.jpg", SAJIN_NFD + "/a.jpg", id="nfc-pattern-nfd-folder"),
        pytest.param("?.jpg", SA_NFD + ".jpg", id="question-is-one-nfd-syllable"),
        pytest.param("[\uc0ac].jpg", SA_NFD + ".jpg", id="set-holds-nfd-syllable"),
    ],
)
def test_glob_hangul_matches_whatever_the_normal_form(pattern: str, rel_path: str) -> None:
    """Hangul names match across NFC and NFD, as disks report either (research R6)."""
    assert _globs_exclude(pattern, rel_path) is True


def test_glob_patterns_are_separated_by_bar() -> None:
    """Each ``|``-separated pattern applies on its own, the empty pieces adding nothing."""
    assert _globs_exclude("*.tmp||*.bak|", "a.bak") is True
    assert _globs_exclude("*.tmp||*.bak|", "a.tmp") is True
    assert _globs_exclude("*.tmp||*.bak|", "a.jpg") is False


def test_empty_pattern_text_excludes_nothing() -> None:
    """No patterns: nothing is excluded and nothing is reported."""
    assert compile_globs("")[1] == []
    assert _globs_exclude("", "a.jpg") is False


@pytest.mark.parametrize(
    ("rel_path", "want"),
    [
        pytest.param("folder.jpg", True, id="lower"),
        pytest.param("2024/Seoul/folder.jpg", True, id="in-subfolder"),
        pytest.param("Folder.jpg", True, id="title-case"),
        pytest.param("FOLDER.JPG", True, id="upper"),
        pytest.param("FOLDER.Jpg", True, id="upper-mixed-ext"),
        pytest.param("fOlder.jpg", True, id="other-case-mix"),
        pytest.param("folder.jpeg", False, id="jpeg"),
        pytest.param("myfolder.jpg", False, id="prefix"),
        pytest.param("folder.jpg.bak", False, id="suffix"),
    ],
)
def test_default_settings_exclude_the_folder_poster_in_any_case(rel_path: str, want: bool) -> None:
    """The shipped defaults (case ignored) skip ``folder.jpg`` in any case.

    User decision 2026-12-06: with case sensitivity on only ``folder.jpg`` itself is skipped.
    """
    case_sensitive = settings.exclude_case_sensitive()

    assert _globs_exclude(settings.exclude_file_globs(), rel_path, case_sensitive) is want


# The kept names guard the pattern shapes: ``thumb*`` would also skip ``thumbnail.jpg``, and
# ``*poster*`` would skip ``myposter.jpg``.
@pytest.mark.parametrize(
    ("rel_path", "want"),
    [
        pytest.param("landscape.png", True, id="landscape"),
        pytest.param("thumb.jpg", True, id="thumb"),
        pytest.param("poster.jpg", True, id="poster"),
        pytest.param("poster-x.jpg", True, id="poster-suffix"),
        pytest.param("FanArt1.jpg", True, id="fanart-mixed-case-number"),
        pytest.param("여행/서울/Thumb.PNG", True, id="below-hangul-folders"),
        pytest.param("landscape1.jpg", False, id="landscape-suffix"),
        pytest.param("clip-thumb.jpg", True, id="file-thumbnail"),
        pytest.param("2024/여행-Thumb.PNG", True, id="file-thumbnail-hangul-other-case"),
        pytest.param("my-thumbs.jpg", False, id="thumbs-suffix"),
        pytest.param("thumbnail.jpg", False, id="longer-word"),
        pytest.param("myposter.jpg", False, id="poster-inside-name"),
        pytest.param("myfanart.jpg", False, id="fanart-inside-name"),
        pytest.param("poster/a.jpg", False, id="folder-name-only"),
        pytest.param("a.jpg", False, id="ordinary-picture"),
    ],
)
def test_default_settings_exclude_media_center_artwork(rel_path: str, want: bool) -> None:
    """The shipped defaults skip media-center artwork files and keep similarly named pictures.

    User decision 2026-12-24; the thumbnails of single files 2026-12-26 (T279).
    """
    case_sensitive = settings.exclude_case_sensitive()

    assert _globs_exclude(settings.exclude_file_globs(), rel_path, case_sensitive) is want


def test_invalid_pattern_is_reported_and_others_still_apply() -> None:
    """An unclosed ``[abc`` is reported; ``*.tmp`` after it still excludes."""
    globs, invalid = compile_globs("[abc|*.tmp")

    assert invalid == ["[abc"]
    assert is_excluded("a.tmp", "a.tmp", ROOT + "/a.tmp", globs, NO_KEYS, NO_FOLDERS) is True
    assert is_excluded("[abc", "[abc", ROOT + "/[abc", globs, NO_KEYS, NO_FOLDERS) is False
    assert is_excluded("a.jpg", "a.jpg", ROOT + "/a.jpg", globs, NO_KEYS, NO_FOLDERS) is False


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param("[abc", id="unclosed"),
        pytest.param("x/[ab/*.jpg", id="unclosed-in-path"),
        pytest.param("[]", id="empty-set-is-unclosed"),
        pytest.param("[!]", id="empty-negated-set-is-unclosed"),
        pytest.param("[z-a].jpg", id="reversed-range"),
        pytest.param("a[/]b.jpg", id="slash-in-set"),
    ],
)
def test_invalid_pattern_is_reported(pattern: str) -> None:
    """Patterns that are not valid glob syntax are reported as they were written."""
    assert compile_globs(pattern + "|*.tmp")[1] == [pattern]


def test_invalid_patterns_are_reported_in_order() -> None:
    """Every invalid pattern is reported, in the order the user wrote them."""
    assert compile_globs("x[!|*.tmp|[abc")[1] == ["x[!", "[abc"]


@pytest.mark.parametrize(
    ("file_key", "want"),
    [
        pytest.param("/m/P/a.jpg", True, id="the-file"),
        pytest.param("/m/P/a.jpeg", False, id="other-extension"),
        pytest.param("/m/Q/a.jpg", False, id="same-name-elsewhere"),
        pytest.param("/m/P/a.jpg/b.jpg", True, id="below-a-folder-named-like-it"),
    ],
)
def test_exclusion_path_of_a_file(file_key: str, want: bool) -> None:
    """A file exclusion path excludes that identity key only, not the same name elsewhere."""
    assert _keys_exclude(file_key, frozenset({"/m/P/a.jpg"})) is want


@pytest.mark.parametrize(
    ("file_key", "want"),
    [
        pytest.param("/m/P/2024/a.jpg", True, id="child"),
        pytest.param("/m/P/2024/x/y/b.jpg", True, id="deep-descendant"),
        pytest.param("/m/P/20245/a.jpg", False, id="longer-sibling-folder"),
        pytest.param("/m/P/2024.jpg", False, id="sibling-file-with-prefix"),
        pytest.param("/m/P/a.jpg", False, id="parent-folder-file"),
    ],
)
def test_exclusion_path_of_a_folder_covers_everything_below(file_key: str, want: bool) -> None:
    """A folder exclusion path excludes all files below it, comparing whole segments."""
    assert _keys_exclude(file_key, frozenset({"/m/P/2024"})) is want


@pytest.mark.parametrize(
    ("exclusion", "file_key", "want"),
    [
        pytest.param("/m/P/[x]*", "/m/P/x1.jpg", False, id="star-and-set-not-a-pattern"),
        pytest.param("/m/P/[x]*", "/m/P/[x]*/a.jpg", True, id="star-and-set-literal-folder"),
        pytest.param("/m/P/a?.jpg", "/m/P/ab.jpg", False, id="question-not-a-pattern"),
        pytest.param("/m/P/a?.jpg", "/m/P/a?.jpg", True, id="question-literal"),
        pytest.param("/m/P/a.jpg", "/m/P/aXjpg", False, id="dot-literal"),
        pytest.param("/m/Photos", "/m/photos/a.jpg", False, id="path-case-kept"),
        pytest.param("/m/" + SAJIN_NFC, "/m/" + SAJIN_NFC + "/a.jpg", True, id="hangul-folder"),
    ],
)
def test_exclusion_path_is_exact(exclusion: str, file_key: str, want: bool) -> None:
    """Exclusion paths are plain identity keys: no wildcard, no case folding."""
    assert _keys_exclude(file_key, frozenset({exclusion})) is want


@pytest.mark.parametrize(
    ("stored_from", "seen_as"),
    [
        pytest.param(
            "/m/" + SAJIN_NFD + "/", "/m/" + SAJIN_NFC + "/a.jpg", id="nfd-and-trailing-slash"
        ),
        pytest.param(
            "SMB://user:pw@NAS/Share/" + SAJIN_NFC,
            "smb://nas/Share/" + SAJIN_NFD + "/a.jpg",
            id="scheme-host-case-credentials-nfd",
        ),
    ],
)
def test_exclusion_path_matches_across_notations(stored_from: str, seen_as: str) -> None:
    """An exclusion stored from one notation excludes the file seen in another (research R6)."""
    assert _keys_exclude(identity_key(seen_as), frozenset({identity_key(stored_from)})) is True


def test_no_exclusion_paths_exclude_nothing() -> None:
    """With neither patterns nor exclusion paths, a file is kept."""
    assert _keys_exclude("/m/P/a.jpg", NO_KEYS) is False


def test_exclusion_path_and_globs_each_exclude_on_their_own() -> None:
    """A file is excluded when a pattern or an exclusion path says so, kept when neither does."""
    globs, _ = compile_globs("*.tmp")
    keys = frozenset({"/m/P/old"})

    assert is_excluded("a.tmp", "a.tmp", "/m/P/a.tmp", globs, keys, NO_FOLDERS) is True
    assert is_excluded("old/a.jpg", "a.jpg", "/m/P/old/a.jpg", globs, keys, NO_FOLDERS) is True
    assert is_excluded("a.jpg", "a.jpg", "/m/P/a.jpg", globs, keys, NO_FOLDERS) is False


def test_hangul_nfd_disk_names_match_an_nfc_exclusion_path() -> None:
    """The disk notation (NFD) of the path and name does not stop the key comparison."""
    globs, _ = compile_globs("*.tmp")
    rel_path = SAJIN_NFD + "/a.jpg"
    key = "/m/P/" + SAJIN_NFC + "/a.jpg"

    excluded = is_excluded(
        rel_path, "a.jpg", key, globs, frozenset({"/m/P/" + SAJIN_NFC}), NO_FOLDERS
    )
    assert excluded is True


# --- Path (glob): folders (PRD §7.3.3, user decision 2026-11-17) --------------------------------


def _folders_exclude(text: str, rel_path: str, case_sensitive: bool = True) -> bool:
    """Compile valid path patterns and test a file below :data:`ROOT` against them only.

    Args:
        text: ``|``-separated ``exclude_path_globs`` patterns; none may be reported invalid.
        rel_path: The file path relative to the owning Source root, as read from disk.
        case_sensitive: Whether the patterns tell upper and lower case apart.

    Returns:
        Whether the patterns exclude the file.
    """
    folder_globs, invalid = compile_path_globs(text, case_sensitive=case_sensitive)
    assert invalid == []
    file_name = rel_path.rsplit("/", 1)[-1]
    key = unicodedata.normalize("NFC", f"{ROOT}/{rel_path}")
    return is_excluded(rel_path, file_name, key, [], NO_KEYS, folder_globs)


@pytest.mark.parametrize(
    ("pattern", "rel_path", "want"),
    [
        pytest.param("raw", "raw/a.jpg", True, id="name-at-depth-1"),
        pytest.param("raw", "2024/raw/a.jpg", True, id="name-at-depth-2"),
        pytest.param("raw", "x/y/raw/a.jpg", True, id="name-at-depth-3"),
        pytest.param("raw", "raw/x/y/a.jpg", True, id="whole-subtree-below"),
        pytest.param("raw", "2024/a.jpg", False, id="other-folder"),
        pytest.param("raw", "rawx/a.jpg", False, id="whole-name-must-match"),
        pytest.param("raw", "xraw/a.jpg", False, id="whole-name-no-suffix-match"),
        pytest.param("raw", "x/raw", False, id="file-named-like-the-pattern"),
        pytest.param("a.jpg", "x/a.jpg", False, id="name-pattern-not-the-file-name"),
        pytest.param("2024", "2024/raw/a.jpg", True, id="outer-ancestor-matches"),
        pytest.param("*", "a.jpg", False, id="root-file-has-no-folder"),
        pytest.param("*", "x/a.jpg", True, id="star-any-folder"),
        pytest.param("r?w", "raw/a.jpg", True, id="question-one-char"),
        pytest.param("r?w", "rw/a.jpg", False, id="question-not-zero"),
        pytest.param("[rR]aw", "Raw/a.jpg", True, id="set-member"),
        pytest.param("[rR]aw", "RAW/a.jpg", False, id="set-non-member"),
        pytest.param("[!r]aw", "law/a.jpg", True, id="negated-set-other"),
        pytest.param("[!r]aw", "raw/a.jpg", False, id="negated-set-member"),
        pytest.param("Raw", "raw/a.jpg", False, id="case-sensitive-name"),
        pytest.param("RAW", "RAW/a.jpg", True, id="case-exact-name"),
        pytest.param("2024/raw", "2024/raw/a.jpg", True, id="path-pattern"),
        pytest.param("2024/raw", "2024/raw/x/a.jpg", True, id="path-pattern-subtree"),
        pytest.param("2024/raw", "old/2024/raw/a.jpg", False, id="path-pattern-from-root"),
        pytest.param("2024/raw", "2024/rawx/a.jpg", False, id="path-pattern-whole-segment"),
        pytest.param("2024/raw", "2024/a.jpg", False, id="path-pattern-parent-folder"),
        pytest.param("2024/raw", "2024/raw", False, id="path-pattern-not-the-file-path"),
        pytest.param("2024/Raw", "2024/raw/a.jpg", False, id="case-sensitive-path"),
        pytest.param("2024/*", "2024/x/a.jpg", True, id="path-star"),
        pytest.param("2024/*", "2024/x/y/a.jpg", True, id="path-star-ancestor"),
        pytest.param("2024/*", "2024/a.jpg", False, id="path-star-not-the-parent"),
        pytest.param("a*/x", "a/b/x/f.jpg", False, id="star-does-not-cross-slash"),
        pytest.param("a?b/x", "a/b/x/f.jpg", False, id="question-does-not-match-slash"),
        pytest.param("a/**", "a/b/x.jpg", True, id="trailing-globstar-child-folder"),
        pytest.param("a/**", "a/b/c/x.jpg", True, id="trailing-globstar-deep-folder"),
        pytest.param("a/**", "a/x.jpg", False, id="trailing-globstar-not-the-folder"),
        pytest.param("**/raw", "raw/x.jpg", True, id="leading-globstar-top-level"),
        pytest.param("**/raw", "a/b/raw/x.jpg", True, id="leading-globstar-deep"),
        pytest.param("**/raw", "araw/x.jpg", False, id="leading-globstar-whole-segment"),
        pytest.param("a/**/raw", "a/raw/x.jpg", True, id="middle-globstar-zero"),
        pytest.param("a/**/raw", "a/b/c/raw/x.jpg", True, id="middle-globstar-two"),
    ],
)
def test_path_glob_matches_folders(pattern: str, rel_path: str, want: bool) -> None:
    """A path pattern matches a folder name (no ``/``) or a whole folder path (with ``/``)."""
    assert _folders_exclude(pattern, rel_path) is want


@pytest.mark.parametrize(
    ("pattern", "rel_path", "want"),
    [
        pytest.param("/2024", "2024/a.jpg", True, id="anchored-top-folder"),
        pytest.param("/2024", "2024/x/a.jpg", True, id="anchored-top-folder-subtree"),
        pytest.param("/2024", "x/2024/a.jpg", False, id="anchored-is-a-path-pattern"),
        pytest.param("/2024/raw", "2024/raw/a.jpg", True, id="anchored-path"),
        pytest.param("/2024/raw", "x/2024/raw/a.jpg", False, id="anchored-path-not-deeper"),
        pytest.param("/*", "x/y/a.jpg", True, id="anchored-star-top-folder"),
        pytest.param("/**", "x/a.jpg", True, id="anchored-globstar-any-folder"),
        pytest.param("/**", "a.jpg", False, id="anchored-globstar-not-the-root"),
        pytest.param("//2024", "2024/a.jpg", False, id="two-slashes-strip-one"),
    ],
)
def test_path_glob_leading_slash_anchors_at_the_source_root(
    pattern: str, rel_path: str, want: bool
) -> None:
    """One leading ``/`` is the owning Source root; the pattern stays a path pattern."""
    assert _folders_exclude(pattern, rel_path) is want


@pytest.mark.parametrize(
    ("pattern", "rel_path", "want"),
    [
        pytest.param("raw/", "raw/a.jpg", True, id="name-top-level"),
        pytest.param("raw/", "x/raw/a.jpg", True, id="still-a-name-pattern"),
        pytest.param("raw/", "x/rawx/a.jpg", False, id="still-whole-name"),
        pytest.param("2024/raw/", "2024/raw/a.jpg", True, id="path"),
        pytest.param("2024/raw/", "x/2024/raw/a.jpg", False, id="path-from-root"),
        pytest.param("/2024/raw/", "2024/raw/a.jpg", True, id="anchored-path"),
        pytest.param("/2024/raw/", "x/2024/raw/a.jpg", False, id="anchored-path-not-deeper"),
        pytest.param("/2024/", "2024/a.jpg", True, id="anchored-top-folder"),
        pytest.param("/2024/", "x/2024/a.jpg", False, id="anchored-top-folder-not-deeper"),
        pytest.param("raw//", "raw/a.jpg", False, id="double-slash-only-one-dropped"),
        pytest.param("raw//", "x/raw/a.jpg", False, id="double-slash-matches-no-folder"),
    ],
)
def test_path_glob_trailing_slash_is_dropped_once(pattern: str, rel_path: str, want: bool) -> None:
    """``raw/`` is ``raw`` and ``/2024/raw/`` is ``/2024/raw``; ``raw//`` matches no folder."""
    assert _folders_exclude(pattern, rel_path) is want


@pytest.mark.parametrize(
    ("pattern", "rel_path"),
    [
        pytest.param(SAJIN_NFC, SAJIN_NFD + "/a.jpg", id="nfc-pattern-nfd-folder"),
        pytest.param(SAJIN_NFD, SAJIN_NFC + "/a.jpg", id="nfd-pattern-nfc-folder"),
        pytest.param("/" + SAJIN_NFC + "/raw", SAJIN_NFD + "/raw/a.jpg", id="nfc-anchored-path"),
        pytest.param("?", SA_NFD + "/a.jpg", id="question-is-one-nfd-syllable"),
        pytest.param("写真", "x/写真/a.jpg", id="cjk-name"),
        pytest.param("写真/旅", "写真/旅/a.jpg", id="cjk-path"),
    ],
)
def test_path_glob_cjk_matches_whatever_the_normal_form(pattern: str, rel_path: str) -> None:
    """Folder names in CJK match across NFC and NFD, as disks report either (research R6)."""
    assert _folders_exclude(pattern, rel_path) is True


# The kept names guard the pattern shapes: ``*thumb*`` would also skip ``mythumbs``, and a path
# pattern must never match a file name.
@pytest.mark.parametrize(
    ("rel_path", "want"),
    [
        pytest.param("thumb/a.jpg", True, id="exact-name"),
        pytest.param("Thumbs/a.jpg", True, id="case-ignored"),
        pytest.param("2024/thumbnails/x/b.jpg", True, id="nested-with-subfolder"),
        pytest.param(".thumbnails/a.jpg", True, id="hidden"),
        pytest.param("여행/서울/.Thumbs/사진.jpg", True, id="hidden-below-hangul-folders"),
        pytest.param("thumb_a.jpg", False, id="file-at-root"),
        pytest.param("2024/thumb_a.jpg", False, id="file-in-ordinary-folder"),
        pytest.param("mythumbs/a.jpg", False, id="thumb-inside-name"),
        pytest.param("2024/a.jpg", False, id="ordinary-folder"),
    ],
)
def test_default_settings_exclude_thumbnail_folders(rel_path: str, want: bool) -> None:
    """The shipped path patterns skip thumbnail folders at any depth and keep other folders.

    User decision 2026-12-24.
    """
    case_sensitive = settings.exclude_case_sensitive()

    assert _folders_exclude(settings.exclude_path_globs(), rel_path, case_sensitive) is want


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty-setting"),
        pytest.param("/", id="single-slash"),
        pytest.param("|", id="empty-pieces"),
        pytest.param("/|/", id="slashes-between-bars"),
    ],
)
def test_path_glob_empty_after_the_drop_excludes_nothing_and_is_not_reported(text: str) -> None:
    """A pattern that is empty once its trailing ``/`` is dropped is skipped silently."""
    assert _folders_exclude(text, "x/a.jpg") is False
    assert _folders_exclude(text, "x/y/a.jpg") is False


def test_path_glob_patterns_are_separated_by_bar() -> None:
    """Each ``|``-separated path pattern applies on its own."""
    assert _folders_exclude("raw||tmp/", "x/tmp/a.jpg") is True
    assert _folders_exclude("raw||tmp/", "raw/a.jpg") is True
    assert _folders_exclude("raw||tmp/", "x/a.jpg") is False


@pytest.mark.parametrize(
    ("text", "want"),
    [
        pytest.param("raw[|x", ["raw["], id="unclosed"),
        pytest.param("raw[/|x", ["raw[/"], id="unclosed-reported-as-written"),
        pytest.param("a/[z-a]|x|b[", ["a/[z-a]", "b["], id="several-in-order"),
    ],
)
def test_invalid_path_glob_is_reported_as_written(text: str, want: list[str]) -> None:
    """Invalid path patterns are reported with their text as written, trailing ``/`` kept."""
    assert compile_path_globs(text)[1] == want


def test_invalid_path_glob_is_ignored_and_the_others_still_apply() -> None:
    """``raw[`` is left out; ``x`` after it still excludes the folder ``x``."""
    folder_globs, _ = compile_path_globs("raw[|x")

    assert is_excluded("x/a.jpg", "a.jpg", ROOT + "/x/a.jpg", [], NO_KEYS, folder_globs) is True
    assert is_excluded("raw[/a.jpg", "a.jpg", ROOT + "/raw[/a.jpg", [], NO_KEYS, folder_globs) is (
        False
    )


def test_file_and_path_globs_are_independent() -> None:
    """A file pattern never matches a folder and a path pattern never matches a file name."""
    file_globs, _ = compile_globs("raw")
    folder_globs, _ = compile_path_globs("a.jpg")

    assert is_excluded("raw/a.jpg", "a.jpg", ROOT + "/raw/a.jpg", file_globs, NO_KEYS, []) is False
    assert is_excluded("raw/a.jpg", "a.jpg", ROOT + "/raw/a.jpg", [], NO_KEYS, folder_globs) is (
        False
    )


def test_file_globs_path_globs_and_exclusion_paths_each_exclude_on_their_own() -> None:
    """A file is excluded when any one of the three rules says so, kept when none does."""
    file_globs, _ = compile_globs("*.tmp")
    folder_globs, _ = compile_path_globs("raw")
    keys = frozenset({"/m/P/old"})

    def excluded(rel_path: str) -> bool:
        """Apply all three rules to a file below ``/m/P``.

        Args:
            rel_path: The path below ``/m/P``.

        Returns:
            Whether the file is excluded.
        """
        name = rel_path.rsplit("/", 1)[-1]
        return is_excluded(rel_path, name, "/m/P/" + rel_path, file_globs, keys, folder_globs)

    assert excluded("a.tmp") is True
    assert excluded("raw/a.jpg") is True
    assert excluded("old/a.jpg") is True
    assert excluded("x/a.jpg") is False


# --- Case sensitivity (exclude_case_sensitive, user decision 2026-12-06) ------------------------

A_UMLAUT_NFD = "a\u0308"  # "ä" as "a" and a combining diaeresis


@pytest.mark.parametrize(
    ("pattern", "rel_path", "want_sensitive", "want_ignoring_case"),
    [
        pytest.param("folder.jpg", "folder.jpg", True, True, id="same-case"),
        pytest.param("folder.jpg", "Folder.jpg", False, True, id="title-case"),
        pytest.param("folder.jpg", "FOLDER.JPG", False, True, id="upper"),
        pytest.param("FOLDER.JPG", "x/folder.jpg", False, True, id="upper-pattern-at-depth"),
        pytest.param("folder.jpg", "folder.jpeg", False, False, id="only-case-is-ignored"),
        pytest.param("*.JPG", "a.jpg", False, True, id="star-name"),
        pytest.param("2024/*.jpg", "2024/a.JPG", False, True, id="path-pattern-name"),
        pytest.param("Thumbs/*", "thumbs/a.jpg", False, True, id="path-pattern-folder"),
        pytest.param("2024/*.jpg", "2024/x/A.JPG", False, False, id="star-still-no-slash"),
        pytest.param("/Trip/a.jpg", "trip/A.jpg", False, True, id="anchored"),
        pytest.param("/Trip/a.jpg", "x/trip/a.jpg", False, False, id="anchored-still-root"),
        pytest.param("a/**/B.jpg", "A/x/y/b.JPG", False, True, id="middle-globstar"),
        pytest.param("thumbs/**", "THUMBS/x/a.jpg", False, True, id="trailing-globstar"),
        pytest.param("[a-c]1.jpg", "B1.jpg", False, True, id="range"),
        pytest.param("[A-C]1.jpg", "b1.jpg", False, True, id="upper-range"),
        pytest.param("[a-c]1.jpg", "D1.jpg", False, False, id="range-outside"),
        pytest.param("[!a-c]1.jpg", "B1.jpg", True, False, id="negated-range"),
        pytest.param("\u00c4*.jpg", "\u00e41.jpg", False, True, id="non-ascii"),
        pytest.param("\u00c4*.jpg", A_UMLAUT_NFD + "1.jpg", False, True, id="non-ascii-nfd-name"),
        pytest.param(A_UMLAUT_NFD.upper() + "*.jpg", "\u00e41.jpg", False, True, id="nfd-pattern"),
        pytest.param(SAJIN_NFC + "*.jpg", SAJIN_NFD + "1.JPG", False, True, id="hangul-nfd"),
    ],
)
@pytest.mark.parametrize("case_sensitive", [True, False])
def test_file_glob_case_follows_the_setting(
    pattern: str,
    rel_path: str,
    want_sensitive: bool,
    want_ignoring_case: bool,
    case_sensitive: bool,
) -> None:
    """With case sensitivity off a file pattern ignores case only; NFC and NFD still match."""
    want = want_sensitive if case_sensitive else want_ignoring_case

    assert _globs_exclude(pattern, rel_path, case_sensitive) is want


@pytest.mark.parametrize(
    ("pattern", "rel_path", "want_sensitive", "want_ignoring_case"),
    [
        pytest.param("raw", "raw/a.jpg", True, True, id="same-case"),
        pytest.param("raw", "RAW/a.jpg", False, True, id="upper-folder"),
        pytest.param("Raw", "x/raw/a.jpg", False, True, id="title-pattern-at-depth"),
        pytest.param("raw", "RAWx/a.jpg", False, False, id="only-case-is-ignored"),
        pytest.param("raw", "x/RAW", False, False, id="still-not-a-file"),
        pytest.param("2024/raw", "2024/RAW/a.jpg", False, True, id="path"),
        pytest.param("/2024/Raw/", "2024/raw/x/a.jpg", False, True, id="anchored-trailing-slash"),
        pytest.param("/2024/Raw/", "x/2024/raw/a.jpg", False, False, id="anchored-still-root"),
        pytest.param("raw/**", "RAW/b/x.jpg", False, True, id="trailing-globstar"),
        pytest.param("raw/**", "RAW/x.jpg", False, False, id="trailing-globstar-not-the-folder"),
        pytest.param("**/Raw", "a/b/raw/x.jpg", False, True, id="leading-globstar"),
        pytest.param("[r-t]aw", "Saw/a.jpg", False, True, id="range"),
        pytest.param("[!r-t]aw", "Saw/a.jpg", True, False, id="negated-range"),
        pytest.param("\u00c4", A_UMLAUT_NFD + "/a.jpg", False, True, id="non-ascii-nfd-folder"),
        pytest.param(
            "Fotos/\u00c4*", "fotos/" + A_UMLAUT_NFD + "x/1.jpg", False, True, id="nfd-path"
        ),
        pytest.param("写真/Trip", "写真/trip/a.jpg", False, True, id="cjk-path"),
    ],
)
@pytest.mark.parametrize("case_sensitive", [True, False])
def test_path_glob_case_follows_the_setting(
    pattern: str,
    rel_path: str,
    want_sensitive: bool,
    want_ignoring_case: bool,
    case_sensitive: bool,
) -> None:
    """With case sensitivity off a path pattern ignores case only; NFC and NFD still match."""
    want = want_sensitive if case_sensitive else want_ignoring_case

    assert _folders_exclude(pattern, rel_path, case_sensitive) is want


def test_globs_are_case_sensitive_when_not_told_otherwise() -> None:
    """Without the flag both compile functions keep case, as they did before the setting."""
    file_globs, _ = compile_globs("folder.jpg")
    folder_globs, _ = compile_path_globs("raw")

    assert is_excluded(
        "Folder.jpg", "Folder.jpg", ROOT + "/Folder.jpg", file_globs, NO_KEYS, []
    ) is (False)
    assert (
        is_excluded("RAW/a.jpg", "a.jpg", ROOT + "/RAW/a.jpg", [], NO_KEYS, folder_globs) is False
    )


@pytest.mark.parametrize("case_sensitive", [True, False])
def test_invalid_file_globs_are_reported_the_same_in_both_modes(case_sensitive: bool) -> None:
    """Ignoring case neither rescues nor breaks a pattern: ``[a-Z]`` stays a reversed range."""
    text = "[abc|*.tmp|[z-a].jpg|[a-Z].jpg|a[/]b.jpg|[Z-a].jpg"

    globs, invalid = compile_globs(text, case_sensitive=case_sensitive)

    assert invalid == ["[abc", "[z-a].jpg", "[a-Z].jpg", "a[/]b.jpg"]
    assert [glob.pattern for glob in globs] == ["*.tmp", "[Z-a].jpg"]


@pytest.mark.parametrize("case_sensitive", [True, False])
def test_invalid_path_globs_are_reported_the_same_in_both_modes(case_sensitive: bool) -> None:
    """Invalid path patterns are reported as written, trailing ``/`` kept, in either case mode."""
    globs, invalid = compile_path_globs("raw[/|x|a/[z-a]|B[a-Z]/", case_sensitive=case_sensitive)

    assert invalid == ["raw[/", "a/[z-a]", "B[a-Z]/"]
    assert [glob.pattern for glob in globs] == ["x"]


def test_ignoring_case_leaves_exclusion_paths_exact() -> None:
    """Exclusion paths are identity keys compared exactly, whatever the glob case setting."""
    globs, _ = compile_globs("", case_sensitive=False)
    folder_globs, _ = compile_path_globs("", case_sensitive=False)
    keys = frozenset({ROOT + "/old"})

    assert (
        is_excluded("OLD/a.jpg", "a.jpg", ROOT + "/OLD/a.jpg", globs, keys, folder_globs) is False
    )
    assert is_excluded("old/a.jpg", "a.jpg", ROOT + "/old/a.jpg", globs, keys, folder_globs) is True
