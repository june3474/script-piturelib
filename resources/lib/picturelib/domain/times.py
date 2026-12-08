"""Local time strings for the library (research R8, data-model §2).

Every stored time is local wall-clock time as ``YYYY-MM-DD HH:MM:SS``, without a timezone.
Conversions use ``time.localtime``: on POSIX, Kodi applies its timezone setting to its own process
(``TZ`` and ``tzset``), so the C library's local time already follows Kodi. The current time is
read through ``time.time()``.
"""

from __future__ import annotations

import datetime
import re
import time

_FORMAT = "%Y-%m-%d %H:%M:%S"
_EXIF_DATETIME = re.compile(r"([0-9]{4}):([0-9]{2}):([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})")
_MP4_TO_UNIX_SECONDS = 2_082_844_800  # 1904-01-01 to 1970-01-01


def format_local(epoch: float) -> str:
    """Format a moment as local time.

    Args:
        epoch: Seconds since the Unix epoch.

    Returns:
        ``YYYY-MM-DD HH:MM:SS`` in the process timezone.
    """
    return time.strftime(_FORMAT, time.localtime(epoch))


def parse_local(text: str) -> float:
    """Read a stored local time back as a moment, the inverse of :func:`format_local`.

    Args:
        text: ``YYYY-MM-DD HH:MM:SS`` in the process timezone.

    Returns:
        Seconds since the Unix epoch. In the repeated hour when daylight saving ends, the C
        library picks one of the two moments.

    Raises:
        ValueError: If ``text`` is not a real date and time in that form.
    """
    return time.mktime(time.strptime(text, _FORMAT))


def now_local() -> str:
    """Format the current moment as local time.

    Returns:
        ``YYYY-MM-DD HH:MM:SS`` in the process timezone.
    """
    return format_local(time.time())


def parse_exif_datetime(text: str) -> str | None:
    """Convert an EXIF ``DateTimeOriginal`` to the stored form. EXIF has no timezone.

    Args:
        text: ``YYYY:MM:DD HH:MM:SS`` (without the trailing NUL of the EXIF field).

    Returns:
        ``YYYY-MM-DD HH:MM:SS``, or ``None`` if the text is not a real date and time.
    """
    match = _EXIF_DATETIME.fullmatch(text)
    if match is None:
        return None
    year, month, day, hour, minute, second = match.groups()
    try:
        datetime.datetime(int(year), int(month), int(day), int(hour), int(minute), int(second))
    except ValueError:
        return None
    return f"{year}-{month}-{day} {hour}:{minute}:{second}"


def mp4_epoch_to_local(seconds: int) -> str | None:
    """Convert an MP4/MOV ``mvhd`` time to local time.

    Args:
        seconds: Seconds since 1904-01-01 00:00 UTC.

    Returns:
        ``YYYY-MM-DD HH:MM:SS`` in the process timezone, or ``None`` for 0 (unset) or a time
        outside what the platform can convert.
    """
    if seconds == 0:
        return None
    try:
        return format_local(seconds - _MP4_TO_UNIX_SECONDS)
    except (OverflowError, OSError, ValueError):
        return None


def days_ago_date(days: int) -> str:
    """Return the first day of ``within_days N``: today and the ``N - 1`` days before.

    Args:
        days: N, at least 1.

    Returns:
        The local date ``YYYY-MM-DD`` of the first included day.

    Raises:
        ValueError: If ``days`` is less than 1.
    """
    if days < 1:
        raise ValueError(f"within_days needs at least 1 day, got {days}")
    today = datetime.date(*time.localtime(time.time())[:3])
    return (today - datetime.timedelta(days=days - 1)).isoformat()
