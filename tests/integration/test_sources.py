"""Tests for reading the Picture Sources from ``sources.xml`` (tasks T047), against the fakes.

Rules come from research R4 and PRD §4.1, §7.2:

- A profile with ``<hassources>false</hassources>`` in ``profiles.xml`` reads only
  ``special://masterprofile/sources.xml`` (T193). Otherwise ``special://profile/sources.xml`` is
  used when it exists, else ``special://masterprofile/``'s.
- Only ``<pictures>`` is read. A Source with several ``<path>`` elements (how Kodi stores a
  multipath Source, ``CMediaSourceSettings::SetSources``) or a ``multipath://`` path gives one root
  per path; ``multipath://`` parts are URL-decoded. ``special://`` paths are translated.
- Virtual paths (``plugin://``, ``upnp://``, ``addons://``, ``*db://``) are skipped and returned.
- Each root carries its identity key (no credentials) and its access root (as written, with
  credentials). A path belongs to every root containing it, by whole segments (research R6).

Every expected value is a hand-written literal.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from typing import Callable
from xml.sax.saxutils import escape

import fakekodi
import pytest
import xbmc
import xbmcvfs
from fakekodi import Source
from picturelib.domain.paths import access_path
from picturelib.library.sources import (
    SourceRoot,
    Sources,
    load_sources,
    restricted_roots,
    roots_for,
)

SAJIN_NFC = "\uc0ac\uc9c4"  # "사진" (photo) as two precomposed Hangul syllables
SAJIN_NFD = "\u1109\u1161\u110c\u1175\u11ab"  # the same word as conjoining jamo
SAJIN_NFC_URL = "%ec%82%ac%ec%a7%84"  # UTF-8 bytes of SAJIN_NFC, percent-encoded
SAJIN_NFD_URL = "%e1%84%89%e1%85%a1%e1%84%8c%e1%85%b5%e1%86%ab"  # the same for SAJIN_NFD


def _source(name: str, *paths: str, tag: str = "source") -> str:
    """Build one ``<source>`` element the way Kodi writes it.

    Args:
        name: The Source name.
        *paths: One ``<path>`` element per path.
        tag: The element name; Kodi also reads the legacy ``bookmark``.

    Returns:
        The element as XML text.
    """
    path_elements = "".join(f'<path pathversion="1">{escape(path)}</path>' for path in paths)
    return (
        f"<{tag}><name>{escape(name)}</name>{path_elements}"
        f"<allowsharing>true</allowsharing></{tag}>"
    )


def _section(section: str, *sources: str) -> str:
    """Build one media section of ``sources.xml``.

    Args:
        section: ``pictures``, ``video``, ``music``, ``files`` or ``programs``.
        *sources: ``<source>`` elements.

    Returns:
        The section as XML text, with the empty ``<default>`` Kodi writes.
    """
    return f'<{section}><default pathversion="1"></default>{"".join(sources)}</{section}>'


def _write_sources(kodi: fakekodi.State, profile: str, *sections: str) -> None:
    """Write a ``sources.xml`` into a profile folder of the fake Kodi.

    Args:
        kodi: The fake Kodi state.
        profile: ``profile`` or ``masterprofile``.
        *sections: Media sections.
    """
    text = '<?xml version="1.0" encoding="UTF-8"?>\n<sources>' + "".join(sections) + "</sources>"
    (kodi.special[profile] / "sources.xml").write_text(text, encoding="utf-8")


def _write_pictures(kodi: fakekodi.State, *sources: str) -> None:
    """Write ``special://profile/sources.xml`` with only a ``<pictures>`` section.

    Args:
        kodi: The fake Kodi state.
        *sources: ``<source>`` elements.
    """
    _write_sources(kodi, "profile", _section("pictures", *sources))


MINE = _section("pictures", _source("Mine", "/data/mine/"))
MASTER = _section("pictures", _source("Master", "/data/master/"))
MINE_ROOTS = Sources([SourceRoot("/data/mine", "/data/mine/", "Mine")], [])
MASTER_ROOTS = Sources([SourceRoot("/data/master", "/data/master/", "Master")], [])


def _profile(name: str, directory: str, hassources: str | None) -> str:
    """Build one ``<profile>`` element of ``profiles.xml`` the way Kodi writes it.

    Args:
        name: The profile name.
        directory: The ``<directory>`` value: ``special://masterprofile/`` for the master, else
            relative to the master userdata folder, such as ``profiles/own/``.
        hassources: The ``<hassources>`` value; None leaves the tag out.

    Returns:
        The element as XML text.
    """
    sources = "" if hassources is None else f"<hassources>{hassources}</hassources>"
    return (
        f"<profile><id>0</id><name>{escape(name)}</name>"
        f'<directory pathversion="1">{escape(directory)}</directory>'
        '<thumbnail pathversion="1"></thumbnail>'
        "<hasdatabases>true</hasdatabases><canwritedatabases>false</canwritedatabases>"
        f"{sources}<canwritesources>false</canwritesources>"
        "<lockaddonmanager>false</lockaddonmanager><locksettings>0</locksettings>"
        "<lockfiles>false</lockfiles><lockmusic>false</lockmusic><lockvideo>false</lockvideo>"
        "<lockpictures>false</lockpictures><lockprograms>false</lockprograms>"
        "<lockgames>false</lockgames>"
        "<locks><mode>0</mode><code></code><music>false</music><video>false</video>"
        "<pictures>false</pictures><programs>false</programs><files>false</files>"
        "<games>false</games><settings>0</settings><addonManager>false</addonManager></locks>"
        "</profile>"
    )


def _write_profiles(kodi: fakekodi.State, *profiles: str) -> None:
    """Write ``special://masterprofile/profiles.xml`` with the given profiles.

    Args:
        kodi: The fake Kodi state.
        *profiles: ``<profile>`` elements, the master first as Kodi writes them.
    """
    text = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<profiles>'
        "<lastloaded>1</lastloaded><useloginscreen>true</useloginscreen>"
        f"<autologin>-1</autologin><nextIdProfile>3</nextIdProfile>{''.join(profiles)}</profiles>"
    )
    (kodi.special["masterprofile"] / "profiles.xml").write_text(text, encoding="utf-8")


def _log_in_to_own(kodi: fakekodi.State, name: str = "own") -> None:
    """Make ``special://profile`` the folder ``profiles/<name>`` inside the master's, as Kodi does.

    Args:
        kodi: The fake Kodi state.
        name: The profile folder name.
    """
    folder = kodi.special["masterprofile"] / "profiles" / name
    folder.mkdir(parents=True)
    kodi.special["profile"] = folder


MASTER_ENTRY = _profile("Master user", "special://masterprofile/", "true")


@pytest.mark.parametrize(
    ("own_hassources", "want"),
    [
        pytest.param("false", MASTER_ROOTS, id="shared-ignores-stale-own-file"),
        pytest.param("true", MINE_ROOTS, id="own-sources-reads-own-file"),
        pytest.param(None, MINE_ROOTS, id="missing-tag-means-own-sources"),
    ],
)
def test_profile_flag_decides_which_sources_file_is_read(
    kodi: fakekodi.State, own_hassources: str | None, want: Sources
) -> None:
    """``<hassources>`` decides, not the file's existence (``GetSourcesFile``, T193).

    Kodi reads the master's file for a profile with shared Sources even when an old
    ``sources.xml`` is still in the profile folder; a missing tag means own Sources.

    Args:
        kodi: The fake Kodi state.
        own_hassources: The ``<hassources>`` of "own"; None leaves the tag out.
        want: The expected ``load_sources()`` result.
    """
    _log_in_to_own(kodi)
    _write_profiles(kodi, MASTER_ENTRY, _profile("own", "profiles/own/", own_hassources))
    _write_sources(kodi, "profile", MINE)
    _write_sources(kodi, "masterprofile", MASTER)

    assert load_sources() == want


def test_own_sources_without_a_file_fall_back_to_the_master(kodi: fakekodi.State) -> None:
    """A profile with own Sources but no file still reads the master's (kept for safety)."""
    _log_in_to_own(kodi)
    _write_profiles(kodi, MASTER_ENTRY, _profile("own", "profiles/own/", "true"))
    _write_sources(kodi, "masterprofile", MASTER)

    assert load_sources() == MASTER_ROOTS


