"""Performance measurement log lines for the performance PoC (tasks T082, research R19).

Each measurement is one debug-level line through ``kodi.log`` (so Kodi writes it only with debug
logging on, and the whole line is redacted again)::

    [script.picturelib] PERF <metric> <key>=<value> ... ms=<milliseconds>

- ``<metric>`` is a dotted lower-case name (below). Fields follow in a fixed order per metric.
- ``ms`` is the last field, a duration in milliseconds with three decimals, measured with
  ``time.time()``. An event (a moment, not a duration) has no ``ms``.
- Each value is percent-encoded as UTF-8, leaving letters, digits and ``_.-~/:,@<>`` as they
  are. A value therefore holds no space, ``=`` or line break, and ``%XX`` decodes it. ``:``, ``/``
  and ``@`` stay as they are so that ``kodi.log``'s redaction still finds ``scheme://user:pass@``
  in a value; an encoded ``user%3Apass%40`` would slip past it.
- Paths are never logged, only their ``scheme`` (``smb``, ``nfs``, ... or ``local``), except the
  query values of a plug-in request, which are redacted like any value.

Metrics (``tools/perf/measure.py`` reads them), with their fields in order:

- ``scan.start targets``: event, the scan starts checking folders.
- ``scan.folder scheme pictures ms``: listing one folder and keeping its pictures.
- ``scan.batch files written ms``: reading one batch of pictures and committing its writes.
- ``scan.total folders pictures added updated excluded failed cancelled ms``: the whole scan,
  from the start event (the write job already running) to the result; ``pictures`` counts
  files, each once however many Sources own it.
- ``progress.update ms``: the time since the previous update of the same progress dialog.
- ``lookup.request route [id] [path] [limit] [offset] [reload] items ok ms``: one plug-in
  invocation, from the router receiving it to ``endOfDirectory`` returning; the bracketed query
  values only when given. The plug-in root, which opens the settings, logs none.
- ``validity.folder scheme files ok ms``: listing one folder for the validity check.
- ``validity.files files found ms``: the per-file checks (``xbmcvfs.exists``, SMB rows) of one
  validity check, logged once at its end if it asked any: how many files were asked, how many
  were found, and the total time of those calls.
"""

from __future__ import annotations

import time
from urllib.parse import quote

from . import log as kodi_log

_SAFE = "/:,@<>"


def _value(value: object) -> str:
    """Write a field value percent-encoded, URL credentials still recognisable for redaction.

    Args:
        value: The value.

    Returns:
        Text without spaces, ``=`` or line breaks.
    """
    return quote(str(value), safe=_SAFE)


def log(metric: str, ms: float | None, **fields: object) -> None:
    """Log one measurement line at debug level.

    Args:
        metric: The metric name, such as ``scan.folder``.
        ms: The duration in milliseconds; ``None`` for an event.
        **fields: The other fields, in the order given (not ``ms``).
    """
    parts = [f"PERF {metric}"] + [f"{key}={_value(value)}" for key, value in fields.items()]
    if ms is not None:
        parts.append(f"ms={ms:.3f}")
    kodi_log.debug(" ".join(parts))


def elapsed_ms(start: float) -> float:
    """Give the milliseconds since a ``time.time()`` reading.

    Args:
        start: The reading.

    Returns:
        The milliseconds since then.
    """
    return (time.time() - start) * 1000


def scheme(path: str) -> str:
    """Tell what kind of folder a path is, without logging the path.

    Args:
        path: A folder path, credentials and all.

    Returns:
        The lower-case URL scheme, such as ``smb``; ``local`` for a path without one.
    """
    head, separator, _ = path.partition("://")
    return head.lower() if separator else "local"
