"""Tests for path identity keys, containment, folder levels and access paths (tasks T015).

Rules come from research R6 (identity key normalisation, segment containment, access path join),
PRD §4.1 (every containing Source), §4.3 (folder levels), §9.2 and spec FR-057 (a URL-shaped path
other than ``special://`` is a network path) and data-model §3 ``picture`` (folder range condition
on ``identity_key``). Every expected value is a hand-written literal.
"""

from __future__ import annotations

import unicodedata
from typing import Iterator, Optional, Sequence, Tuple

import pytest
from picturelib.domain import paths
from picturelib.domain.albums import Folder, Member, Picture, expand
from picturelib.domain.paths import (
    access_path,
    containing_roots,
    folder_levels,
    folder_range,
    identity_key,
    is_network,
    is_under,
    path_sort_key,
    relative_path,
    strip_credentials,
    tail_segments,
)

SAJIN_NFC = "\uc0ac\uc9c4"  # "사진" (photo) as two precomposed Hangul syllables
SAJIN_NFD = "\u1109\u1161\u110c\u1175\u11ab"  # the same word as conjoining jamo


def test_hangul_fixture_forms_differ_but_normalise_to_each_other() -> None:
    """Guard the fixtures: the NFD form really is a different string with the same NFC form."""
    assert SAJIN_NFD != SAJIN_NFC
    assert unicodedata.normalize("NFC", SAJIN_NFD) == SAJIN_NFC


@pytest.mark.parametrize(
    ("path", "want"),
    [
        pytest.param("/media/" + SAJIN_NFD + "/a.jpg", "/media/" + SAJIN_NFC + "/a.jpg", id="nfd"),
        pytest.param("/media/" + SAJIN_NFC + "/a.jpg", "/media/" + SAJIN_NFC + "/a.jpg", id="nfc"),
        pytest.param("SMB://NAS/Photos/a.jpg", "smb://nas/Photos/a.jpg", id="scheme-host-lower"),
        pytest.param("smb://NAS:445/Photos", "smb://nas:445/Photos", id="port-kept"),
        pytest.param("smb://user:pass@NAS/Photos/", "smb://nas/Photos", id="user-pass"),
        pytest.param("smb://user@nas/Photos", "smb://nas/Photos", id="user-only"),
        pytest.param("smb://user:p@ss@nas/Photos", "smb://nas/Photos", id="raw-at-in-password"),
        pytest.param("nfs://u:p%40w@Server:2049/x/", "nfs://server:2049/x", id="cred-and-port"),
        pytest.param("/media/Photos/", "/media/Photos", id="trailing-slash"),
        pytest.param("smb://nas/Photos///", "smb://nas/Photos", id="trailing-slashes"),
        pytest.param("c:\\a\\b", "C:/a/b", id="windows-drive"),
        pytest.param("c:\\a\\b\\", "C:/a/b", id="windows-trailing"),
        pytest.param("D:/Pics/x.jpg", "D:/Pics/x.jpg", id="windows-forward-slash"),
        pytest.param("/home/u/a\\b.jpg", "/home/u/a\\b.jpg", id="posix-backslash-is-a-char"),
        pytest.param(
            "smb://nas/My%20Photos/a%2Fb.jpg", "smb://nas/My%20Photos/a%2Fb.jpg", id="pct"
        ),
        pytest.param("smb://nas/My Photos/a.jpg", "smb://nas/My Photos/a.jpg", id="no-pct-added"),
        pytest.param("/Media/PHOTOS/Img.JPG", "/Media/PHOTOS/Img.JPG", id="path-case-kept"),
        pytest.param("smb://nas/Share/IMG.JPG", "smb://nas/Share/IMG.JPG", id="url-path-case"),
    ],
)
def test_identity_key_normalises(path: str, want: str) -> None:
    """The identity key follows research R6 step by step.

    Args:
        path: Path as Kodi or the disk reports it.
        want: Hand-derived identity key.
    """
    assert identity_key(path) == want


