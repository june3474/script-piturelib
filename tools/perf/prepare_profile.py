"""Lay out a separate Kodi profile for the stage-1 performance PoC (tasks T084, research R19).

The measurement Kodi runs as ``HOME=<root>/home kodi``, so it keeps its profile, ``kodi.log``
(``.kodi/temp/``) and PictureLib's ``MyPictures.db`` (``.kodi/userdata/addon_data/``) below the
root and the user's own ``~/.kodi`` is never touched. Run it with any Python 3.8 or later::

    python3 -I tools/perf/prepare_profile.py /var/tmp/perf-profile --source /media/usb/perf-photos

It writes:

- ``home/.kodi/addons/script.picturelib``: a symlink to the addon (``--addon-dir``, by default
  this repository).
- ``home/.kodi/userdata/guisettings.xml``: debug logging (the ``PERF`` lines are debug level),
  no add-on updates or their notifications, no screensaver. No service is turned on:
  ``measure.py`` talks to Kodi's TCP JSON-RPC server (port 9090, on by default).
- ``home/.kodi/userdata/sources.xml``: one picture Source, ``perf``, at ``--source`` (the tree
  that ``make_library.py`` wrote).
- ``env.sh`` (mode 0600): ``KODI_HOST``, ``KODI_PORT`` and ``KODI_TRANSPORT`` for ``measure.py``
  (``localhost``, ``9090``, ``tcp``); source it with ``. <root>/env.sh``.
- ``run-kodi.sh``: starts Kodi with the profile; arguments such as ``--windowed`` are passed on.
  It keeps the caller's ``XAUTHORITY`` and otherwise uses ``~/.Xauthority`` of the home this
  tool ran in (with ``HOME`` changed, X would look in the profile's home).

The root must be missing (its parent must exist) or empty. ``--force`` replaces an earlier output
of this tool, recognised by its marker file :data:`MARKER`; any other non-empty directory is
refused and left alone. Nothing is written outside the root.

This tool is not packaged and the addon does not import it.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from pathlib import Path
from typing import Sequence
from xml.sax.saxutils import escape

MARKER = ".picturelib-perf-profile.json"
ADDON_ID = "script.picturelib"
REPOSITORY = Path(__file__).resolve().parents[2]
"""The addon root: this file is ``tools/perf/prepare_profile.py`` in it."""


class OutputNotEmpty(Exception):
    """The profile root holds files that this run must not replace."""


def guisettings_xml() -> str:
    """Build ``guisettings.xml`` in the Kodi 21 format (``<settings version="2">``).

    Returns:
        The file text.
    """
    settings = (
        ("debug.showloginfo", "true"),
        ("general.addonupdates", "2"),
        ("general.addonnotifications", "false"),
        ("screensaver.mode", ""),
    )
    lines = [f'    <setting id="{key}">{escape(value)}</setting>' for key, value in settings]
    return '<settings version="2">\n' + "\n".join(lines) + "\n</settings>\n"


def sources_xml(source: Path) -> str:
    """Build ``sources.xml`` with one picture Source, ``perf``.

    Args:
        source: The Source root, absolute.

    Returns:
        The file text; the path ends in exactly one ``/``, as Kodi writes it.
    """
    path = escape(str(source).rstrip("/") + "/")
    return (
        "<sources>\n"
        "    <pictures>\n"
        '        <default pathversion="1"></default>\n'
        "        <source>\n"
        "            <name>perf</name>\n"
        f'            <path pathversion="1">{path}</path>\n'
        "            <allowsharing>true</allowsharing>\n"
        "        </source>\n"
        "    </pictures>\n"
        "</sources>\n"
    )


def env_sh() -> str:
    """Build ``env.sh``: the connection that ``tools/perf/measure.py`` reads from the environment.

    Returns:
        The POSIX shell text: Kodi's TCP JSON-RPC server on this machine.
    """
    return "export KODI_HOST=localhost\nexport KODI_PORT=9090\nexport KODI_TRANSPORT=tcp\n"


def run_kodi_sh(home: Path, xauthority: Path) -> str:
    """Build ``run-kodi.sh``, which starts Kodi with the profile's home.

    Args:
        home: The profile's home directory (Kodi uses ``$HOME/.kodi``).
        xauthority: The X authority file to use when the caller has no ``XAUTHORITY``.

    Returns:
        The POSIX shell text.
    """
    return (
        "#!/bin/sh\n"
        "# Starts Kodi with the PictureLib measurement profile (tools/perf/prepare_profile.py).\n"
        "# Kodi keeps everything in the profile's home; the user's own ~/.kodi is left untouched.\n"
        f"fallback_xauthority={shlex.quote(str(xauthority))}\n"
        f"export HOME={shlex.quote(str(home))}\n"
        'export XAUTHORITY="${XAUTHORITY:-$fallback_xauthority}"\n'
        'export DISPLAY="${DISPLAY:-:0}"\n'
        'exec kodi "$@"\n'
    )


def _write_private(path: Path, text: str) -> None:
    """Write a new file that only its owner can read, never readable by others meanwhile.

    Args:
        path: The file; it must not exist.
        text: The content.
    """
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(descriptor, "w", encoding="utf-8") as file:
        file.write(text)


def _check_inputs(source: Path, addon_dir: Path) -> None:
    """Check the Source root and the addon directory before anything is written.

    Args:
        source: The picture Source root.
        addon_dir: The addon directory to link.

    Raises:
        ValueError: If the Source is not a directory or the addon directory has no ``addon.xml``.
    """
    if not source.is_dir():
        raise ValueError(f"--source {source} is not a directory")
    if not (addon_dir / "addon.xml").is_file():
        raise ValueError(f"--addon-dir {addon_dir} has no addon.xml")


def _prepare_root(root: Path, force: bool) -> None:
    """Make the root ready: create it, or clear an earlier output of this tool.

    Args:
        root: The profile root.
        force: Whether an earlier output of this tool may be replaced.

    Raises:
        OutputNotEmpty: If the directory holds files this run must not replace.
        OSError: If the root's parent does not exist or the root is not a directory.
    """
    if root.is_dir() and any(root.iterdir()):
        if not (force and (root / MARKER).is_file()):
            hint = " (--force replaces only an earlier output of this tool)" if force else ""
            raise OutputNotEmpty(f"{root} is not empty{hint}")
        shutil.rmtree(root)
    root.mkdir(exist_ok=True)


def prepare(root: Path, source: Path, addon_dir: Path, force: bool = False) -> None:
    """Write the profile into a missing or empty directory.

    Args:
        root: The profile root; its parent must exist.
        source: The picture Source root.
        addon_dir: The addon directory to link.
        force: Replace an earlier output of this tool in ``root``.

    Raises:
        ValueError: If the Source or the addon directory cannot be used.
        OutputNotEmpty: If ``root`` holds files this run must not replace.
        OSError: If ``root`` cannot be created.
    """
    _check_inputs(source, addon_dir)
    root = root.resolve()
    _prepare_root(root, force)
    userdata = root / "home" / ".kodi" / "userdata"
    addons = root / "home" / ".kodi" / "addons"
    userdata.mkdir(parents=True)
    addons.mkdir(parents=True)
    (addons / ADDON_ID).symlink_to(addon_dir.resolve(), target_is_directory=True)
    (userdata / "guisettings.xml").write_text(guisettings_xml(), encoding="utf-8")
    (userdata / "sources.xml").write_text(sources_xml(source.resolve()), encoding="utf-8")
    _write_private(root / "env.sh", env_sh())
    xauthority = Path.home() / ".Xauthority"
    (root / "run-kodi.sh").write_text(run_kodi_sh(root / "home", xauthority), encoding="utf-8")
    (root / "run-kodi.sh").chmod(0o755)
    marker = {"tool": "tools/perf/prepare_profile.py", "version": 1}
    (root / MARKER).write_text(json.dumps(marker) + "\n", encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        The parser.
    """
    parser = argparse.ArgumentParser(description="Lay out the PictureLib measurement profile.")
    parser.add_argument("root", type=Path, help="a missing or empty directory to write into")
    parser.add_argument("--source", type=Path, required=True, help="the picture Source root")
    parser.add_argument(
        "--addon-dir",
        type=Path,
        default=REPOSITORY,
        help="the addon directory to link, default this repository",
    )
    parser.add_argument(
        "--force", action="store_true", help="replace an earlier output of this tool"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Lay out the profile the arguments ask for and report it.

    Args:
        argv: The arguments; ``None`` reads ``sys.argv``.

    Returns:
        0 when written; 1 when the Source, the addon directory or the root cannot be used. A
        missing ``--source`` is a usage error (``SystemExit`` with status 2).
    """
    arguments = _parser().parse_args(argv)
    try:
        prepare(arguments.root, arguments.source, arguments.addon_dir, arguments.force)
    except (ValueError, OutputNotEmpty, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    root = arguments.root.resolve()
    print(f"Profile written to {root}\nNext steps:")
    print(f"  . {shlex.quote(str(root / 'env.sh'))}    (in the shell that runs measure.py)")
    print(f"  {shlex.quote(str(root / 'run-kodi.sh'))}    (starts Kodi; add --windowed if wanted)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
