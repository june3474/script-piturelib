"""Hide credentials in free text before it is logged or shown (constitution III)."""

from __future__ import annotations

import re

# Scheme, then user info up to the last "@" before the host: no "/" or whitespace in between.
# The scheme is bounded (real ones are short) so that a long run of letters, such as a hostile
# plug-in query value, is scanned in linear time; a longer prefix is left before the match.
_USER_INFO = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]{0,31}://)[^/\s]+@")


def redact(text: str) -> str:
    """Replace the user info of every URL in a text with ``<CRED>``.

    Args:
        text: Any text, such as a log message or an error with paths in it.

    Returns:
        The text with each ``scheme://user:pass@`` or ``scheme://user@`` turned into
        ``scheme://<CRED>@``.
    """
    return _USER_INFO.sub(r"\1<CRED>@", text)
