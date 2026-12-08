"""Guard test for the layer rules of plan.md "Structure Decision" (tasks T014).

Checked by parsing every module under ``resources/lib/picturelib`` (no import is executed):

- ``xbmc*`` modules are imported only in ``kodi/``.
- ``sqlite3`` is imported only in ``storage/``.
- ``domain/`` imports none of ``kodi``, ``storage``, ``library``, ``lookup``, ``ui``.
- ``ui/`` and ``lookup/`` contain no string literal with ``SELECT ``, ``INSERT ``, ``UPDATE ``, or
  ``DELETE `` (docstrings excepted): SQL is built only in ``storage/``.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterator

import pytest

PICTURELIB = Path(__file__).resolve().parents[2] / "resources" / "lib" / "picturelib"
DOMAIN_FORBIDDEN = ("kodi", "storage", "library", "lookup", "ui")
SQL_KEYWORDS = ("SELECT ", "INSERT ", "UPDATE ", "DELETE ")


def _imported_modules(tree: ast.Module, package: list[str]) -> Iterator[str]:
    """List the dotted names a module imports, with relative imports made absolute.

    For ``from a import b`` both ``a`` and ``a.b`` are listed, since ``b`` may be a module.

    Args:
        tree: The parsed module.
        package: The dotted parts of the module's package, such as ``["picturelib", "domain"]``.

    Yields:
        Imported dotted names.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            yield module
            yield from (f"{module}.{alias.name}" for alias in node.names)


def _docstring_nodes(tree: ast.Module) -> set[int]:
    """Find the string nodes that are docstrings.

    Args:
        tree: The parsed module.

    Returns:
        The ``id`` of each docstring constant node.
    """
    owners = [tree] + [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    found = set()
    for owner in owners:
        first = owner.body[0] if owner.body else None
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
            found.add(id(first.value))
    return found


def _sql_literals(tree: ast.Module) -> Iterator[str]:
    """List string literals (including f-string parts) that contain SQL keywords.

    Args:
        tree: The parsed module.

    Yields:
        The offending literals.
    """
    docstrings = _docstring_nodes(tree)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and any(keyword in node.value for keyword in SQL_KEYWORDS)
        ):
            yield node.value


def _import_violations(layer: str, imports: list[str]) -> Iterator[str]:
    """Check one module's imports against the layer rules.

    Args:
        layer: The module's layer (first folder under ``picturelib``; empty at the top).
        imports: The dotted names it imports.

    Yields:
        One description per broken rule.
    """
    for name in imports:
        top = name.split(".")[0]
        if top.startswith("xbmc") and layer != "kodi":
            yield f"imports {name} outside kodi/"
        if top == "sqlite3" and layer != "storage":
            yield f"imports {name} outside storage/"
        if layer == "domain" and any(
            name == f"picturelib.{other}" or name.startswith(f"picturelib.{other}.")
            for other in DOMAIN_FORBIDDEN
        ):
            yield f"domain/ imports {name}"


def violations(root: Path) -> list[str]:
    """Find every layer rule broken under a ``picturelib`` package folder.

    Args:
        root: The ``picturelib`` folder.

    Returns:
        ``"<relative path>: <rule>"`` per violation, sorted.
    """
    found = set()
    for path in root.rglob("*.py"):
        relative = path.relative_to(root)
        layer = relative.parts[0] if len(relative.parts) > 1 else ""
        package = ["picturelib", *relative.parts[:-1]]
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for problem in _import_violations(layer, list(_imported_modules(tree, package))):
            found.add(f"{relative.as_posix()}: {problem}")
        if layer in ("ui", "lookup"):
            for literal in _sql_literals(tree):
                found.add(f"{relative.as_posix()}: SQL literal {literal!r}")
    return sorted(found)


def test_addon_package_follows_the_layer_rules() -> None:
    """The real package breaks no layer rule."""
    assert violations(PICTURELIB) == []


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("ui/albums.py", "import xbmcgui\n"),
        ("entry.py", "from xbmc import Monitor\n"),
        ("library/scan.py", "import sqlite3\n"),
        ("domain/smart.py", "from ..storage import db\n"),
        ("domain/smart.py", "from .. import kodi\n"),
        ("domain/smart.py", "from picturelib.ui import common\n"),
        ("domain/smart.py", "import picturelib.library.scan\n"),
        ("lookup/v1.py", 'QUERY = "SELECT id FROM album"\n'),
        ("ui/albums.py", 'def f(t: str) -> str:\n    return f"DELETE FROM {t}"\n'),
    ],
)
def test_planted_violation_is_reported(tmp_path: Path, module: str, source: str) -> None:
    """Each kind of violation, planted in a scratch package, is reported for its file.

    Args:
        tmp_path: pytest's per-test directory, used as the scratch ``picturelib`` folder.
        module: The planted module's path under ``picturelib``.
        source: The planted module's code.
    """
    path = tmp_path / module
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")

    found = violations(tmp_path)

    assert len(found) >= 1
    assert all(problem.startswith(f"{module}: ") for problem in found)


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("kodi/ui.py", "import xbmcgui\nfrom xbmcvfs import translatePath\n"),
        ("storage/db.py", 'import sqlite3\nQ = "SELECT 1"\n'),
        ("domain/smart.py", "from . import names\nfrom .paths import identity_key\n"),
        ("library/scan.py", "from ..storage import db\nfrom ..kodi import vfs\n"),
        ("ui/albums.py", '"""Asks before DELETE of an album."""\nLABEL = "Select album"\n'),
    ],
)
def test_allowed_code_is_not_reported(tmp_path: Path, module: str, source: str) -> None:
    """Imports and strings the rules allow produce no report.

    Args:
        tmp_path: pytest's per-test directory, used as the scratch ``picturelib`` folder.
        module: The module's path under ``picturelib``.
        source: The module's code.
    """
    path = tmp_path / module
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")

    assert violations(tmp_path) == []
