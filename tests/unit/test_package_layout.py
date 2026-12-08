"""Tests for the package skeleton from plan.md's Project Structure (tasks T003).

Every layer package must be a regular package (with ``__init__.py``) under ``resources/lib``. An
implicit namespace package would still import, but it would let a stray directory of the same
name elsewhere on ``sys.path`` merge into the package.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ADDON_LIB = REPO_ROOT / "resources" / "lib"


@pytest.mark.parametrize(
    "module_name",
    [
        "picturelib",
        "picturelib.kodi",
        "picturelib.domain",
        "picturelib.storage",
        "picturelib.media",
        "picturelib.library",
        "picturelib.lookup",
        "picturelib.slideshow",
        "picturelib.transfer",
        "picturelib.ui",
    ],
)
def test_package_imports_from_addon_lib(module_name: str) -> None:
    """Each package imports as a regular package from ``resources/lib``.

    Args:
        module_name: Dotted name of a package from plan.md's Project Structure.
    """
    module = importlib.import_module(module_name)

    assert module.__file__ is not None, f"{module_name} is a namespace package"
    expected = ADDON_LIB.joinpath(*module_name.split("."), "__init__.py")
    assert Path(module.__file__).resolve() == expected


@pytest.mark.parametrize("tier", ["unit", "integration", "contract"])
def test_test_tier_directory_is_a_package(tier: str) -> None:
    """Each test tier is a package, so same-named test files in two tiers do not collide.

    Args:
        tier: Test directory name under ``tests/``.
    """
    assert (REPO_ROOT / "tests" / tier / "__init__.py").is_file()
