"""Tests for ``tools/perf/prepare_profile.py``, the measurement Kodi profile (tasks T084, R19).

The tool writes into a fresh ``tmp_path``. ``HOME`` is pointed at an empty directory in every
test, so the tests show that the real home (and its ``~/.kodi``) is never written. Generated
files are checked by what reads them: XML through ElementTree, the shell scripts through
``sh``, with a fake ``kodi`` first on ``PATH``.
"""

from __future__ import annotations

import contextlib
import os
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterator

import pytest

from tools.perf import measure, prepare_profile

REPOSITORY = Path(__file__).resolve().parents[2]
PREPARE_PROFILE = REPOSITORY / "tools" / "perf" / "prepare_profile.py"
PROFILE_FILES = (
    ".picturelib-perf-profile.json",
    "env.sh",
    "run-kodi.sh",
    "home/.kodi/userdata/guisettings.xml",
    "home/.kodi/userdata/sources.xml",
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ``HOME`` at an empty directory, standing in for the user's real home.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: Sets the environment variable for this test only.

    Returns:
        The stand-in home directory.
    """
    path = tmp_path / "realhome"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """Make a picture Source root directory.

    Args:
        tmp_path: pytest's per-test directory.

    Returns:
        The directory.
    """
    path = tmp_path / "photos"
    path.mkdir()
    return path


@pytest.fixture
def addon(tmp_path: Path) -> Path:
    """Make an addon directory with an ``addon.xml``.

    Args:
        tmp_path: pytest's per-test directory.

    Returns:
        The directory.
    """
    path = tmp_path / "addon"
    path.mkdir()
    (path / "addon.xml").write_text("<addon/>\n", encoding="utf-8")
    return path


def _prepare(root: Path, source: Path | str, addon: Path, *options: str) -> int:
    """Run the tool's ``main`` with a Source and an addon directory.

    Args:
        root: The profile root.
        source: The ``--source`` directory; a string is passed exactly as given.
        addon: The ``--addon-dir`` directory.
        *options: More arguments, such as ``--force``.

    Returns:
        The exit status.
    """
    argv = [str(root), "--source", str(source), "--addon-dir", str(addon), *options]
    return prepare_profile.main(argv)


# --- the layout -------------------------------------------------------------------------------


@pytest.mark.usefixtures("home")
def test_profile_has_every_file(tmp_path: Path, source: Path, addon: Path) -> None:
    """The marker, both scripts and both Kodi settings files are written below the root.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    assert _prepare(root, source, addon) == 0

    assert [name for name in PROFILE_FILES if not (root / name).is_file()] == []


@pytest.mark.usefixtures("home")
def test_addon_folder_links_to_the_addon_directory(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """``home/.kodi/addons/script.picturelib`` is a symlink to the addon, not a copy.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    _prepare(root, source, addon)

    link = root / "home" / ".kodi" / "addons" / "script.picturelib"
    assert link.is_symlink()
    assert link.resolve() == addon.resolve()
    assert (link / "addon.xml").read_text(encoding="utf-8") == "<addon/>\n"


# --- guisettings.xml --------------------------------------------------------------------------


def _settings(root: Path) -> list[tuple[str, str]]:
    """Parse the profile's ``guisettings.xml`` the way Kodi 21 reads it.

    Args:
        root: The profile root.

    Returns:
        ``(id, value)`` per ``<setting>``, in file order; an empty element is ``""``.
    """
    tree = ET.parse(root / "home" / ".kodi" / "userdata" / "guisettings.xml")
    settings = tree.getroot()
    assert (settings.tag, settings.attrib) == ("settings", {"version": "2"})
    assert all(set(setting.attrib) == {"id"} for setting in settings)
    return [(setting.attrib["id"], setting.text or "") for setting in settings]


@pytest.mark.usefixtures("home")
def test_guisettings_has_exactly_the_measurement_settings(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """Debug log, no add-on updates or their notifications, no screensaver; nothing else.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    _prepare(root, source, addon)

    assert sorted(_settings(root)) == [
        ("debug.showloginfo", "true"),
        ("general.addonnotifications", "false"),
        ("general.addonupdates", "2"),
        ("screensaver.mode", ""),
    ]


@pytest.mark.usefixtures("home")
def test_guisettings_turns_on_no_service(tmp_path: Path, source: Path, addon: Path) -> None:
    """No ``services.*`` setting (web server and others stay at Kodi's defaults: off on 8080).

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    _prepare(root, source, addon)

    assert [key for key, _ in _settings(root) if key.startswith("services.")] == []


# --- env.sh -----------------------------------------------------------------------------------


def _sourced_kodi_variables(root: Path) -> dict[str, str]:
    """Source ``env.sh`` in ``sh`` without inherited ``KODI_*`` and read every ``KODI_*`` back.

    Args:
        root: The profile root.

    Returns:
        The exported ``KODI_*`` variables and their values.
    """
    result = subprocess.run(
        ["sh", "-c", '. "$1" && env', "sh", str(root / "env.sh")],
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        check=True,
    )
    pairs = (line.partition("=") for line in result.stdout.decode("utf-8").splitlines())
    return {name: value for name, _, value in pairs if name.startswith("KODI_")}


@contextlib.contextmanager
def _umask(mask: int) -> Iterator[None]:
    """Set the process umask for a block.

    Args:
        mask: The umask.

    Yields:
        Nothing; the old umask is back after the block.
    """
    old = os.umask(mask)
    try:
        yield
    finally:
        os.umask(old)


@pytest.mark.usefixtures("home")
def test_env_sh_sets_the_tcp_connection_and_nothing_else(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """Exactly ``KODI_HOST``, ``KODI_PORT`` and ``KODI_TRANSPORT``: no user, no password.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    _prepare(root, source, addon)

    assert _sourced_kodi_variables(root) == {
        "KODI_HOST": "localhost",
        "KODI_PORT": "9090",
        "KODI_TRANSPORT": "tcp",
    }


@pytest.mark.usefixtures("home")
def test_env_sh_points_measure_at_kodis_tcp_server(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """``measure.py`` run in a shell that sourced ``env.sh`` talks TCP to ``localhost:9090``.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"
    _prepare(root, source, addon)

    arguments = measure.parse_args(["probe"], _sourced_kodi_variables(root))

    assert (arguments.transport, arguments.host, arguments.port) == ("tcp", "localhost", 9090)
    assert measure.describe(arguments) == "Kodi JSON-RPC tcp://localhost:9090"


@pytest.mark.usefixtures("home")
def test_env_sh_is_readable_by_its_owner_only(tmp_path: Path, source: Path, addon: Path) -> None:
    """``env.sh`` is mode 0600 even when the umask would allow everyone.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    with _umask(0):
        _prepare(root, source, addon)

    assert stat.S_IMODE((root / "env.sh").stat().st_mode) == 0o600


# --- run-kodi.sh ------------------------------------------------------------------------------

FAKE_KODI = '#!/bin/sh\nprintf "%s\\0" "$HOME" "$XAUTHORITY" "$DISPLAY" "$@"\n'
"""Stands in for ``kodi``: prints what Kodi would see, NUL-separated."""


def _run_kodi(root: Path, bin_dir: Path, environ: dict[str, str], *args: str) -> list[str]:
    """Run ``run-kodi.sh`` with a fake ``kodi`` first on ``PATH``.

    Args:
        root: The profile root.
        bin_dir: A directory for the fake ``kodi``.
        environ: The caller's environment, besides ``PATH``.
        *args: Arguments for ``run-kodi.sh``.

    Returns:
        ``HOME``, ``XAUTHORITY`` and ``DISPLAY`` as the fake ``kodi`` saw them, then its arguments.
    """
    bin_dir.mkdir()
    (bin_dir / "kodi").write_text(FAKE_KODI, encoding="utf-8")
    (bin_dir / "kodi").chmod(0o755)
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    result = subprocess.run(
        [str(root / "run-kodi.sh"), *args],
        env={**environ, "PATH": path},
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8").split("\0")[:-1]


@pytest.mark.usefixtures("home")
def test_run_kodi_is_executable_whatever_the_umask(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """``run-kodi.sh`` is mode 0755 even under a private umask (0077, new files 0600).

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    with _umask(0o077):
        _prepare(root, source, addon)

    assert stat.S_IMODE((root / "run-kodi.sh").stat().st_mode) == 0o755


@pytest.mark.usefixtures("home")
def test_run_kodi_starts_kodi_in_the_profile_home_with_its_arguments(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """Kodi gets ``HOME=<root>/home`` (a path with a space and Hangul) and every argument as is.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "측정 프로필"
    _prepare(root, source, addon)
    caller = {"HOME": "/home/someone", "XAUTHORITY": "/x", "DISPLAY": ":1"}

    seen = _run_kodi(root, tmp_path / "bin", caller, "--windowed", "two words")

    assert seen[0] == f"{tmp_path}/측정 프로필/home"
    assert seen[3:] == ["--windowed", "two words"]


@pytest.mark.usefixtures("home")
def test_run_kodi_keeps_the_callers_xauthority_and_display(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """A session's temporary ``XAUTHORITY`` and its ``DISPLAY`` reach Kodi unchanged.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"
    _prepare(root, source, addon)
    caller = {"HOME": "/home/someone", "XAUTHORITY": "/tmp/xauth_AbC123", "DISPLAY": ":1"}

    seen = _run_kodi(root, tmp_path / "bin", caller)

    assert seen[1:3] == ["/tmp/xauth_AbC123", ":1"]


def test_run_kodi_falls_back_to_the_xauthority_of_the_preparing_home(
    tmp_path: Path, home: Path, source: Path, addon: Path
) -> None:
    """Without ``XAUTHORITY``: ``~/.Xauthority`` of the home the tool ran in, and display ``:0``.

    Not the home ``run-kodi.sh`` is started from, nor the profile home it switches to.

    Args:
        tmp_path: pytest's per-test directory.
        home: The home directory while the tool runs.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"
    _prepare(root, source, addon)

    seen = _run_kodi(root, tmp_path / "bin", {"HOME": "/home/someone-else"})

    assert seen[1:3] == [f"{tmp_path}/realhome/.Xauthority", ":0"]


@pytest.mark.usefixtures("home")
def test_relative_root_gives_an_absolute_kodi_home(
    tmp_path: Path, source: Path, addon: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``run-kodi.sh`` works from any directory although the root was given relative.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
        monkeypatch: Changes the working directory for this test only.
    """
    monkeypatch.chdir(tmp_path)
    _prepare(Path("profile"), source, addon)
    monkeypatch.chdir("/")

    seen = _run_kodi(tmp_path / "profile", tmp_path / "bin", {})

    assert seen[0] == f"{tmp_path}/profile/home"


# --- sources.xml ------------------------------------------------------------------------------


def _picture_sources(root: Path) -> list[ET.Element]:
    """Parse the profile's ``sources.xml`` and return its picture Sources.

    Args:
        root: The profile root.

    Returns:
        The ``<source>`` elements below ``<pictures>``.
    """
    sources = ET.parse(root / "home" / ".kodi" / "userdata" / "sources.xml").getroot()
    assert sources.tag == "sources"
    return sources.findall("./pictures/source")


@pytest.mark.usefixtures("home")
def test_sources_xml_has_one_picture_source_named_perf(
    tmp_path: Path, source: Path, addon: Path
) -> None:
    """One shareable picture Source ``perf`` at the Source root, and an empty default.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"

    _prepare(root, source, addon)

    sources = ET.parse(root / "home" / ".kodi" / "userdata" / "sources.xml").getroot()
    default = sources.find("./pictures/default")
    assert default is not None
    assert (default.attrib, default.text) == ({"pathversion": "1"}, None)
    [perf] = _picture_sources(root)
    path = perf.find("path")
    assert path is not None
    assert (perf.findtext("name"), perf.findtext("allowsharing")) == ("perf", "true")
    assert (path.attrib, path.text) == ({"pathversion": "1"}, f"{tmp_path}/photos/")


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize(
    ("folder", "given", "expected"),
    [
        ("photos", "{tmp}/photos/", "{tmp}/photos/"),
        ("photos", "{tmp}/photos//", "{tmp}/photos/"),
        ("photos", "photos", "{tmp}/photos/"),
        ("photos", "{tmp}/photos/../photos", "{tmp}/photos/"),
        ("a&b <c>", "{tmp}/a&b <c>", "{tmp}/a&b <c>/"),
        ("사진 모음", "{tmp}/사진 모음", "{tmp}/사진 모음/"),
    ],
)
def test_source_path_is_absolute_with_one_trailing_slash(
    tmp_path: Path,
    addon: Path,
    monkeypatch: pytest.MonkeyPatch,
    folder: str,
    given: str,
    expected: str,
) -> None:
    """Kodi's form of the path: absolute, resolved, one ``/`` at the end, characters unchanged.

    Args:
        tmp_path: pytest's per-test directory.
        addon: The addon directory.
        monkeypatch: Changes the working directory for this test only.
        folder: The Source folder to create below ``tmp_path``.
        given: The ``--source`` value; ``{tmp}`` is ``tmp_path``.
        expected: The ``<path>`` text; ``{tmp}`` is ``tmp_path``.
    """
    (tmp_path / folder).mkdir()
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "profile"

    _prepare(root, given.format(tmp=tmp_path), addon)

    [perf] = _picture_sources(root)
    assert perf.findtext("path") == expected.format(tmp=tmp_path)


# --- refusals and --force ---------------------------------------------------------------------


def _snapshot(directory: Path) -> dict[str, bytes]:
    """Record every file below a directory.

    Args:
        directory: The directory.

    Returns:
        Content by path relative to it.
    """
    files = (path for path in directory.rglob("*") if path.is_file())
    return {str(path.relative_to(directory)): path.read_bytes() for path in files}


def _one_error_line(capsys: pytest.CaptureFixture[str]) -> str:
    """Read what the tool printed for a refusal: nothing on stdout, one line on stderr.

    Args:
        capsys: Captures the tool's output.

    Returns:
        The error line.
    """
    printed = capsys.readouterr()
    assert printed.out == ""
    assert len(printed.err.splitlines()) == 1
    return printed.err


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("force", [[], ["--force"]])
@pytest.mark.parametrize("name", ["mine.jpg", ".picturelib-perf.json"])
def test_non_empty_root_without_the_marker_is_refused_and_left_alone(
    tmp_path: Path,
    source: Path,
    addon: Path,
    capsys: pytest.CaptureFixture[str],
    force: list[str],
    name: str,
) -> None:
    """Someone's files, or a ``make_library`` photo tree, are not replaced, even with ``--force``.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
        capsys: Captures the tool's output.
        force: The extra arguments.
        name: The file already in the root.
    """
    root = tmp_path / "profile"
    root.mkdir()
    (root / name).write_bytes(b"keep")

    assert _prepare(root, source, addon, *force) == 1

    assert "not empty" in _one_error_line(capsys)
    assert _snapshot(root) == {name: b"keep"}


@pytest.mark.usefixtures("home")
def test_rerun_without_force_keeps_the_earlier_profile(
    tmp_path: Path, source: Path, addon: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A second run into the same root (another Source) fails; the first profile stays.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
        capsys: Captures the tool's output.
    """
    root = tmp_path / "profile"
    _prepare(root, source, addon)
    before = _snapshot(root)
    capsys.readouterr()

    (tmp_path / "other").mkdir()

    assert _prepare(root, tmp_path / "other", addon) == 1

    assert "not empty" in _one_error_line(capsys)
    assert _snapshot(root) == before


@pytest.mark.usefixtures("home")
def test_force_replaces_an_earlier_profile(tmp_path: Path, source: Path, addon: Path) -> None:
    """``--force`` over this tool's output: new Source, old files gone, linked addon intact.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
    """
    root = tmp_path / "profile"
    _prepare(root, source, addon)
    (root / "home" / ".kodi" / "temp").mkdir()
    (root / "home" / ".kodi" / "temp" / "kodi.log").write_text("old run\n", encoding="utf-8")
    (tmp_path / "other").mkdir()

    assert _prepare(root, tmp_path / "other", addon, "--force") == 0

    assert [perf.findtext("path") for perf in _picture_sources(root)] == [f"{tmp_path}/other/"]
    assert not (root / "home" / ".kodi" / "temp").exists()
    assert _snapshot(addon) == {"addon.xml": b"<addon/>\n"}


@pytest.mark.usefixtures("home")
def test_missing_source_option_is_a_usage_error(tmp_path: Path, addon: Path) -> None:
    """``--source`` is required (exit status 2); nothing is created.

    Args:
        tmp_path: pytest's per-test directory.
        addon: The addon directory.
    """
    with pytest.raises(SystemExit) as exit_info:
        prepare_profile.main([str(tmp_path / "profile"), "--addon-dir", str(addon)])

    assert exit_info.value.code == 2
    assert not (tmp_path / "profile").exists()


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("kind", ["missing", "file"])
def test_source_that_is_not_a_directory_is_refused(
    tmp_path: Path, addon: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    """A missing Source or a file is an error naming it; no profile is created.

    Args:
        tmp_path: pytest's per-test directory.
        addon: The addon directory.
        capsys: Captures the tool's output.
        kind: What the ``--source`` path is.
    """
    given = tmp_path / "사진"
    if kind == "file":
        given.write_bytes(b"not a folder")

    assert _prepare(tmp_path / "profile", given, addon) == 1

    assert str(given) in _one_error_line(capsys)
    assert not (tmp_path / "profile").exists()


@pytest.mark.usefixtures("home")
def test_addon_dir_without_addon_xml_is_refused(
    tmp_path: Path, source: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A folder that is not an addon is not linked; no profile is created.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        capsys: Captures the tool's output.
    """
    not_addon = tmp_path / "not-addon"
    not_addon.mkdir()

    assert _prepare(tmp_path / "profile", source, not_addon) == 1

    assert "addon.xml" in _one_error_line(capsys)
    assert not (tmp_path / "profile").exists()


@pytest.mark.usefixtures("home")
def test_root_whose_parent_is_missing_is_refused(
    tmp_path: Path, source: Path, addon: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The tool does not create folders above the root.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
        capsys: Captures the tool's output.
    """
    assert _prepare(tmp_path / "missing" / "profile", source, addon) == 1

    assert "missing" in _one_error_line(capsys)
    assert not (tmp_path / "missing").exists()


@pytest.mark.usefixtures("home")
def test_root_that_is_a_file_is_refused_and_left_alone(
    tmp_path: Path, source: Path, addon: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file in place of the root is an error, not a traceback, and keeps its content.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
        capsys: Captures the tool's output.
    """
    (tmp_path / "profile").write_bytes(b"keep")

    assert _prepare(tmp_path / "profile", source, addon) == 1

    assert "profile" in _one_error_line(capsys)
    assert (tmp_path / "profile").read_bytes() == b"keep"


# --- the run as a whole -----------------------------------------------------------------------


def test_nothing_is_written_outside_the_root(
    tmp_path: Path, home: Path, source: Path, addon: Path
) -> None:
    """The home the tool runs in (standing in for ``~/.kodi``'s), the Source and the addon stay.

    Args:
        tmp_path: pytest's per-test directory.
        home: The home directory while the tool runs.
        source: The Source directory.
        addon: The addon directory.
    """
    (source / "IMG_00001.jpg").write_bytes(b"jpeg")
    before = sorted(str(path) for path in tmp_path.rglob("*"))

    _prepare(tmp_path / "profile", source, addon)

    after = sorted(str(path) for path in tmp_path.rglob("*") if "profile" not in path.parts)
    assert after == before
    assert list(home.iterdir()) == []
    assert _snapshot(source) == {"IMG_00001.jpg": b"jpeg"}


@pytest.mark.usefixtures("home")
def test_summary_gives_the_two_next_steps(
    tmp_path: Path, source: Path, addon: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stdout says to source ``env.sh`` for ``measure.py`` and to start ``run-kodi.sh``.

    Args:
        tmp_path: pytest's per-test directory.
        source: The Source directory.
        addon: The addon directory.
        capsys: Captures the tool's output.
    """
    _prepare(tmp_path / "profile", source, addon)

    out = capsys.readouterr().out
    assert f". {tmp_path}/profile/env.sh" in out
    assert f"{tmp_path}/profile/run-kodi.sh" in out


def test_runs_as_an_isolated_script_linking_this_repository(
    tmp_path: Path, home: Path, source: Path
) -> None:
    """``python -I tools/perf/prepare_profile.py ROOT --source DIR`` links the repository.

    Args:
        tmp_path: pytest's per-test directory.
        home: The home directory while the tool runs.
        source: The Source directory.
    """
    root = tmp_path / "profile"

    result = subprocess.run(
        [sys.executable, "-I", str(PREPARE_PROFILE), str(root), "--source", str(source)],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(home)},
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    link = root / "home" / ".kodi" / "addons" / "script.picturelib"
    assert link.resolve() == REPOSITORY
