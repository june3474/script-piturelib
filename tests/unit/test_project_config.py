"""Tests for the development tool settings in ``pyproject.toml`` (tasks T001).

The addon's syntax floor is Python 3.8 (Kodi 20 Nexus), and constitution principle VIII makes
ruff and ``mypy --strict`` blocking gates. These tests pin the settings that keep those gates
meaningful: a target bumped past 3.8 or a dropped rule family would let code that breaks on
Kodi 20, or that violates principle VIII, pass the gates silently.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

REPO_ROOT = Path(__file__).resolve().parents[2]


def _tool() -> dict[str, Any]:
    """Load the ``[tool]`` table of the repository's ``pyproject.toml``.

    Returns:
        The parsed ``[tool]`` table.
    """
    with (REPO_ROOT / "pyproject.toml").open("rb") as f:
        tool: dict[str, Any] = tomllib.load(f)["tool"]
    return tool


def test_ruff_targets_python_38_syntax_floor() -> None:
    """Ruff lints for the Kodi 20 syntax floor, so 3.9+ rewrites are never suggested."""
    assert _tool()["ruff"]["target-version"] == "py38"


@pytest.mark.parametrize("family", ["E", "F", "W", "I", "UP", "B", "SIM", "D", "C90"])
def test_ruff_selects_required_rule_family(family: str) -> None:
    """Every rule family required by tasks T001 and principle VIII is enabled.

    Args:
        family: Ruff rule family code that must appear in ``select``.
    """
    assert family in _tool()["ruff"]["lint"]["select"]


def test_ruff_checks_docstrings_with_google_convention() -> None:
    """Docstrings are checked against the Google style required by principle VIII."""
    assert _tool()["ruff"]["lint"]["pydocstyle"]["convention"] == "google"


def test_ruff_caps_cyclomatic_complexity_at_10() -> None:
    """Functions above complexity 10 fail ``C901`` (principle VIII)."""
    assert _tool()["ruff"]["lint"]["mccabe"]["max-complexity"] == 10


def test_mypy_runs_in_strict_mode() -> None:
    """``mypy`` uses strict mode even when invoked without ``--strict``."""
    assert _tool()["mypy"]["strict"] is True


def test_mypy_checks_against_python_38() -> None:
    """``mypy`` type-checks against the Kodi 20 floor, rejecting 3.9+ stdlib APIs."""
    assert _tool()["mypy"]["python_version"] == "3.8"


def test_mypy_resolves_kodi_fakes_and_addon_package() -> None:
    """``mypy`` finds the Kodi fakes as stubs and ``picturelib`` from ``resources/lib``."""
    entries = set(re.split(r"[:,]", _tool()["mypy"]["mypy_path"]))
    assert entries == {"tests/fakes", "resources/lib"}


def test_pytest_imports_package_fakes_and_entry_points() -> None:
    """Tests can import ``picturelib``, the Kodi fakes, and the root entry-point stubs."""
    assert set(_tool()["pytest"]["ini_options"]["pythonpath"]) == {
        "resources/lib",
        "tests/fakes",
        ".",
    }