def test_shared_profile_without_a_master_file_has_no_roots(kodi: fakekodi.State) -> None:
    """Shared Sources and no master ``sources.xml``: no roots, the stale profile file unread."""
    _log_in_to_own(kodi)
    _write_profiles(kodi, MASTER_ENTRY, _profile("own", "profiles/own/", "false"))
    _write_sources(kodi, "profile", MINE)

    assert load_sources() == ([], [])


def test_master_profile_reads_its_own_file(kodi: fakekodi.State) -> None:
    """Logged in as the master, ``special://profile`` is the master folder and its file is read."""
    kodi.special["profile"] = kodi.special["masterprofile"]
    _write_profiles(kodi, MASTER_ENTRY, _profile("own", "profiles/own/", "false"))
    _write_sources(kodi, "masterprofile", MASTER)

    assert load_sources() == MASTER_ROOTS


@pytest.mark.parametrize(
    "profiles_xml",
    [
        pytest.param(None, id="profiles-xml-missing"),
        pytest.param("<profiles><profile><directory>", id="profiles-xml-malformed"),
        pytest.param(
            "<profiles>"
            + MASTER_ENTRY
            + _profile("shared", "profiles/shared/", "false")
            + "</profiles>",
            id="no-matching-profile",
        ),
    ],
)
def test_unknown_profile_flag_keeps_the_file_existence_rule(
    kodi: fakekodi.State, profiles_xml: str | None
) -> None:
    """Without a usable ``profiles.xml`` entry the profile's file wins when it exists.

    Args:
        kodi: The fake Kodi state.
        profiles_xml: The ``profiles.xml`` text; None for no file.
    """
    _log_in_to_own(kodi)
    if profiles_xml is not None:
        (kodi.special["masterprofile"] / "profiles.xml").write_text(profiles_xml, encoding="utf-8")
    _write_sources(kodi, "profile", MINE)
    _write_sources(kodi, "masterprofile", MASTER)

    assert load_sources() == MINE_ROOTS


