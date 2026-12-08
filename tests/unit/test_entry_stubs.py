"""Tests for the four Kodi entry-point stubs at the repository root (tasks T006).

Kodi runs each stub as ``__main__`` with ``__file__`` set to the stub's real path
(``CPythonInvoker::execute`` in Kodi 20.5). A stub must put ``resources/lib`` on ``sys.path`` and
hand over to its ``picturelib.entry`` function without logic of its own, so that every behaviour
lives in the package where the fakes can test it.
"""

from __future__ import annotations

import ast
import functools
import importlib
import runpy
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

STUBS = [
    ("default.py", "run_default"),
    ("service.py", "run_service"),
    ("context_library.py", "run_context_library"),
    ("context_slideshow.py", "run_context_slideshow"),
]


def _dotted(node: ast.expr) -> str:
    """Render a name or attribute chain such as ``sys.path.insert``.

    Args:
        node: The expression to render.

    Returns:
        The dotted name, or ``"?"`` for any other expression.
    """
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return "?"


def _describe(statement: ast.stmt) -> str:
    """Summarise a top-level statement for comparison.

    Args:
        statement: A module-level statement.

    Returns:
        ``from <module> import <names>`` for imports from a module, ``<callee>(<n> args)`` for a
        bare call, and the node type name for anything else.
    """
    if isinstance(statement, ast.ImportFrom):
        names = ", ".join(alias.name for alias in statement.names)
        return f"from {statement.module} import {names}"
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        call = statement.value
        return f"{_dotted(call.func)}({len(call.args) + len(call.keywords)} args)"
    return type(statement).__name__


def _imports_outside_package(statement: ast.stmt) -> bool:
    """Tell whether a statement only imports modules other than ``picturelib``.

    Args:
        statement: A module-level statement.

    Returns:
        True for an import that does not touch ``picturelib``.
    """
    if isinstance(statement, ast.Import):
        return all(not alias.name.startswith("picturelib") for alias in statement.names)
    if isinstance(statement, ast.ImportFrom):
        return not (statement.module or "").startswith("picturelib")
    return False


def _logic_statements(stub: str) -> list[str]:
    """Describe a stub's statements other than its docstring and non-package imports.

    Args:
        stub: The stub's file name at the repository root.

    Returns:
        The described statements in order.
    """
    tree = ast.parse((REPO_ROOT / stub).read_text(encoding="utf-8"))
    body = tree.body[1:] if ast.get_docstring(tree) is not None else tree.body
    return [_describe(s) for s in body if not _imports_outside_package(s)]


@pytest.fixture
def entry_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace ``picturelib.entry`` with a recorder and isolate ``sys.path``.

    The real entry functions start Kodi work (the service loop, dialogs), which a stub test must
    not run. The recorder defines all four functions, so a stub calling the wrong one is recorded
    rather than failing on import.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The names of the entry functions called, in call order.
    """
    calls: list[str] = []
    recorder = types.ModuleType("picturelib.entry")
    for _, function in STUBS:
        setattr(recorder, function, functools.partial(calls.append, function))
    monkeypatch.setitem(sys.modules, "picturelib.entry", recorder)
    monkeypatch.setattr(sys, "path", list(sys.path))
    return calls


@pytest.mark.parametrize(("stub", "function"), STUBS)
def test_entry_module_defines_stub_target(stub: str, function: str) -> None:
    """``picturelib.entry`` defines the function each stub hands over to.

    Args:
        stub: The stub's file name.
        function: The entry function the stub calls.
    """
    entry = importlib.import_module("picturelib.entry")

    assert callable(getattr(entry, function, None)), f"{stub} calls a missing {function}"


@pytest.mark.parametrize(("stub", "function"), STUBS)
def test_stub_only_sets_path_imports_and_calls(stub: str, function: str) -> None:
    """Besides imports, a stub only extends ``sys.path``, imports its function, and calls it.

    Args:
        stub: The stub's file name.
        function: The entry function the stub must call.
    """
    assert _logic_statements(stub) == [
        "sys.path.insert(2 args)",
        f"from picturelib.entry import {function}",
        f"{function}(0 args)",
    ]


@pytest.mark.parametrize(("stub", "function"), STUBS)
def test_stub_puts_resources_lib_first_on_sys_path(
    stub: str, function: str, entry_calls: list[str]
) -> None:
    """Running a stub as Kodi does makes ``resources/lib`` the first import location.

    Args:
        stub: The stub's file name.
        function: The entry function the stub calls (unused; shared parameter table).
        entry_calls: Recorder fixture standing in for ``picturelib.entry``.
    """
    runpy.run_path(str(REPO_ROOT / stub), run_name="__main__")

    assert Path(sys.path[0]) == REPO_ROOT / "resources" / "lib"


@pytest.mark.parametrize(("stub", "function"), STUBS)
def test_stub_calls_its_entry_function_once(
    stub: str, function: str, entry_calls: list[str]
) -> None:
    """Running a stub as Kodi does calls exactly its own entry function, once.

    Args:
        stub: The stub's file name.
        function: The entry function the stub must call.
        entry_calls: Recorder fixture standing in for ``picturelib.entry``.
    """
    runpy.run_path(str(REPO_ROOT / stub), run_name="__main__")

    assert entry_calls == [function]