@pytest.mark.parametrize(
    ("path", "want"),
    [
        pytest.param("/media//Photos/a.jpg", "/media/Photos/a.jpg", id="inner"),
        pytest.param("/media///Photos////a.jpg", "/media/Photos/a.jpg", id="runs"),
        pytest.param("/media/Photos//", "/media/Photos", id="trailing"),
        pytest.param("//media/Photos", "/media/Photos", id="leading-on-a-plain-path"),
        pytest.param("/media/" + SAJIN_NFD + "//a.jpg", "/media/" + SAJIN_NFC + "/a.jpg", id="cjk"),
        pytest.param("smb://nas//Photos//a.jpg", "smb://nas/Photos/a.jpg", id="smb-after-host"),
        pytest.param("SMB://u:p@NAS/Photos//a.jpg", "smb://nas/Photos/a.jpg", id="smb-credentials"),
        pytest.param("smb://nas/Photos/a.jpg", "smb://nas/Photos/a.jpg", id="scheme-slashes-kept"),
        pytest.param("nfs://server:2049//x//y", "nfs://server:2049/x/y", id="nfs-port"),
        pytest.param("special://profile//pics", "special://profile/pics", id="special"),
        pytest.param("file:///home/u//a.jpg", "file:///home/u/a.jpg", id="empty-authority"),
        pytest.param("c:\\a\\\\b\\", "C:/a/b", id="windows-backslashes"),
        pytest.param("C:/a//b", "C:/a/b", id="windows-forward-slashes"),
        pytest.param("\\\\server\\share\\a", "\\\\server\\share\\a", id="unc-is-not-rewritten"),
    ],
)
def test_identity_key_collapses_doubled_separators_but_not_the_schemes(
    path: str, want: str
) -> None:
    """A run of ``/`` in the path part is one separator; the URL's own ``//`` stays (T226).

    Args:
        path: Path as Kodi or a user gives it.
        want: Hand-derived identity key.
    """
    assert identity_key(path) == want


@pytest.mark.parametrize(
    ("path", "want"),
    [
        pytest.param("smb://nas/photos/", True, id="smb"),
        pytest.param("smb://user:pw@nas/photos/", True, id="smb-credentials"),
        pytest.param("nfs://server/export/", True, id="nfs"),
        pytest.param("sftp://host/pics/", True, id="sftp"),
        pytest.param("http://host/pics/", True, id="http"),
        pytest.param("https://host/pics/", True, id="https"),
        pytest.param("ftp://host/pics/", True, id="ftp"),
        pytest.param("davs://host/pics/", True, id="davs"),
        pytest.param("SMB://NAS/Photos/", True, id="upper-case-scheme"),
        pytest.param("smb://nas/" + SAJIN_NFC + "/", True, id="smb-cjk"),
        pytest.param("special://profile/pics/", False, id="special"),
        pytest.param("SPECIAL://profile/pics/", False, id="upper-case-special"),
        pytest.param("/home/u/pics", False, id="posix"),
        pytest.param("/home/u/" + SAJIN_NFC + "/", False, id="posix-cjk"),
        pytest.param("C:\\pics", False, id="windows-drive"),
        pytest.param("C:/pics", False, id="windows-forward-slash"),
        pytest.param("\\\\server\\share", False, id="unc-is-a-plain-path"),
        pytest.param("/media/smb://x", False, id="scheme-text-inside-a-plain-path"),
        pytest.param("", False, id="empty"),
    ],
)
def test_is_network_tells_url_shaped_paths_from_local_ones(path: str, want: bool) -> None:
    """A ``<scheme>://`` path is network unless the scheme is ``special``, in any case.

    Args:
        path: A Source path as Kodi defines it.
        want: Hand-derived answer.
    """
    assert is_network(path) is want


@pytest.mark.parametrize(
    ("path", "want"),
    [
        pytest.param("smb://User:Pass@NAS/Photos/a.jpg", "smb://NAS/Photos/a.jpg", id="user-pass"),
        pytest.param("smb://user@nas/Photos/", "smb://nas/Photos/", id="user-only"),
        pytest.param("smb://u:p%40ss@nas/a.jpg", "smb://nas/a.jpg", id="percent-encoded"),
        pytest.param("smb://nas/a@b.jpg", "smb://nas/a@b.jpg", id="at-sign-in-file-name"),
        pytest.param("/media/a@b/c.jpg", "/media/a@b/c.jpg", id="local-path"),
        pytest.param("C:\\a@b\\c.jpg", "C:\\a@b\\c.jpg", id="windows-path"),
    ],
)
def test_strip_credentials_removes_only_userinfo(path: str, want: str) -> None:
    """Only the URL user info goes; case, separators and ``@`` elsewhere stay as they were.

    Args:
        path: Path that may carry credentials.
        want: Hand-derived path without credentials.
    """
    assert strip_credentials(path) == want