@pytest.mark.parametrize(
    "directory",
    [
        pytest.param("profiles/own/", id="trailing-slash"),
        pytest.param("profiles/own", id="no-trailing-slash"),
        pytest.param("special://masterprofile/profiles/own/", id="special-path"),
    ],
)
def test_profile_directory_forms_match(kodi: fakekodi.State, directory: str) -> None:
    """The current profile's entry is found whatever form its ``<directory>`` has.

    Args:
        kodi: The fake Kodi state.
        directory: The ``<directory>`` of "own".
    """
    _log_in_to_own(kodi)
    _write_profiles(kodi, MASTER_ENTRY, _profile("own", directory, "false"))
    _write_sources(kodi, "profile", MINE)
    _write_sources(kodi, "masterprofile", MASTER)

    assert load_sources() == MASTER_ROOTS


def test_hangul_profile_directory_matches(kodi: fakekodi.State) -> None:
    """A profile folder named in Hangul is found in the UTF-8 ``profiles.xml``."""
    _log_in_to_own(kodi, SAJIN_NFC)
    _write_profiles(kodi, MASTER_ENTRY, _profile(SAJIN_NFC, f"profiles/{SAJIN_NFC}/", "false"))
    _write_sources(kodi, "profile", MINE)
    _write_sources(kodi, "masterprofile", MASTER)

    assert load_sources() == MASTER_ROOTS


@pytest.mark.parametrize(
    ("shared_hassources", "own_hassources", "want"),
    [
        pytest.param("false", "true", MINE_ROOTS, id="other-shared-profile-ignored"),
        pytest.param("true", "false", MASTER_ROOTS, id="own-entry-after-others-counts"),
    ],
)
def test_only_the_current_profile_entry_counts(
    kodi: fakekodi.State, shared_hassources: str, own_hassources: str, want: Sources
) -> None:
    """Among several profiles only the entry of the current one decides.

    Args:
        kodi: The fake Kodi state.
        shared_hassources: The ``<hassources>`` of another profile, "shared".
        own_hassources: The ``<hassources>`` of the current profile, "own".
        want: The expected ``load_sources()`` result.
    """
    _log_in_to_own(kodi)
    _write_profiles(
        kodi,
        MASTER_ENTRY,
        _profile("shared", "profiles/shared/", shared_hassources),
        _profile("own", "profiles/own/", own_hassources),
    )
    _write_sources(kodi, "profile", MINE)
    _write_sources(kodi, "masterprofile", MASTER)

    assert load_sources() == want


