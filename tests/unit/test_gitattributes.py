"""The add-on package leaves out what users do not need (user decision 2026-11-19).

``git archive`` (and a zip made from it) skips every path that ``.gitattributes`` marks
``export-ignore``. These tests run real ``git`` against the repository's own ``.gitattributes``:
a scratch repository holds one file for each dev-only and each add-on path, and the archive made
from it must hold exactly the add-on's files. A last test makes sure that no top-level entry of
this repository is added without a decision: it is either an add-on file or marked.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
from typing import Sequence

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# Files and folders of the repository that a user of the add-on does not need.
_DEV_PATHS = (
    ".claude/settings.json",
    ".specify/memory/constitution.md",
    "specs/001-picturelib/spec.md",
    "tests/unit/test_example.py",
    "tools/perf/measure.py",
    "poc/probe.py",
    "docs/prd.md",
    "AGENTS.md",
    "pyproject.toml",
    ".gitignore",
    ".gitattributes",
)
# What the add-on is made of (research R20: entry points, resources, the license file; and the
# README).
_ADDON_PATHS = (
    "addon.xml",
    "default.py",
    "service.py",
    "context_library.py",
    "context_slideshow.py",
    "README.md",
    "LICENSE.txt",
    "resources/settings.xml",
    "resources/lib/picturelib/entry.py",
    "resources/language/resource.language.en_gb/strings.po",
    "resources/skins/Default/1080i/script-picturelib-albums.xml",
    "resources/skins/Default/media/white.png",
    "resources/data/geonames-cities15000.tsv.gz",
)
# The top-level entries of the add-on. ``icon.png`` and ``fanart.jpg`` are what Kodi's official
# repository asks for; the add-on has neither yet.
_ADDON_TOP_LEVEL = frozenset(
    {
        "addon.xml",
        "default.py",
        "service.py",
        "context_library.py",
        "context_slideshow.py",
        "README.md",
        "LICENSE.txt",
        "icon.png",
        "fanart.jpg",
        "resources",
    }
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(args: Sequence[str], cwd: Path) -> bytes:
    """Run ``git`` without the user's own git configuration.

    Args:
        args: The git arguments.
        cwd: The directory to run in.

    Returns:
        What git wrote to standard output.
    """
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    done = subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)
    return done.stdout


def _archive_names(tmp_path: Path) -> set[str]:
    """Archive a scratch repository that has the repository's ``.gitattributes``.

    Args:
        tmp_path: An empty directory for the scratch repository.

    Returns:
        The file names in ``git archive HEAD``.
    """
    shutil.copy(REPO_ROOT / ".gitattributes", tmp_path / ".gitattributes")
    for name in (*_DEV_PATHS, *_ADDON_PATHS):
        path = tmp_path / name
        if path.exists():
            continue  # the copied .gitattributes must stay as it is
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    _git(["init", "-q"], tmp_path)
    _git(["add", "-A", "-f"], tmp_path)
    _git(
        ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "t"], tmp_path
    )
    with tarfile.open(
        fileobj=io.BytesIO(_git(["archive", "--format=tar", "HEAD"], tmp_path))
    ) as tar:
        return {member.name for member in tar.getmembers() if member.isfile()}


def test_the_package_holds_every_add_on_file_and_nothing_else(tmp_path: Path) -> None:
    """Dev-only files and folders are left out of the archive and the add-on's files stay in."""
    names = _archive_names(tmp_path)

    assert sorted(names) == sorted(_ADDON_PATHS)


def test_every_top_level_entry_is_an_add_on_file_or_left_out_on_purpose() -> None:
    """A new top-level file or folder must be an add-on file or be marked ``export-ignore``."""
    listed = _git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"], REPO_ROOT)
    top = sorted({path.split("/")[0] for path in listed.decode("utf-8").split("\0") if path})
    unknown = [name for name in top if name not in _ADDON_TOP_LEVEL]
    attrs = _git(["check-attr", "export-ignore", "--", *unknown], REPO_ROOT) if unknown else b""
    marked = {
        line.split(": ")[0] for line in attrs.decode("utf-8").splitlines() if line.endswith(": set")
    }

    assert [name for name in unknown if name not in marked] == []