@pytest.mark.parametrize(
    ("root", "path", "want"),
    [
        pytest.param("/Photos", "/Photos/a.jpg", True, id="child"),
        pytest.param("/Photos", "/Photos/2024/Seoul/a.jpg", True, id="descendant"),
        pytest.param("/Photos", "/Photos2/a.jpg", False, id="sibling-sharing-prefix"),
        pytest.param("/Photos", "/Photos.jpg", False, id="file-sharing-prefix"),
        pytest.param("/Photos", "/Photos", False, id="itself"),
        pytest.param("/Photos", "/photos/a.jpg", False, id="case-differs"),
        pytest.param("/Photos/2024", "/Photos/a.jpg", False, id="parent-file"),
        pytest.param("smb://nas/" + SAJIN_NFC, "smb://nas/" + SAJIN_NFC + "/a.jpg", True, id="cjk"),
    ],
)
def test_is_under_compares_whole_segments(root: str, path: str, want: bool) -> None:
    """Containment is a ``root + "/"`` prefix test, so ``/Photos`` does not contain ``/Photos2``.

    Args:
        root: Identity key of the candidate ancestor.
        path: Identity key to test.
        want: Expected containment.
    """
    assert is_under(root, path) is want


@pytest.mark.parametrize(
    ("roots", "path", "want"),
    [
        pytest.param(
            ["/media", "/media/Photos"],
            "/media/Photos/a.jpg",
            ["/media", "/media/Photos"],
            id="nested-both",
        ),
        pytest.param(
            ["/media/Photos", "/media"],
            "/media/Photos/a.jpg",
            ["/media/Photos", "/media"],
            id="input-order-kept",
        ),
        pytest.param(
            ["/media", "/media/Photos"], "/media/Other/a.jpg", ["/media"], id="outer-only"
        ),
        pytest.param(["/media/Photos"], "/media/Photos2/a.jpg", [], id="prefix-not-segment"),
        pytest.param(
            ["/media/Photos", "/media/Photos2"],
            "/media/Photos2/a.jpg",
            ["/media/Photos2"],
            id="sibling-sharing-prefix",
        ),
        pytest.param(
            ["/media", "/media/Photos"],
            "/media/Photos",
            ["/media", "/media/Photos"],
            id="root-itself",
        ),
        pytest.param(
            ["/a", "/a/b", "/x", "/a/b/c"],
            "/a/b/c/d.jpg",
            ["/a", "/a/b", "/a/b/c"],
            id="three-levels-unrelated-left-out",
        ),
        pytest.param(
            ["smb://nas/" + SAJIN_NFC, "smb://nas/" + SAJIN_NFC + "/2024"],
            "smb://nas/" + SAJIN_NFC + "/2024/a.jpg",
            ["smb://nas/" + SAJIN_NFC, "smb://nas/" + SAJIN_NFC + "/2024"],
            id="cjk",
        ),
        pytest.param(["/media/Photos/a.jpg"], "/media/Photos", [], id="root-below-the-path"),
        pytest.param([], "/media/Photos/a.jpg", [], id="no-roots"),
    ],
)
def test_containing_roots_lists_every_root_containing_the_path_in_input_order(
    roots: list[str], path: str, want: list[str]
) -> None:
    """A picture belongs to every Source containing it, nested or not (PRD §4.1, research R6).

    Args:
        roots: Identity keys of every Source root, in ``sources.xml`` order.
        path: Identity key of a picture or folder; a root contains itself.
        want: Expected containing roots, in input order; empty when no root contains the path.
    """
    assert containing_roots(roots, path) == want