def test_profile_sources_file_is_used_when_present(kodi: fakekodi.State) -> None:
    """The current profile's ``sources.xml`` wins over the master profile's."""
    _write_sources(kodi, "profile", _section("pictures", _source("Mine", "/data/mine/")))
    _write_sources(kodi, "masterprofile", _section("pictures", _source("Master", "/data/master/")))

    assert load_sources() == ([SourceRoot("/data/mine", "/data/mine/", "Mine")], [])


def test_profile_sources_file_without_pictures_still_wins(kodi: fakekodi.State) -> None:
    """An existing profile file decides even when it has no picture Source (research R4)."""
    _write_sources(kodi, "profile", _section("video", _source("V", "/data/video/")))
    _write_sources(kodi, "masterprofile", _section("pictures", _source("Master", "/data/master/")))

    assert load_sources() == ([], [])


def test_master_sources_file_is_used_without_a_profile_one(kodi: fakekodi.State) -> None:
    """Without ``special://profile/sources.xml`` the master profile's file is read."""
    _write_sources(kodi, "masterprofile", _section("pictures", _source("Master", "/data/master/")))

    assert load_sources() == ([SourceRoot("/data/master", "/data/master/", "Master")], [])


def test_no_sources_file_gives_no_roots() -> None:
    """With no ``sources.xml`` anywhere there are no roots and nothing skipped."""
    assert load_sources() == ([], [])


def test_only_the_pictures_section_is_read(kodi: fakekodi.State) -> None:
    """Video, music, files and programs Sources are not picture roots."""
    _write_sources(
        kodi,
        "profile",
        _section("programs", _source("Prog", "/data/prog/")),
        _section("video", _source("V", "/data/video/")),
        _section("music", _source("M", "/data/music/")),
        _section("pictures", _source("P", "/data/pics/")),
        _section("files", _source("F", "/data/files/")),
    )

    assert load_sources() == ([SourceRoot("/data/pics", "/data/pics/", "P")], [])


def test_only_source_elements_are_roots(kodi: fakekodi.State) -> None:
    """``<default>`` and unknown elements are not Sources, even with a ``<path>`` inside."""
    _write_sources(
        kodi,
        "profile",
        '<pictures><default pathversion="1">/data/def/</default>'
        + _source("P", "/data/pics/")
        + _source("Other", "/data/other/", tag="other")
        + "</pictures>",
    )

    assert load_sources() == ([SourceRoot("/data/pics", "/data/pics/", "P")], [])


def test_legacy_bookmark_element_is_a_source(kodi: fakekodi.State) -> None:
    """Kodi still reads ``<bookmark>`` as a Source (``CMediaSourceSettings::GetSources``)."""
    _write_pictures(kodi, _source("Old", "/data/old/", tag="bookmark"))

    assert load_sources() == ([SourceRoot("/data/old", "/data/old/", "Old")], [])


def test_empty_path_is_ignored(kodi: fakekodi.State) -> None:
    """An empty ``<path>`` gives no root; an empty root would contain every path."""
    _write_pictures(kodi, _source("Empty", ""), _source("P", "/data/pics/"))

    assert load_sources() == ([SourceRoot("/data/pics", "/data/pics/", "P")], [])
    assert roots_for("/elsewhere/a.jpg") == []


def test_each_path_element_is_its_own_root(kodi: fakekodi.State) -> None:
    """A multipath Source stored as several ``<path>`` elements gives one root per path."""
    _write_pictures(kodi, _source("Mixed", "/data/a/", "smb://user:pw@NAS/b/"))

    assert load_sources() == (
        [
            SourceRoot("/data/a", "/data/a/", "Mixed"),
            SourceRoot("smb://nas/b", "smb://user:pw@NAS/b/", "Mixed"),
        ],
        [],
    )


def test_multipath_is_split_and_url_decoded(kodi: fakekodi.State) -> None:
    """``multipath://`` parts are percent-decoded, credentials included in the access root."""
    _write_pictures(
        kodi, _source("Multi", "multipath://%2fdata%2fa%2f/smb%3a%2f%2fu%3ap%40nas%2fb%2f/")
    )

    assert load_sources() == (
        [
            SourceRoot("/data/a", "/data/a/", "Multi"),
            SourceRoot("smb://nas/b", "smb://u:p@nas/b/", "Multi"),
        ],
        [],
    )


