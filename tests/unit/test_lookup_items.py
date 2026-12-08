"""Tests for the picture paths of ``lookup/items.py`` (tasks T157, external-lookup §4).

Every lookup query is filtered by the current Source roots (Phase 4a), so a row's
``source_root`` is always a key of the roots mapping. A row outside it is a bug upstream and
fails loudly instead of yielding a path built from the identity key.
"""

from __future__ import annotations

import pytest
from picturelib.lookup import items
from picturelib.storage.readmodels import PictureRow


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
