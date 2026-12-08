"""Tests for hiding credentials in free text before it reaches a log or message (tasks T018).

Constitution III: credentials in Source paths (``smb://user:pass@host/``) must never be logged or
shown. ``redact`` replaces the user info of every URL in a string with ``<CRED>``.
"""

from __future__ import annotations

import time

import pytest
from picturelib.domain.redact import redact

SAJIN = "사진"  # Korean "sajin" (photo)
USER_KO = "사용자"  # Korean "sayongja" (user)
SECRET_KO = "비밀"  # Korean "bimil" (secret)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        pytest.param("smb://user:pass@nas/Photos", "smb://<CRED>@nas/Photos", id="user-pass"),
        pytest.param("smb://user@nas/Photos", "smb://<CRED>@nas/Photos", id="user-only"),
        pytest.param(
            "nfs://u:p%40ss%2Fw%3A@nas:2049/x", "nfs://<CRED>@nas:2049/x", id="percent-encoded"
        ),
        pytest.param("smb://u:p@ss@nas/x", "smb://<CRED>@nas/x", id="raw-at-in-password"),
        pytest.param(
            "Scan failed: smb://u:p@nas/a.jpg (timeout)",
            "Scan failed: smb://<CRED>@nas/a.jpg (timeout)",
            id="inside-sentence",
        ),
        pytest.param(
            "copy smb://a:b@h1/x to sftp://c:d@h2/y",
            "copy smb://<CRED>@h1/x to sftp://<CRED>@h2/y",
            id="several-urls",
        ),
        pytest.param(
            "['smb://a:b@h1/x','smb://c@h2/y']",
            "['smb://<CRED>@h1/x','smb://<CRED>@h2/y']",
            id="repr-of-list",
        ),
        pytest.param("SMB://A:B@NAS/", "SMB://<CRED>@NAS/", id="case-kept"),
        pytest.param("smb://user:pass@nas", "smb://<CRED>@nas", id="no-path"),
        pytest.param(
            "smb://" + USER_KO + ":" + SECRET_KO + "@nas/" + SAJIN,
            "smb://<CRED>@nas/" + SAJIN,
            id="hangul-credentials",
        ),
    ],
)
def test_redact_hides_user_info(text: str, want: str) -> None:
    """User info of every URL becomes ``<CRED>``; the rest of the text is untouched.

    Args:
        text: Text that contains URLs with credentials.
        want: Hand-derived redacted text.
    """
    assert redact(text) == want


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty"),
        pytest.param("smb://nas/Photos/a.jpg", id="url-without-credentials"),
        pytest.param("smb://nas/a@b.jpg", id="at-sign-in-path"),
        pytest.param("/media/a@b/c.jpg", id="local-path-with-at-sign"),
        pytest.param("mail me@example.com", id="email"),
        pytest.param("ratio 3:4 @ 50%", id="colon-and-at"),
        pytest.param("smb:// user@host", id="space-after-scheme"),
        pytest.param(SAJIN + " /media/" + SAJIN + "/a.jpg", id="hangul"),
    ],
)
def test_redact_leaves_text_without_credentials(text: str) -> None:
    """Text without URL user info comes back unchanged.

    Args:
        text: Text without credentials.
    """
    assert redact(text) == text


@pytest.mark.parametrize(
    ("text", "want"),
    [
        pytest.param(
            "no album " + "x" * 100_000 + " in smb://u:p@nas/a",
            "no album " + "x" * 100_000 + " in smb://<CRED>@nas/a",
            id="long-word",
        ),
        pytest.param(
            "x" * 100_000 + "smb://u:p@nas/a",
            "x" * 100_000 + "smb://<CRED>@nas/a",
            id="long-word-glued-to-the-scheme",
        ),
    ],
)
def test_redact_of_a_long_hostile_value_is_fast_and_still_hides_credentials(
    text: str, want: str
) -> None:
    """A plug-in query can put 100,000 letters in a log line: redaction stays linear.

    The scheme pattern once tried every start inside a run of letters, which took about 20 s here.

    Args:
        text: A log line with a very long run of scheme characters.
        want: Hand-derived redacted text.
    """
    started = time.perf_counter()

    redacted = redact(text)

    assert time.perf_counter() - started < 1.0
    assert redacted == want