@pytest.mark.parametrize(
    ("encoded", "want"),
    [
        pytest.param("%2fdata%2fx%2by%2f", "/data/x+y/", id="encoded-plus-is-plus"),
        pytest.param("%2fdata%2fMy+Photos%2f", "/data/My Photos/", id="plus-is-space"),
        pytest.param("%2fdata%2f100%25%2f", "/data/100%/", id="encoded-percent"),
        pytest.param("%2fdata%2f" + SAJIN_NFC_URL + "%2f", f"/data/{SAJIN_NFC}/", id="hangul"),
    ],
)
def test_multipath_part_decoding(kodi: fakekodi.State, encoded: str, want: str) -> None:
    """Parts decode like Kodi's ``CURL::Decode``: ``%XX`` as UTF-8 bytes and ``+`` as a space."""
    _write_pictures(kodi, _source("Multi", f"multipath://{encoded}/"))

    roots, _ = load_sources()

    assert [root.access_root for root in roots] == [want]


def test_multipath_hangul_nfd_part_gets_an_nfc_identity_root(kodi: fakekodi.State) -> None:
    """A decoded NFD part keeps its disk notation for access and is NFC as an identity key."""
    _write_pictures(kodi, _source(SAJIN_NFC, f"multipath://%2fdata%2f{SAJIN_NFD_URL}%2f/"))

    assert load_sources() == (
        [SourceRoot(f"/data/{SAJIN_NFC}", f"/data/{SAJIN_NFD}/", SAJIN_NFC)],
        [],
    )


def test_hangul_nfd_source_path(kodi: fakekodi.State) -> None:
    """An NFD folder in a Source path: NFC identity root, NFD access root, found by NFC key."""
    _write_pictures(kodi, _source(SAJIN_NFD, f"/data/{SAJIN_NFD}/"))
    want = SourceRoot(f"/data/{SAJIN_NFC}", f"/data/{SAJIN_NFD}/", SAJIN_NFD)

    assert load_sources() == ([want], [])
    assert roots_for(f"/data/{SAJIN_NFC}/2024/a.jpg") == [want]


def test_special_paths_are_translated(kodi: fakekodi.State) -> None:
    """``special://`` paths, alone or inside ``multipath://``, become real paths."""
    home = str(kodi.special["home"])
    _write_pictures(
        kodi,
        _source("Home", "special://home/pictures/"),
        _source("Multi", "multipath://special%3a%2f%2fhome%2fmore%2f/"),
    )

    assert load_sources() == (
        [
            SourceRoot(f"{home}/pictures", f"{home}/pictures/", "Home"),
            SourceRoot(f"{home}/more", f"{home}/more/", "Multi"),
        ],
        [],
    )


def test_virtual_paths_are_skipped_and_returned(kodi: fakekodi.State) -> None:
    """Virtual paths give no root and are returned in order; network paths stay roots."""
    _write_pictures(
        kodi,
        _source("Plugin", "plugin://plugin.image.x/"),
        _source("Upnp", "upnp://abc/"),
        _source("Addons", "addons://sources/image/"),
        _source("VideoDb", "videodb://movies/titles/"),
        _source("MusicDb", "musicdb://artists/"),
        _source("Upper", "PLUGIN://plugin.image.y/"),
        _source("Nfs", "nfs://Server/pics/"),
        _source("Local", "/data/real/"),
    )

    assert load_sources() == (
        [
            SourceRoot("nfs://server/pics", "nfs://Server/pics/", "Nfs"),
            SourceRoot("/data/real", "/data/real/", "Local"),
        ],
        [
            "plugin://plugin.image.x/",
            "upnp://abc/",
            "addons://sources/image/",
            "videodb://movies/titles/",
            "musicdb://artists/",
            "PLUGIN://plugin.image.y/",
        ],
    )


def test_virtual_part_of_a_multipath_is_skipped_alone(kodi: fakekodi.State) -> None:
    """In a multipath Source only the virtual part is skipped; the real part stays a root."""
    _write_pictures(
        kodi, _source("Multi", "multipath://%2fdata%2fa%2f/plugin%3a%2f%2fplugin.x%2f/")
    )

    assert load_sources() == (
        [SourceRoot("/data/a", "/data/a/", "Multi")],
        ["plugin://plugin.x/"],
    )


