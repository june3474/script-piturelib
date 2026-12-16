"""Tests for the picture paths and folder levels of ``lookup/items.py`` (external-lookup §4).

Picture paths (tasks T157): every lookup query is filtered by the current Source roots
(Phase 4a), so a row's ``source_root`` is always a key of the roots mapping. A row outside it is
a bug upstream and fails loudly instead of yielding a path built from the identity key.

Folder levels: whether a property is set is only observable on the item itself (the contract
tests' fake ``getProperty`` gives ``""`` for an absent property too), so the "always present"
rule is tested here.
"""

from __future__ import annotations

import pytest
from picturelib.lookup import items
from picturelib.storage.readmodels import PictureRow

# The folder level properties every picture item carries (external-lookup §4).
FOLDER_LEVELS = [f"picturelib.folder{level}" for level in range(1, 6)]


def _row(source_root: str, rel_path: str) -> PictureRow:
    """Build a picture row of ``picture_view`` below a Source root.

    Args:
        source_root: The identity key of the owning Source root.
        rel_path: The ``/``-separated path below the root.

    Returns:
        A row with every column set as a scanned image without metadata has it.
    """
    folder, _, file_name = rel_path.rpartition("/")
    return PictureRow(
        id=1,
        identity_key=f"{source_root}/{rel_path}",
        source_root=source_root,
        rel_path=rel_path,
        parent_key=f"{source_root}/{folder}",
        file_name=file_name,
        extension=".jpg",
        media_type="image",
        added_at="2024-02-03 04:05:06",
        file_mtime=None,
        folder1="photos",
        folder2=folder,
        folder3=None,
        folder4=None,
        folder5=None,
        last_folder=folder,
        taken_at=None,
        rep_date="2024-02-03 04:05:06",
        orientation=None,
        width=None,
        height=None,
        latitude=None,
        longitude=None,
        country=None,
        city=None,
        file_size=None,
    )


def test_picture_path_of_a_root_outside_the_current_sources_raises() -> None:
    """A row whose root is not a current Source is an upstream bug: ``KeyError``, no path."""
    row = _row("smb://nas/photos", "여행/IMG_1.jpg")

    with pytest.raises(KeyError, match="smb://nas/photos"):
        items.picture_path(row, {"smb://nas/other": "smb://user:pw@nas/other/"})


def test_picture_item_always_carries_all_five_folder_levels_empty_where_missing() -> None:
    """``folder1``-``folder5`` are always set: a level that does not exist is ``""``.

    A skin reading ``picturelib.folder4`` of a shallow picture gets an empty string rather than a
    missing property (external-lookup §4). ``folder3``-``folder5`` are ``None`` in the row; the
    Korean ``folder2`` passes through unchanged.
    """
    row = _row("smb://nas/photos", "여행/IMG_1.jpg")

    properties = items.picture_item(row, {"smb://nas/photos": "smb://nas/photos/"}).properties

    assert properties is not None
    assert {name: properties.get(name) for name in FOLDER_LEVELS} == {
        "picturelib.folder1": "photos",
        "picturelib.folder2": "여행",
        "picturelib.folder3": "",
        "picturelib.folder4": "",
        "picturelib.folder5": "",
    }


def test_picture_item_gives_an_empty_folder_level_as_an_empty_string() -> None:
    """An empty stored level is ``""`` as well, the same as one that does not exist."""
    row = _row("smb://nas/photos", "여행/IMG_1.jpg")._replace(folder2="")

    properties = items.picture_item(row, {"smb://nas/photos": "smb://nas/photos/"}).properties

    assert properties is not None
    assert properties.get("picturelib.folder2") == ""