@pytest.mark.parametrize(
    ("restricted", "roots", "path", "want"),
    [
        pytest.param(
            {"/a/photos/private"},
            ["/a/Photos", "/a/photos/private"],
            "/a/Photos/Private",
            True,
            id="restricted-matches-without-case",
        ),
        pytest.param(
            {"/a/photos/private"},
            ["/a/Photos", "/a/photos/private"],
            "/a/Photos/Private/Deep/More",
            True,
            id="deeper-folder",
        ),
        pytest.param({"/a/Photos"}, ["/a/Photos"], "/a/Photos", True, id="root-contains-itself"),
        pytest.param({"/a/photos"}, ["/a/photos"], "/a/PHOTOS", True, id="itself-without-case"),
        pytest.param({"/a/photos"}, ["/a/photos"], "/a/Photos2", False, id="segment-boundary"),
        pytest.param(
            {"/a/photos"}, ["/a/photos"], "/a/Photos2/x", False, id="segment-boundary-below"
        ),
        pytest.param(
            {"/a/Photos"},
            ["/a/Photos", "/a/photos/public"],
            "/a/Photos/Public",
            False,
            id="longer-open-root-without-case-decides",
        ),
        pytest.param(
            {"/a"}, ["/a", "/a/Photos"], "/a/Photos/x", False, id="shorter-restricted-root"
        ),
        pytest.param(
            {"/a/photos"}, ["/a", "/a/photos"], "/a/Photos/x", True, id="longer-restricted-root"
        ),
        pytest.param(
            {"/a/photos"},
            ["/a/Photos", "/a/photos"],
            "/a/Photos/x",
            True,
            id="tie-restricted-second",
        ),
        pytest.param(
            {"/a/Photos"},
            ["/a/Photos", "/a/photos"],
            "/a/photos/x",
            True,
            id="tie-restricted-first",
        ),
        pytest.param(
            {"/a/äpfel"},
            ["/a/Äpfel", "/a/äpfel"],
            "/a/Äpfel/x",
            False,
            id="non-ascii-case-kept",
        ),
        pytest.param(
            {"smb://nas/" + SAJIN_NFC + "/photos"},
            ["smb://nas/" + SAJIN_NFC, "smb://nas/" + SAJIN_NFC + "/photos"],
            "smb://nas/" + SAJIN_NFC + "/Photos/2024",
            True,
            id="cjk",
        ),
        pytest.param(set(), ["/a/Photos"], "/a/photos/x", False, id="nothing-restricted"),
        pytest.param({"/b"}, ["/a", "/b"], "/a/x", False, id="restricted-root-elsewhere"),
        pytest.param(set(), [], "/a/x", False, id="no-roots"),
    ],
)
def test_kodi_refuses_when_a_longest_root_matching_without_ascii_case_is_restricted(
    restricted: set[str], roots: list[str], path: str, want: bool
) -> None:
    """Kodi matches Sources with ``StartsWithNoCase`` (ASCII only); a tie counts if restricted.

    Args:
        restricted: Identity keys of the restricted roots.
        roots: Identity keys of every Source root, in ``sources.xml`` order.
        path: Identity key of the folder.
        want: Whether the folder's records must not be judged.
    """
    assert paths.kodi_refuses(frozenset(restricted), roots, path) is want


@pytest.mark.parametrize(
    ("root", "path", "want"),
    [
        pytest.param("/media/Photos", "/media/Photos/2024/Seoul/a.jpg", "2024/Seoul/a.jpg", id="p"),
        pytest.param("smb://nas/Share", "smb://nas/Share/a.jpg", "a.jpg", id="smb-direct"),
        pytest.param("C:/Pics", "C:/Pics/" + SAJIN_NFC + "/b.jpg", SAJIN_NFC + "/b.jpg", id="win"),
    ],
)
def test_relative_path_splits_after_root(root: str, path: str, want: str) -> None:
    """The relative path is what follows ``root + "/"``.

    Args:
        root: Identity key of the owning Source root.
        path: Identity key under that root.
        want: Expected relative path.
    """
    assert relative_path(root, path) == want


@pytest.mark.parametrize(
    ("root", "path"),
    [("/media/Photos", "/media/Photos2/a.jpg"), ("/media/Photos", "/media/Photos")],
)
def test_relative_path_rejects_path_outside_root(root: str, path: str) -> None:
    """A path that is not under the root has no relative path.

    Args:
        root: Identity key of a Source root.
        path: Identity key that is not below the root.
    """
    with pytest.raises(ValueError):
        relative_path(root, path)


Levels = Tuple[str, Optional[str], Optional[str], Optional[str], Optional[str], str]