def test_skipped_virtual_paths_carry_no_credentials(kodi: fakekodi.State) -> None:
    """Skipped paths are shown to the user, so credentials are removed (constitution III)."""
    _write_pictures(kodi, _source("Upnp", "upnp://user:pw@abc/"))

    assert load_sources() == ([], ["upnp://abc/"])


def test_same_root_twice_is_listed_once(kodi: fakekodi.State) -> None:
    """Roots are identified by path; a repeated root keeps its first definition."""
    _write_pictures(kodi, _source("A", "/data/a/"), _source("B", "/data/a"))

    assert load_sources() == ([SourceRoot("/data/a", "/data/a/", "A")], [])


def test_local_source_root(make_source: Callable[..., Source]) -> None:
    """A local Source: identity root without the trailing ``/``, access root as written."""
    source = make_source({"a.jpg": b"x"})

    assert load_sources() == (
        [SourceRoot(str(source.local_dir), f"{source.local_dir}/", "pics1")],
        [],
    )


def test_smb_inline_credentials_stay_in_the_access_root_only(
    make_source: Callable[..., Source],
) -> None:
    """Inline SMB credentials: identity root without them, access root with them."""
    make_source({"a.jpg": b"x"}, kind="smb")

    assert load_sources() == (
        [SourceRoot("smb://nas/pics1", "smb://user:pw@nas/pics1/", "pics1")],
        [],
    )


def test_smb_inline_access_root_opens_the_file(make_source: Callable[..., Source]) -> None:
    """Only the access root reaches a file of an inline-credential share."""
    make_source({"2024/a.jpg": b"x"}, kind="smb")
    (root,), _ = load_sources()

    assert xbmcvfs.exists(access_path(root.access_root, "2024/a.jpg")) is True
    assert xbmcvfs.exists(access_path(root.identity_root, "2024/a.jpg")) is False


def test_smb_store_credentials_source(make_source: Callable[..., Source]) -> None:
    """A share opened by the password store has no credentials in either root, and opens."""
    make_source({"a.jpg": b"x"}, kind="smb", credentials="store")
    roots, _ = load_sources()

    assert roots == [SourceRoot("smb://nas/pics1", "smb://nas/pics1/", "pics1")]
    assert xbmcvfs.exists(access_path(roots[0].access_root, "a.jpg")) is True


def test_malformed_sources_file_raises(kodi: fakekodi.State) -> None:
    """A broken file is an error, not "no Sources", which could look like every root vanished."""
    (kodi.special["profile"] / "sources.xml").write_text("<sources><pictures>", encoding="utf-8")

    with pytest.raises(ET.ParseError):
        load_sources()


NESTED = (
    _source("Y2024", "/data/Photos/2024/"),
    _source("Photos", "/data/Photos/"),
    _source("Smb", "smb://user:pw@nas/share/"),
    _source("Seoul", "/data/Photos/2024/Seoul/"),
)


