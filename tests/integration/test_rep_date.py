"""Tests for the representative date ``picture.rep_date`` (T269, PRD §7.2, data-model §3).

The rule: the valid ``taken_at``; without one, the earlier of the valid ``file_mtime`` (stored
UTC, turned into local time of the Kodi time zone) and ``added_at``. A time is valid from
1990-01-01 00:00:00 and before ``added_at`` + 1 day; ``file_mtime`` counts only in the UTC shape
``YYYY-MM-DDTHH:MM:SSZ``. The value is computed whenever a record is written and stays when the
time zone changes later.

Records are written through the real picture repository (``storage.pictures``) into a library at
the newest schema version. The time zone is ``KST-9`` (UTC+9, no daylight saving time) unless a
test changes it. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3

import fakekodi
import pytest
from picturelib.storage import db, pictures

from integration import library_builder
from integration.library_builder import record

KEY = "/m/P/2015/서울/IMG_0001.jpg"
ADDED = "2024-01-01 00:00:00"  # library_builder.ADDED, written here to keep the table literal.


def _rep_date(conn: sqlite3.Connection) -> object:
    """Read the representative date of :data:`KEY`'s record.

    Args:
        conn: A library connection.

    Returns:
        The stored ``rep_date``.
    """
    return conn.execute("SELECT rep_date FROM picture WHERE identity_key = ?", (KEY,)).fetchone()[0]


@pytest.mark.parametrize(
    ("taken_at", "file_mtime", "expected"),
    [
        pytest.param(
            "2020-07-01 10:00:00",
            "2015-06-01T03:00:00Z",
            "2020-07-01 10:00:00",
            id="valid-taken-wins-over-an-earlier-mtime",
        ),
        pytest.param(
            None, "2015-06-01T03:00:00Z", "2015-06-01 12:00:00", id="no-taken-mtime-in-local-time"
        ),
        pytest.param(
            "1989-12-31 23:59:59",
            "2015-06-01T03:00:00Z",
            "2015-06-01 12:00:00",
            id="taken-a-second-before-1990-is-invalid",
        ),
        pytest.param(
            "1990-01-01 00:00:00", None, "1990-01-01 00:00:00", id="taken-at-1990-is-valid"
        ),
        pytest.param(
            "2024-01-02 00:00:00",
            "2015-06-01T03:00:00Z",
            "2015-06-01 12:00:00",
            id="taken-at-added-plus-a-day-is-invalid",
        ),
        pytest.param(
            "2024-01-01 23:59:59",
            "2015-06-01T03:00:00Z",
            "2024-01-01 23:59:59",
            id="taken-a-second-before-added-plus-a-day-is-valid",
        ),
        pytest.param("2030-01-01 00:00:00", None, ADDED, id="future-taken-and-no-mtime"),
        pytest.param(None, "2015-06-01 03:00:00", ADDED, id="mtime-in-kodi-local-text-is-unused"),
        pytest.param(None, "", ADDED, id="empty-mtime-is-unused"),
        pytest.param(None, "2015-06-01T03:00:00+09:00", ADDED, id="mtime-with-an-offset-is-unused"),
        pytest.param(
            None, "1989-12-31T15:00:00Z", "1990-01-01 00:00:00", id="mtime-local-at-1990-is-valid"
        ),
        pytest.param(None, "1989-12-31T14:59:59Z", ADDED, id="mtime-local-before-1990-is-invalid"),
        pytest.param(None, "1980-01-01T00:00:00Z", ADDED, id="fat-default-mtime-is-invalid"),
        pytest.param(None, "2024-01-01T10:00:00Z", ADDED, id="mtime-later-than-added-loses"),
        pytest.param(None, None, ADDED, id="no-taken-no-mtime"),
    ],
)
def test_new_record_gets_the_representative_date_of_the_rule(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    taken_at: str | None,
    file_mtime: str | None,
    expected: str,
) -> None:
    """A newly written record's ``rep_date`` follows the rule, at each boundary of validity.

    Catches: the 1990 or ``added_at`` + 1 day bound off by one (``>`` or ``<=``), ``file_mtime``
    used without turning it into local time, Kodi's unconverted local text read as UTC, an
    earlier ``added_at`` losing to a later ``file_mtime``, ``taken_at`` used however invalid.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state (its time zone).
        taken_at: The capture time, or ``None``.
        file_mtime: The stored file time, or ``None``.
        expected: The representative date.
    """
    kodi.set_timezone("KST-9")

    library_builder.add_records(
        library_db, record(KEY, added_at=ADDED, taken_at=taken_at, file_mtime=file_mtime)
    )

    assert _rep_date(library_db) == expected


def test_rewrite_recomputes_against_the_stored_added_at(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """A re-scan's upsert recomputes ``rep_date`` from its values and the first ``added_at``.

    The re-scan's record carries a later ``added_at`` (2024-01-11), which the upsert does not
    store. Its ``taken_at`` (2024-01-03) is valid against that one but not against the stored
    2024-01-01, so the changed file's ``file_mtime`` wins. A stale value (2015) would show a
    missing recomputation, ``2024-01-03 00:00:00`` validity checked against the new ``added_at``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state (its time zone).
    """
    kodi.set_timezone("KST-9")
    library_builder.add_records(
        library_db, record(KEY, added_at=ADDED, file_mtime="2015-06-01T03:00:00Z")
    )
    rescanned = record(
        KEY,
        added_at="2024-01-11 00:00:00",
        taken_at="2024-01-03 00:00:00",
        file_mtime="2023-12-01T00:00:00Z",
    )

    library_builder.add_records(library_db, rescanned)

    assert _rep_date(library_db) == "2023-12-01 09:00:00"


def test_time_zone_change_leaves_the_stored_date_until_the_record_is_rewritten(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """``rep_date`` keeps the zone it was written in; updates of other columns keep it too.

    The listed size is updated as a scan does for an unchanged file, after the user moved Kodi to
    UTC-5; the date stays in KST. Rewriting the record then computes it in the new zone.

    Catches: a trigger that fires on every update (each scan would move the dates of unchanged
    files with the zone), and a value computed when read instead of when written.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state (its time zone).
    """
    kodi.set_timezone("KST-9")
    written = record(KEY, file_mtime="2015-06-01T03:00:00Z")
    library_builder.add_records(library_db, written)
    kodi.set_timezone("EST5")

    with db.transaction(library_db):
        pictures.update_file_size(library_db, written.source_root, KEY, 2048)
    kept = _rep_date(library_db)
    library_builder.add_records(library_db, written)

    assert (kept, _rep_date(library_db)) == ("2015-06-01 12:00:00", "2015-05-31 22:00:00")


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        pytest.param("taken_at", "2020-07-01 10:00:00", "2020-07-01 10:00:00", id="taken_at"),
        pytest.param("file_mtime", "2015-06-01T03:00:00Z", "2015-06-01 12:00:00", id="file_mtime"),
        pytest.param("added_at", "2010-01-01 00:00:00", "2010-01-01 00:00:00", id="added_at"),
    ],
)
def test_update_of_one_date_column_alone_recomputes_the_date(
    library_db: sqlite3.Connection, kodi: fakekodi.State, column: str, value: str, expected: str
) -> None:
    """An ``UPDATE`` that sets only ``taken_at``, ``file_mtime`` or ``added_at`` recomputes it.

    The record starts with neither capture nor file time, so its date is ``added_at``
    (2024-01-01). The upsert sets every column at once; this holds the schema's promise for each
    column on its own (data-model §3), for writers that set fewer.

    Catches: a column missing from the update trigger's ``UPDATE OF`` list.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state (its time zone).
        column: The one column updated (a literal of the test).
        value: Its new value.
        expected: The representative date after the update.
    """
    kodi.set_timezone("KST-9")
    library_builder.add_records(library_db, record(KEY, added_at=ADDED))

    with db.transaction(library_db):
        library_db.execute(f"UPDATE picture SET {column} = ? WHERE identity_key = ?", (value, KEY))

    assert _rep_date(library_db) == expected