@pytest.mark.parametrize(
    ("root", "rel_path", "want"),
    [
        pytest.param(
            "/media/Photos",
            "2024/Seoul/a.jpg",
            ("Photos", "2024", "Seoul", None, None, "Seoul"),
            id="prd-4.3-example",
        ),
        pytest.param(
            "/media/Photos", "a.jpg", ("Photos", None, None, None, None, "Photos"), id="root-file"
        ),
        pytest.param(
            "/r", "a/b/c/d/e.jpg", ("r", "a", "b", "c", "d", "d"), id="exactly-five-levels"
        ),
        pytest.param("/r", "a/b/c/d/e/f.jpg", ("r", "a", "b", "c", "d", "e"), id="six-levels"),
        pytest.param(
            "/r", "a/b/c/d/e/f/g/h.jpg", ("r", "a", "b", "c", "d", "g"), id="eight-levels"
        ),
        pytest.param(
            "smb://nas/" + SAJIN_NFC,
            "2024/a.jpg",
            (SAJIN_NFC, "2024", None, None, None, "2024"),
            id="smb-cjk-root",
        ),
    ],
)
def test_folder_levels(root: str, rel_path: str, want: Levels) -> None:
    """First to fifth levels start at the root folder; last is the picture's own folder.

    Args:
        root: Identity key of the owning Source root.
        rel_path: Picture path relative to the root, ``/``-separated.
        want: Expected ``(1st, 2nd, 3rd, 4th, 5th, last)``.
    """
    assert folder_levels(root, rel_path) == want


@pytest.mark.parametrize(
    ("root", "rel_path", "want"),
    [
        pytest.param(
            "smb://user:pass@nas/Photos/",
            "2024/a.jpg",
            "smb://user:pass@nas/Photos/2024/a.jpg",
            id="credential-root-kept",
        ),
        pytest.param("smb://nas/Photos", "a.jpg", "smb://nas/Photos/a.jpg", id="no-trailing"),
        pytest.param("/media/Photos/", "x/y.jpg", "/media/Photos/x/y.jpg", id="posix"),
        pytest.param("C:\\Pics\\", "2024/a.jpg", "C:\\Pics\\2024\\a.jpg", id="windows-backslash"),
        pytest.param("C:\\Pics", "a/b.jpg", "C:\\Pics\\a\\b.jpg", id="windows-no-trailing"),
        pytest.param("C:/Pics/", "a/b.jpg", "C:/Pics/a/b.jpg", id="windows-forward-slash"),
        pytest.param(
            "smb://nas/Photos/",
            SAJIN_NFD + "/a.jpg",
            "smb://nas/Photos/" + SAJIN_NFD + "/a.jpg",
            id="disk-notation-kept",
        ),
    ],
)
def test_access_path_joins_with_root_separator(root: str, rel_path: str, want: str) -> None:
    """The access path is the current root plus the relative path in the root's separator.

    Args:
        root: Current Source root as Kodi defines it, credentials included.
        rel_path: Stored ``/``-separated relative path in disk notation.
        want: Expected access path.
    """
    assert access_path(root, rel_path) == want


def test_folder_range_bounds() -> None:
    """The range is ``[F + "/", F + "0")``, since ``"0"`` is the character after ``"/"``."""
    assert folder_range("/media/Photos") == ("/media/Photos/", "/media/Photos0")


@pytest.mark.parametrize(
    ("key", "inside"),
    [
        pytest.param("/media/Photos/a.jpg", True, id="child"),
        pytest.param("/media/Photos/2024/Seoul/a.jpg", True, id="descendant"),
        pytest.param("/media/Photos/" + SAJIN_NFC + "/a.jpg", True, id="cjk-descendant"),
        pytest.param("/media/Photos/\U0010ffff.jpg", True, id="max-codepoint-child"),
        pytest.param("/media/Photos", False, id="folder-itself"),
        pytest.param("/media/Photos2/a.jpg", False, id="sibling-digit"),
        pytest.param("/media/Photos.jpg", False, id="sibling-dot-below-slash"),
        pytest.param("/media/Photos-x/a.jpg", False, id="sibling-dash-below-slash"),
        pytest.param("/media/Photos0", False, id="upper-bound-exclusive"),
        pytest.param("/media/Photos" + SAJIN_NFC + "/a.jpg", False, id="sibling-cjk-suffix"),
        pytest.param("/media/Photo/a.jpg", False, id="shorter-sibling"),
    ],
)
def test_folder_range_selects_exactly_the_descendants(key: str, inside: bool) -> None:
    """Keys fall in the range iff they are below the folder, compared as UTF-8 like SQLite BINARY.

    Args:
        key: Identity key of a picture.
        inside: Whether the picture is below ``/media/Photos``.
    """
    low, high = folder_range("/media/Photos")
    encoded = key.encode("utf-8")
    assert (low.encode("utf-8") <= encoded < high.encode("utf-8")) is inside