@pytest.mark.parametrize(
    ("key", "want"),
    [
        pytest.param(
            "/data/Photos/2024/Seoul/a.jpg",
            [
                SourceRoot("/data/Photos/2024", "/data/Photos/2024/", "Y2024"),
                SourceRoot("/data/Photos", "/data/Photos/", "Photos"),
                SourceRoot("/data/Photos/2024/Seoul", "/data/Photos/2024/Seoul/", "Seoul"),
            ],
            id="three-nested-in-sources-xml-order",
        ),
        pytest.param(
            "/data/Photos/2024/a.jpg",
            [
                SourceRoot("/data/Photos/2024", "/data/Photos/2024/", "Y2024"),
                SourceRoot("/data/Photos", "/data/Photos/", "Photos"),
            ],
            id="nested-declared-first",
        ),
        pytest.param(
            "/data/Photos/2023/a.jpg",
            [SourceRoot("/data/Photos", "/data/Photos/", "Photos")],
            id="outer-root-only",
        ),
        pytest.param(
            "/data/Photos/2024",
            [
                SourceRoot("/data/Photos/2024", "/data/Photos/2024/", "Y2024"),
                SourceRoot("/data/Photos", "/data/Photos/", "Photos"),
            ],
            id="root-itself",
        ),
        pytest.param(
            "/data/Photos/20245/a.jpg",
            [SourceRoot("/data/Photos", "/data/Photos/", "Photos")],
            id="prefix-folder-is-not-nested-root",
        ),
        pytest.param(
            "smb://nas/share/x/a.jpg",
            [SourceRoot("smb://nas/share", "smb://user:pw@nas/share/", "Smb")],
            id="smb-with-credentials",
        ),
        pytest.param("/data/Photos2/a.jpg", [], id="segment-not-prefix"),
        pytest.param("/other/a.jpg", [], id="outside-every-source"),
    ],
)
def test_roots_for_lists_every_root_containing_the_path(
    kodi: fakekodi.State, key: str, want: list[SourceRoot]
) -> None:
    """A path belongs to every root containing it, by whole segments (PRD §4.1, research R6).

    Args:
        kodi: The fake Kodi state.
        key: The identity key of a picture or folder.
        want: The containing roots, in ``sources.xml`` order.
    """
    _write_pictures(kodi, *NESTED)

    assert roots_for(key) == want


def test_roots_for_follows_the_current_sources(kodi: fakekodi.State) -> None:
    """After a nested Source is removed, only the outer root contains its paths (FR-012).

    Args:
        kodi: The fake Kodi state.
    """
    _write_pictures(kodi, *NESTED)
    _write_pictures(kodi, _source("Photos", "/data/Photos/"))

    assert roots_for("/data/Photos/2024/a.jpg") == [
        SourceRoot("/data/Photos", "/data/Photos/", "Photos")
    ]


def test_roots_for_without_sources_is_empty() -> None:
    """With no ``sources.xml`` no root contains any path."""
    assert roots_for("/data/Photos/a.jpg") == []


# --- restricted roots (T246, user decision 2026-12-04) ----------------------------------------

Entry = fakekodi.SourceEntry
FALSE_WORDS = ["false", "FALSE", "Off", "no", "disabled", "0"]


def _methods(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the method of every JSON-RPC call from now on; the fake still answers them.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The methods called, in order; filled as calls are made.
    """
    called: list[str] = []
    answer = xbmc.executeJSONRPC

    def recording(jsonrpccommand: str) -> str:
        """Record the method, then answer as the fake does.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        called.append(json.loads(jsonrpccommand)["method"])
        return answer(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    return called


def test_shared_sources_without_a_lock_are_not_restricted(kodi: fakekodi.State) -> None:
    """Breaks if an ordinary Source (sharing on or absent) is taken for restricted.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("A", ("/data/a/",)), Entry("B", ("/data/b/",), allowsharing=None))

    assert restricted_roots() == frozenset()


def test_kodi_is_not_asked_while_no_source_has_a_lock(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if ``Files.GetSources`` is called although no Source has ``<lockmode>`` (point 5).

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.write_sources(Entry("A", ("/data/a/",)), Entry("B", ("/data/b/",), allowsharing="0"))
    called = _methods(monkeypatch)

    restricted_roots()

    assert called == []


@pytest.mark.parametrize("value", FALSE_WORDS)
def test_a_source_that_is_not_shared_is_restricted(kodi: fakekodi.State, value: str) -> None:
    """Breaks if one of Kodi's false words, in any case, is read as shared.

    Args:
        kodi: The fake Kodi state.
        value: The ``<allowsharing>`` text.
    """
    kodi.write_sources(Entry("A", ("/data/a/",)), Entry("B", ("/data/b/",), allowsharing=value))

    assert restricted_roots() == {"/data/b"}


@pytest.mark.parametrize("value", ["true", "Yes", "maybe", " false "])
def test_any_other_sharing_value_is_shared(kodi: fakekodi.State, value: str) -> None:
    """Breaks if a text Kodi reads as true (anything but its false words) restricts a Source.

    Args:
        kodi: The fake Kodi state.
        value: The ``<allowsharing>`` text.
    """
    kodi.write_sources(Entry("B", ("/data/b/",), allowsharing=value))

    assert restricted_roots() == frozenset()


def test_a_locked_source_is_restricted_until_it_is_unlocked(kodi: fakekodi.State) -> None:
    """Breaks if the lock is read from ``<lockmode>`` alone, or ``Files.GetSources`` is ignored.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("A", ("/data/a/",)), Entry("L", ("/data/l/",), lockmode=True))

    locked = restricted_roots()
    kodi.unlocked_sources.add("L")

    assert (locked, restricted_roots()) == (frozenset({"/data/l"}), frozenset())


def test_an_unlocked_smb_source_with_credentials_is_not_restricted(kodi: fakekodi.State) -> None:
    """Kodi returns SMB paths without user details; breaks if paths are compared as written.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("S", ("smb://user:pw@NAS/사진/",), lockmode=True))
    kodi.unlocked_sources.add("S")

    assert restricted_roots() == frozenset()


def test_a_locked_smb_source_is_restricted_by_its_identity_key(kodi: fakekodi.State) -> None:
    """The restricted root is the identity key: no credentials, host in lower case.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("S", ("smb://user:pw@NAS/사진/",), lockmode=True))

    assert restricted_roots() == {"smb://nas/사진"}


