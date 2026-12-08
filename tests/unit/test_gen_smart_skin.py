"""Tests for the development tool ``tools/gen_smart_skin.py`` (tasks T121).

The tool writes the smart album manager's ``script-picturelib-smart.xml`` from the control IDs of
``picturelib.ui.smart_controls`` and the row cap ``smart_edit.MAX_ROWS``. The XML in the
repository is the truth: the generator must reproduce it byte for byte, so whoever changes the ID
scheme or the row cap regenerates it, and a raised cap gives every category its further rows.
Expected IDs are hand-written literals of the scheme (base + 10 * (row + 1) + part).
"""

from __future__ import annotations

import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tools import gen_smart_skin

REPOSITORY = Path(__file__).resolve().parents[2]
TOOL = REPOSITORY / "tools" / "gen_smart_skin.py"
COMMITTED = REPOSITORY / "resources" / "skins" / "Default" / "1080i" / "script-picturelib-smart.xml"


def _controls(xml: str) -> dict[int, ET.Element]:
    """Index a generated window's controls by ID.

    Args:
        xml: The window XML.

    Returns:
        The controls that have an ID.
    """
    root = ET.fromstring(xml)
    return {int(c.get("id", "")): c for c in root.iter("control") if c.get("id")}


def _move(control: ET.Element, move: str) -> int:
    """Read a control's move.

    Args:
        control: The control.
        move: ``onleft``, ``onright``, ``onup`` or ``ondown``.

    Returns:
        The target control ID.
    """
    return int(control.findtext(move, default="0"))


def test_generator_reproduces_the_xml_in_the_repository_byte_for_byte() -> None:
    """Drift guard: a changed ID scheme or row cap fails here until the XML is regenerated."""
    assert gen_smart_skin.render().encode("utf-8") == COMMITTED.read_bytes()


def test_running_the_tool_writes_the_xml_to_the_given_path(tmp_path: Path) -> None:
    """``python -I tools/gen_smart_skin.py OUT`` finds the add-on code by itself and writes UTF-8.

    Args:
        tmp_path: pytest's per-test directory.
    """
    out = tmp_path / "out.xml"

    subprocess.run([sys.executable, "-I", str(TOOL), str(out)], check=True, capture_output=True)

    assert out.read_bytes() == COMMITTED.read_bytes()


@pytest.mark.parametrize(
    ("base", "category", "seventh"),
    [
        (200, "date", [270, 271, 272, 273, 274, 275, 276, 277]),
        (300, "place", [370, 371, 372, 373, 374, 375, 376, 377]),
        (400, "folder", [470, 471, 472, 473, 474, 475, 476, 477]),
        (500, "album", [570, 572, 573, 574, 575, 576, 577]),
        (700, "path", [770, 772, 773, 774, 775, 776, 777]),
    ],
)
def test_a_cap_of_seven_gives_each_category_a_seventh_row(
    base: int, category: str, seventh: list[int]
) -> None:
    """Row 6 (the seventh) exists with its group and buttons; there is no eighth.

    Args:
        base: The category's base ID.
        category: The category name.
        seventh: The seventh row's IDs: the group, then its buttons (an album row has no field).
    """
    controls = _controls(gen_smart_skin.render(row_cap=7))

    assert sorted(i for i in controls if base + 70 <= i < base + 80) == seventh
    assert base + 80 not in controls
    assert controls[base + 70].findtext("description") == f"{category}: condition row 6"


def test_a_cap_of_seven_links_the_seventh_row_between_the_sixth_and_plus() -> None:
    """Up and down pass through the seventh row: 261 > 271 > 204 ("+"), and back."""
    controls = _controls(gen_smart_skin.render(row_cap=7))

    assert (_move(controls[261], "ondown"), _move(controls[271], "ondown")) == (271, 204)
    assert (_move(controls[204], "onup"), _move(controls[271], "onup")) == (271, 261)


def test_album_moves_down_into_path_and_path_moves_down_to_sort() -> None:
    """The last condition category sits between album and sort in the vertical focus chain."""
    controls = _controls(gen_smart_skin.render())

    assert _move(controls[504], "ondown") == 703
    assert _move(controls[703], "onup") == 504
    assert _move(controls[704], "ondown") == 600
    assert _move(controls[600], "onup") == 704


def test_the_cap_of_nine_rows_fits_the_id_scheme() -> None:
    """Nine rows end below the next category: the album's ninth is 590 to 597, sort is 600."""
    controls = _controls(gen_smart_skin.render(row_cap=9))

    assert sorted(i for i in controls if 590 <= i < 600) == [590, 592, 593, 594, 595, 596, 597]
    assert controls[600].findtext("description") == "Sort field"


@pytest.mark.parametrize("cap", [0, 10])
def test_a_cap_outside_the_id_scheme_is_refused(cap: int) -> None:
    """No rows, or a tenth row whose IDs would be the next category's (date row 9 is 300).

    Args:
        cap: The row cap.
    """
    with pytest.raises(ValueError, match="1 to 9"):
        gen_smart_skin.render(row_cap=cap)