@pytest.mark.parametrize(
    ("path", "count", "want"),
    [
        pytest.param("/media/Photos/" + SAJIN_NFD + "/Trip", 2, [SAJIN_NFD, "Trip"], id="nfd-kept"),
        pytest.param("/media/Photos/Trip/", 1, ["Trip"], id="trailing-slash"),
        pytest.param("SMB://u:p@NAS/Photos/Trip", 1, ["Trip"], id="url"),
        pytest.param("C:\\Pictures\\2024\\Trip\\", 2, ["2024", "Trip"], id="windows-backslash"),
        pytest.param("c:/Pictures/2024", 1, ["2024"], id="windows-slash"),
        pytest.param("/media/Photos", 0, [], id="none"),
        pytest.param("/media/Photos/2024//Trip", 2, ["2024", "Trip"], id="doubled-inside"),
        pytest.param("/media/Photos//Trip//", 1, ["Trip"], id="doubled-trailing"),
        pytest.param(
            "smb://u:p@NAS/Photos//" + SAJIN_NFD + "///Trip",
            2,
            [SAJIN_NFD, "Trip"],
            id="smb-doubled-nfd-kept",
        ),
        pytest.param("C:\\Pictures\\2024\\\\Trip", 2, ["2024", "Trip"], id="windows-doubled"),
    ],
)
def test_tail_segments_keep_the_disk_notation(path: str, count: int, want: list[str]) -> None:
    """The last segments of a path come back as written, whatever its separator.

    Args:
        path: A path as Kodi or the disk gives it.
        count: How many segments.
        want: The expected segments.
    """
    assert tail_segments(path, count) == want


# --- path_sort_key cache (T202) --------------------------------------------------------------


