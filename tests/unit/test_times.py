"""Tests for ``picturelib.domain.times`` (tasks T019, research R8, data-model §2).

Times are local wall-clock strings ``YYYY-MM-DD HH:MM:SS`` without a timezone. Conversions go
through ``time.localtime``, which follows Kodi's timezone because Kodi sets ``TZ`` for its process.
The fake Kodi's timezone and clock hooks stand in for Kodi here.
"""

from __future__ import annotations

import fakekodi
import pytest
from picturelib.domain import times

UNIX_EPOCH_IN_MP4_SECONDS = 2_082_844_800  # 1904-01-01 to 1970-01-01: 24,107 days
US_EASTERN = "EST5EDT,M3.2.0,M11.1.0"


def test_format_local_uses_process_timezone_and_zero_pads(kodi: fakekodi.State) -> None:
    """The Unix epoch in Seoul is 09:00 on 1970-01-01, every field zero-padded.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("KST-9")

    assert times.format_local(0) == "1970-01-01 09:00:00"


def test_now_local_reads_the_clock(kodi: fakekodi.State) -> None:
    """``now_local`` formats the current time, so the fake clock decides it.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(1_714_737_501)  # 2024-05-03 11:58:21 UTC

    assert times.now_local() == "2024-05-03 11:58:21"


def test_parse_local_reads_a_stored_time_back_in_process_timezone(kodi: fakekodi.State) -> None:
    """09:00 on 1970-01-01 in Seoul is the Unix epoch, the inverse of ``format_local``.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("KST-9")

    assert times.parse_local("1970-01-01 09:00:00") == 0


def test_parse_local_applies_daylight_saving_of_that_date(kodi: fakekodi.State) -> None:
    """Each stored time uses its own UTC offset: EDT in July, EST in January.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone(US_EASTERN)

    assert times.parse_local("2024-07-01 08:00:00") == 1_719_835_200  # 12:00 UTC
    assert times.parse_local("2024-01-15 07:00:00") == 1_705_320_000  # 12:00 UTC


@pytest.mark.parametrize(
    "text", ["", "2024-05-03 11:58", "2024-02-30 10:00:00", "2024-05-03T11:58:21"]
)
def test_parse_local_rejects_text_that_is_not_a_stored_time(text: str) -> None:
    """Only the stored ``YYYY-MM-DD HH:MM:SS`` form of a real moment is read.

    Args:
        text: Not a stored time.
    """
    with pytest.raises(ValueError):
        times.parse_local(text)


def test_parse_exif_datetime_converts_separators() -> None:
    """EXIF ``YYYY:MM:DD HH:MM:SS`` becomes the stored ``YYYY-MM-DD HH:MM:SS``."""
    assert times.parse_exif_datetime("2024:05:03 11:58:21") == "2024-05-03 11:58:21"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "0000:00:00 00:00:00",  # cameras write zeros for "unknown"
        "    :  :     :  :  ",  # EXIF's blank form
        "2024:02:30 10:00:00",  # no such day
        "2023:02:29 10:00:00",  # not a leap year
        "2024:05:03 24:00:00",
        "2024:05:03 11:60:00",
        "2024-05-03 11:58:21",
        "2024:05:03 11:58",
        "2024:5:3 1:2:3",
        "2024:05:03 11:58:21 ",
        "２０２４:05:03 11:58:21",  # full-width digits
    ],
)
def test_parse_exif_datetime_rejects_invalid_values(text: str) -> None:
    """Anything but a real date and time in the exact EXIF form has no value.

    Args:
        text: An invalid ``DateTimeOriginal``.
    """
    assert times.parse_exif_datetime(text) is None


def test_parse_exif_datetime_accepts_leap_day() -> None:
    """29 February of a leap year is a real date."""
    assert times.parse_exif_datetime("2024:02:29 23:59:59") == "2024-02-29 23:59:59"


def test_mp4_epoch_to_local_converts_from_1904_in_kodi_timezone(kodi: fakekodi.State) -> None:
    """MP4 seconds count from 1904-01-01 UTC and are shown in the local timezone.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("KST-9")

    assert times.mp4_epoch_to_local(UNIX_EPOCH_IN_MP4_SECONDS) == "1970-01-01 09:00:00"


def test_mp4_epoch_to_local_applies_daylight_saving_of_that_date(kodi: fakekodi.State) -> None:
    """Each moment uses its own UTC offset, not today's: EDT in July, EST in January.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone(US_EASTERN)
    july = UNIX_EPOCH_IN_MP4_SECONDS + 1_719_835_200  # 2024-07-01 12:00 UTC
    january = UNIX_EPOCH_IN_MP4_SECONDS + 1_705_320_000  # 2024-01-15 12:00 UTC

    assert times.mp4_epoch_to_local(july) == "2024-07-01 08:00:00"
    assert times.mp4_epoch_to_local(january) == "2024-01-15 07:00:00"


def test_mp4_epoch_zero_has_no_value() -> None:
    """``creation_time`` 0 means the muxer did not set it."""
    assert times.mp4_epoch_to_local(0) is None


def test_mp4_epoch_out_of_range_has_no_value() -> None:
    """A corrupt 64-bit time that no calendar can show has no value instead of raising."""
    assert times.mp4_epoch_to_local(2**64 - 1) is None


@pytest.mark.parametrize(
    ("days", "start"),
    [(1, "2024-03-01"), (2, "2024-02-29"), (366, "2023-03-02")],
)
def test_days_ago_date_is_first_day_of_within_days(
    kodi: fakekodi.State, days: int, start: str
) -> None:
    """``within_days N`` covers today and the N-1 days before, by the local date.

    At 2024-03-01 00:30 in Seoul it is still 29 February in UTC, so a UTC date would be off by one.

    Args:
        kodi: The fake Kodi state.
        days: N of ``within_days N``.
        start: The expected first day.
    """
    kodi.set_timezone("KST-9")
    kodi.set_time(1_709_220_600)  # 2024-02-29 15:30 UTC = 2024-03-01 00:30 KST

    assert times.days_ago_date(days) == start


def test_days_ago_date_rejects_zero_days() -> None:
    """``within_days`` is at least 1 (smart-album-query.md); 0 is a caller bug."""
    with pytest.raises(ValueError):
        times.days_ago_date(0)
