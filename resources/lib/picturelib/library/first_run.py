"""The question to build the library at the first service start (tasks T253).

Kodi starts a service add-on's service right after the add-on is installed or enabled (and at
every Kodi start). The service calls :func:`run` once, before the automatic update. It asks only
if all of these hold, checked in this order:

1. "Update library on startup" is off; when it is on, the automatic update builds the library.
2. The library file does not exist. The check creates neither the file nor its folder.
3. There is at least one Picture Source root (``library.sources``). Without ``sources.xml``,
   without picture Sources, or with virtual ones only nothing is asked or created, so a later
   start checks again.

The question (heading "PictureLib") never closes by itself: nobody answers it for the user.

- **Yes**: every Source root is scanned through its access path exactly as a scan the user starts:
  one ``scan`` write job (``library.scan``) with its modal, cancellable progress dialog, the
  exclusion rules, and its result notification. Cancelled or failed, nothing more is done; no
  clean follows.
- **No** (Back too, which Kodi reports as no): the empty library is created, so the question is
  asked only once.
- **Kodi shutting down** before or while the question is open (it then returns no, or a "yes"
  nobody gave): nothing is created, so the next start asks again.

Errors go to the caller, the service. The log tells the Source count, the answer and the scan's
counts, never a Source path (constitution III).
"""

from __future__ import annotations

import os

from ..kodi import log, monitor, settings, ui, vfs
from ..storage import db
from . import scan, sources

_QUESTION = 30416


def run() -> None:
    """Offer to build the library if there is none yet (see the module)."""
    if settings.autoupdate() or os.path.exists(vfs.translate(db.LIBRARY_PATH)):
        return
    roots = sources.load_sources().roots
    if not roots:
        return
    log.info(f"first run: no library, asking to scan {len(roots)} sources")
    answer = ui.yes_no(_QUESTION)
    if monitor.aborted():
        log.info("first run: stopped, Kodi is shutting down")
        return
    log.info(f"first run: answer {'yes' if answer else 'no'}")
    if not answer:
        db.open_library().close()
        return
    result = scan.scan([root.access_root for root in roots])
    if result is None:
        log.info("first run: the scan ended without a result")
        return
    log.info(
        f"first run: scan added {result.added} files, updated {result.updated} files,"
        f" excluded {result.excluded} files, failed {result.failed} items"
    )