@pytest.fixture
def segment_calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Count the segment keys computed, on an empty ``path_sort_key`` cache.

    The cache is process-wide, so it is cleared before and after the test for any test order.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Yields:
        The segments whose key was computed, in order.
    """
    calls: list[str] = []
    real = paths._segment_key

    def spy(segment: str) -> str:
        """Record a segment, then compute its key.

        Args:
            segment: The segment.

        Returns:
            Its key.
        """
        calls.append(segment)
        return real(segment)

    monkeypatch.setattr(paths, "_segment_key", spy)
    paths._cached_path_sort_key.cache_clear()
    yield calls
    paths._cached_path_sort_key.cache_clear()


def test_path_sort_key_of_a_path_seen_before_computes_no_segment_key(
    segment_calls: list[str],
) -> None:
    """A path's natural sort key is computed once, however often it is asked for.

    Args:
        segment_calls: The segment keys computed.
    """
    first = path_sort_key("Photos/IMG_10.jpg")
    second = path_sort_key("Photos/IMG_10.jpg")

    assert segment_calls == ["Photos", "IMG_10.jpg"]
    assert first == second == "photos\x01img_\x0200210.jpg\x01\x01Photos/IMG_10.jpg"


def test_path_sort_key_cache_is_bounded(segment_calls: list[str]) -> None:
    """The long-lived service process must not keep every key: the oldest is dropped.

    Args:
        segment_calls: The segment keys computed.
    """
    bound = paths._cached_path_sort_key.cache_info().maxsize
    assert bound is not None
    path_sort_key("first")
    for index in range(bound):
        path_sort_key(f"x{index}")
    segment_calls.clear()

    path_sort_key("first")

    assert segment_calls == ["first"]


@pytest.mark.usefixtures("segment_calls")
@pytest.mark.parametrize(
    ("path", "want"),
    [
        pytest.param("", "\x01\x01", id="empty"),
        pytest.param("/" + SAJIN_NFD, "\x01" + SAJIN_NFC + "\x01\x01/" + SAJIN_NFC, id="nfd"),
        pytest.param("/" + SAJIN_NFC, "\x01" + SAJIN_NFC + "\x01\x01/" + SAJIN_NFC, id="nfc"),
        pytest.param(
            "Photos/IMG_10.JPG", "photos\x01img_\x0200210.jpg\x01\x01Photos/IMG_10.JPG", id="upper"
        ),
        pytest.param(
            "photos/img_10.jpg", "photos\x01img_\x0200210.jpg\x01\x01photos/img_10.jpg", id="lower"
        ),
        pytest.param("a/007/b10", "a\x01\x020017\x01b\x0200210\x01\x01a/007/b10", id="numbers"),
    ],
)
def test_cached_path_sort_key_gives_the_computed_key(path: str, want: str) -> None:
    """Asked twice after the other spellings, every path still gets its own key.

    Every spelling is asked first, so a cache that mixes up NFC and NFD or upper and lower case
    answers one of them with another's key.

    Args:
        path: The path.
        want: Its hand-derived key.
    """
    others = ["", "/" + SAJIN_NFD, "/" + SAJIN_NFC, "Photos/IMG_10.JPG", "photos/img_10.jpg"]
    for other in others:
        path_sort_key(other)

    assert (path_sort_key(path), path_sort_key(path)) == (want, want)


def test_two_albums_sharing_a_folder_compute_each_pictures_sort_key_once(
    segment_calls: list[str],
) -> None:
    """The folder's pictures are sorted for both albums, but each key is computed once.

    Args:
        segment_calls: The segment keys computed.
    """
    folder = [Picture(3, "/r/f/10.jpg"), Picture(1, "/r/f/1.jpg"), Picture(2, "/r/f/2.jpg")]
    albums: dict[int, Sequence[Member]] = {
        1: [Folder("/r/f")],
        2: [Picture(9, "/r/z.jpg"), Folder("/r/f")],
    }

    def folder_pictures(path: str) -> list[Picture]:
        """Give the folder's pictures, in storage order.

        Args:
            path: The folder.

        Returns:
            The pictures.
        """
        return folder if path == "/r/f" else []

    first = expand(1, albums.get, folder_pictures)
    second = expand(2, albums.get, folder_pictures)

    assert (first, second) == ([1, 2, 3], [9, 1, 2, 3])
    assert sorted(s for s in segment_calls if s.endswith(".jpg")) == ["1.jpg", "10.jpg", "2.jpg"]


# --- folders of access paths and Kodi's picture of a folder (T276) --------------------------------


@pytest.mark.parametrize(
    ("path", "levels", "expected"),
    [
        ("/m/Trip/a.jpg", 1, "/m/Trip/"),
        ("/m/Trip/2024/05/a.jpg", 3, "/m/Trip/"),
        ("/a.jpg", 1, "/"),
        ("smb://nas/사진/여행/a.jpg", 2, "smb://nas/사진/"),
        ("smb://nas/pics//x//a.jpg", 2, "smb://nas/pics//"),
        ("C:\\Pics\\Trip\\a.jpg", 1, "C:\\Pics\\Trip\\"),
        ("C:/Pics/Trip/a.jpg", 2, "C:/Pics/"),
    ],
    ids=["direct", "deep", "root", "smb-cjk", "doubled", "backslash", "drive-slash"],
)
def test_folder_above_cuts_whole_segments_and_keeps_the_separator(
    path: str, levels: int, expected: str
) -> None:
    """The folder ends with the path's own separator, its notation unchanged.

    Args:
        path: The file's path.
        levels: How many segments to cut.
        expected: The folder.
    """
    assert paths.folder_above(path, levels) == expected


@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        ("/m/a b(1)/", "image://picturefolder@%2fm%2fa%20b(1)%2f/"),
        ("smb://nas/사진/", "image://picturefolder@smb%3a%2f%2fnas%2f%ec%82%ac%ec%a7%84%2f/"),
        ("/A-z_0.9!()/", "image://picturefolder@%2fA-z_0.9!()%2f/"),
        ("/~'*+%&/", "image://picturefolder@%2f%7e%27%2a%2b%25%26%2f/"),
        ("/😀/", "image://picturefolder@%2f%f0%9f%98%80%2f/"),
        ("C:\\Pics\\", "image://picturefolder@C%3a%5cPics%5c/"),
    ],
    ids=["space", "smb-cjk", "kept", "encoded", "emoji", "backslash"],
)
def test_picturefolder_url_is_what_kodi_wraps(folder: str, expected: str) -> None:
    """``CURL::Encode``: lower-case hex of each UTF-8 byte but letters, digits and ``-._!()``.

    Args:
        folder: The folder.
        expected: The URL ``CTextureUtils::GetWrappedImageURL`` gives, by hand.
    """
    assert paths.picturefolder_url(folder) == expected