def test_every_part_of_a_locked_multipath_source_is_restricted(kodi: fakekodi.State) -> None:
    """Breaks if only the first part gets the Source's lock.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("M", ("/data/a/", "/data/b/"), lockmode=True))

    assert restricted_roots() == {"/data/a", "/data/b"}


def test_an_unlocked_multipath_source_is_not_restricted(kodi: fakekodi.State) -> None:
    """Kodi returns one encoded ``multipath://``; breaks if it is not split and decoded.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("M", ("/data/a b/", f"/data/{SAJIN_NFC}/"), lockmode=True))
    kodi.unlocked_sources.add("M")

    assert restricted_roots() == frozenset()


def test_an_unlocked_special_path_source_is_not_restricted(kodi: fakekodi.State) -> None:
    """Kodi returns ``special://`` as written; breaks if it is not translated before comparing.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("H", ("special://home/pictures/",), lockmode=True))
    kodi.unlocked_sources.add("H")

    assert restricted_roots() == frozenset()


def test_every_source_with_a_lock_is_restricted_when_kodi_cannot_say(
    kodi: fakekodi.State,
) -> None:
    """Fail closed: breaks if a failed ``Files.GetSources`` lets an unlocked lockmode Source show.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(
        Entry("A", ("/data/a/",)),
        Entry("L", ("/data/l/",), lockmode=True),
        Entry("U", ("/data/u/",), lockmode=True),
    )
    kodi.unlocked_sources.add("U")
    kodi.jsonrpc_errors.add("Files.GetSources")

    assert restricted_roots() == {"/data/l", "/data/u"}


def test_a_root_defined_twice_is_restricted_if_its_locked_definition_is(
    kodi: fakekodi.State,
) -> None:
    """The open twin returns the path; breaks if a path being returned is taken for "unlocked".

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(
        Entry("Open", ("/data/p/",)),
        Entry("Locked", ("/data/q/", "/data/p/"), lockmode=True),
    )

    assert restricted_roots() == {"/data/p", "/data/q"}


def test_a_root_defined_twice_is_not_restricted_once_both_definitions_are_open(
    kodi: fakekodi.State,
) -> None:
    """Breaks if counting the definitions of a root miscounts when every one is returned.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("Open", ("/data/p/",)), Entry("L", ("/data/p/",), lockmode=True))
    kodi.unlocked_sources.add("L")

    assert restricted_roots() == frozenset()


def test_a_root_defined_twice_is_restricted_if_one_definition_is_not_shared(
    kodi: fakekodi.State,
) -> None:
    """Breaks if the first definition's sharing wins, as ``load_sources`` keeps the first.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("A", ("/data/p/",)), Entry("B", ("/data/p",), allowsharing="no"))

    assert restricted_roots() == {"/data/p"}


def test_restricted_roots_log_no_credentials(kodi: fakekodi.State) -> None:
    """Breaks if a returned or written path reaches the log (constitution III).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(Entry("S", ("smb://user:pw@nas/a/",), lockmode=True))
    restricted_roots()
    kodi.jsonrpc_errors.add("Files.GetSources")
    restricted_roots()

    assert [message for message, _ in kodi.log if "pw" in message] == []
