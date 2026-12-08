"""Tests for the question to build the library at the first service start (tasks T253).

Rules (user request 2026-12-05):

- Asked only if "Update library on startup" is off, the library file does not exist and there is
  at least one Picture Source root (virtual paths do not count). Checking creates nothing.
- The question is #30416, titled "PictureLib", and never closes by itself.
- "Yes" scans every Source root as a user-started scan does: one ``scan`` job, the modal
  progress dialog, the exclusion rules, the result notification; no clean.
- "No" (also Back) creates the empty library, so the question comes once.
- Kodi shutting down before or while the question is open does nothing at all, so the next
  start asks again; a "yes" Kodi returns as it closes the question is no answer.
- The log tells what happened by counts only, never a Source path with credentials.

Every expected value is a hand-written literal or a path of a fixture Source.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Callable

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source, SourceEntry
from picturelib.kodi import jsonrpc, ui, vfs
from picturelib.library import first_run
from picturelib.storage import db
from unit.test_strings import parse_po

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]

ENGLISH = [
    "Scan Kodi's picture sources (including subfolders) and create the library now?",
    "If you don't, you can still create the library or add to it later,"
    " one picture source at a time.",
]
KOREAN = [
    "현재 Kodi의 사진 소스를 스캔(재귀)해서 라이브러리를 만드시겠습니까?",
    "지금 라이브러리를 만들지 않아도 나중에 개별 사진 소스별로 라이브러리를 만들거나 추가할 수"
    " 있습니다.",
]
SHUTTING_DOWN = "[script.picturelib] first run: stopped, Kodi is shutting down"


# --- helpers -------------------------------------------------------------------------------------


def _library_path() -> str:
    """Give the library file in the fake ``addon_data``.

    Returns:
        The local path.
    """
    return vfs.translate(db.LIBRARY_PATH)


def _nothing_created() -> bool:
    """Tell whether neither the library file nor its folder exists.

    Returns:
        Whether both are missing.
    """
    path = _library_path()
    return not os.path.exists(path) and not os.path.exists(os.path.dirname(path))


def _questions(kodi: fakekodi.State) -> list[dict[str, object]]:
    """List the arguments of every yes/no question asked so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The arguments by Kodi parameter name, in order.
    """
    return [call.args for call in kodi.dialog_calls if call.method == "yesno"]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _first_run_lines(kodi: fakekodi.State) -> list[str]:
    """List the info lines the first-run step logged.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The lines, in order.
    """
    prefix = "[script.picturelib] first run:"
    return [m for m, level in kodi.log if level == xbmc.LOGINFO and m.startswith(prefix)]


def _read_library(sql: str) -> list[tuple[object, ...]]:
    """Run a query on the library that now exists.

    Args:
        sql: The query.

    Returns:
        Its rows.
    """
    conn = db.open_library()
    try:
        return [tuple(row) for row in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def _files() -> list[object]:
    """List the registered files.

    Returns:
        The ``rel_path`` of every record, sorted.
    """
    return [row[0] for row in _read_library("SELECT rel_path FROM picture ORDER BY 1")]


def _jobs() -> list[tuple[object, ...]]:
    """List the write jobs.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    return _read_library("SELECT kind, status FROM write_job ORDER BY id")


def _while_asked(monkeypatch: pytest.MonkeyPatch, action: Callable[[], None]) -> None:
    """Run a function while the yes/no question is open, then answer as scripted.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        action: What happens while the question is open.
    """
    real = xbmcgui.Dialog.yesno

    def observing(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> bool:
        """Act, then answer as scripted.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Returns:
            The scripted answer.
        """
        action()
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", observing)


# --- the question --------------------------------------------------------------------------------


def test_question_offers_the_recursive_scan_in_two_lines_and_never_closes_by_itself(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The question is #30416 under the add-on name, its two lines as written, no autoclose.

    Catches: another string, a lost line break, an autoclose that would answer "no" for a user
    who is not looking.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", False)

    first_run.run()

    (question,) = _questions(kodi)
    assert question["heading"] == "PictureLib"
    assert str(question["message"]).split("[CR]") == ENGLISH
    assert question["autoclose"] == 0


def test_korean_question_reads_as_the_user_wrote_it(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In Korean the two lines are the user's words, read back from the UTF-8 ``ko_kr`` file.

    Kodi in Korean is stood in for by ``ui.tr`` returning the ``ko_kr`` ``msgstr``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = fakekodi.REPO_ROOT / "resources/language/resource.language.ko_kr/strings.po"
    korean = {i: msgstr for i, (_, msgstr) in parse_po(path.read_text(encoding="utf-8")).items()}
    monkeypatch.setattr(ui, "tr", korean.__getitem__)
    make_source({"a.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", False)

    first_run.run()

    (question,) = _questions(kodi)
    assert str(question["message"]).split("[CR]") == KOREAN


# --- yes -----------------------------------------------------------------------------------------


def test_yes_registers_the_files_of_every_source_down_to_the_deepest_folder(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Two Sources, one over SMB with credentials: every file below each root is registered.

    Catches: only the first Source scanned, or only its top folder.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes(), "2024/05/03/trip/day1/b.jpg": jpeg_bytes()}, name="pics")
    make_source({"x/y/z/c.jpg": jpeg_bytes()}, kind="smb", name="nas")
    kodi.script_dialog("yesno", True)

    first_run.run()

    assert _files() == ["2024/05/03/trip/day1/b.jpg", "a.jpg", "x/y/z/c.jpg"]


def test_yes_applies_the_exclusion_rules(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A name pattern and a path pattern of the user's leave their files out.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    tree = {"a.jpg": jpeg_bytes(), "trip/folder.jpg": jpeg_bytes(), "private/p.jpg": jpeg_bytes()}
    make_source(tree)
    kodi.settings["exclude_file_globs"] = "folder.jpg|private/**"
    kodi.script_dialog("yesno", True)

    first_run.run()

    assert _files() == ["a.jpg"]


def test_yes_scans_as_a_user_started_scan_with_its_dialog_and_notification(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """One ``scan`` job in the modal (cancellable) dialog, then the scan's own notification.

    Catches: the automatic update's background dialog or its silent scan, a clean added.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes(), "sub/b.jpg": jpeg_bytes(), "folder.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", True)

    first_run.run()

    assert [(record.kind, record.closed) for record in kodi.progress] == [("modal", True)]
    assert _notifications(kodi) == ["Added 2 files, excluded 1 files"]
    assert _jobs() == [("scan", "succeeded")]


def test_yes_then_cancel_does_nothing_more(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The user cancels the scan at once: nothing is registered and no other job follows.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", True)
    kodi.cancel_progress_when = lambda updates: True

    first_run.run()

    assert _files() == []
    assert _jobs() == [("scan", "succeeded")]


def test_yes_logs_the_question_the_answer_and_the_counts_without_credentials(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The log has the Source count, the answer and the scan's counts; no ``user:pw``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes(), "folder.jpg": jpeg_bytes()})
    make_source({"c.jpg": jpeg_bytes()}, kind="smb", name="nas")
    kodi.script_dialog("yesno", True)

    first_run.run()

    assert _first_run_lines(kodi) == [
        "[script.picturelib] first run: no library, asking to scan 2 sources",
        "[script.picturelib] first run: answer yes",
        "[script.picturelib] first run: scan added 2 files, updated 0 files, excluded 1 files,"
        " failed 0 items",
    ]
    assert [m for m, _ in kodi.log if fakekodi.SMB_CREDENTIALS in m] == []


def test_yes_logs_a_scan_without_a_result(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scan that fails (the job runner has told the user) is logged as ending without result.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", True)

    def broken(path: str) -> list[object]:
        """Fail like a broken listing.

        Args:
            path: The folder.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("broken")

    monkeypatch.setattr(jsonrpc, "get_directory", broken)

    first_run.run()

    assert _first_run_lines(kodi)[-1] == (
        "[script.picturelib] first run: the scan ended without a result"
    )
    assert _jobs() == [("scan", "failed")]


# --- no ------------------------------------------------------------------------------------------


def test_no_creates_the_empty_library_without_scanning(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The answer "no" (also Back) leaves an empty library: no job, dialog or notification.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", False)

    first_run.run()

    assert os.path.isfile(_library_path())
    assert _files() == []
    assert _jobs() == []
    assert kodi.progress == []
    assert _notifications(kodi) == []
    assert _first_run_lines(kodi)[1:] == ["[script.picturelib] first run: answer no"]


def test_no_is_asked_once_the_next_start_asks_nothing(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """After "no" a second start finds the library and neither asks nor scans.

    The fake fails any question that is not scripted, so a second question fails the test.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", False)
    first_run.run()

    first_run.run()

    assert len(_questions(kodi)) == 1
    assert _files() == []


# --- nothing to ask ------------------------------------------------------------------------------


def test_existing_library_is_left_alone(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """With a library file nothing is asked, scanned or logged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection (creates the file).
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.log.clear()

    first_run.run()

    assert kodi.dialog_calls == []
    assert _files() == []
    assert kodi.log == []


def test_existing_library_with_a_broken_sources_file_is_left_alone(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """With a library file ``sources.xml`` is not even read: its error cannot show.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection (creates the file).
    """
    (kodi.special["profile"] / "sources.xml").write_text("<sources><pictures>", encoding="utf-8")

    first_run.run()

    assert kodi.dialog_calls == []


def test_setting_on_asks_nothing_and_creates_nothing(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """With "Update library on startup" on the automatic update builds the library itself.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.settings["autoupdate"] = True
    kodi.log.clear()

    first_run.run()

    assert kodi.dialog_calls == []
    assert _nothing_created()
    assert kodi.log == []


def test_setting_on_does_not_read_a_broken_sources_file(kodi: fakekodi.State) -> None:
    """With the setting on, a broken ``sources.xml`` is the automatic update's error alone.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.settings["autoupdate"] = True
    (kodi.special["profile"] / "sources.xml").write_text("<sources><pictures>", encoding="utf-8")

    first_run.run()

    assert _nothing_created()


def test_without_sources_file_nothing_is_asked_or_created(kodi: fakekodi.State) -> None:
    """No ``sources.xml`` (a fresh Kodi): no question, no file, no folder.

    Args:
        kodi: The fake Kodi state.
    """
    first_run.run()

    assert kodi.dialog_calls == []
    assert _nothing_created()


def test_without_picture_sources_nothing_is_asked_or_created(kodi: fakekodi.State) -> None:
    """A ``sources.xml`` whose ``<pictures>`` has only Kodi's ``<default>``: nothing happens.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources()

    first_run.run()

    assert kodi.dialog_calls == []
    assert _nothing_created()


def test_with_virtual_sources_only_nothing_is_asked_or_created(kodi: fakekodi.State) -> None:
    """A plug-in and a UPnP Source are no folders to scan: nothing happens.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.write_sources(
        SourceEntry("addon", ("plugin://plugin.image.x/",)),
        SourceEntry("upnp", ("upnp://server/",)),
    )

    first_run.run()

    assert kodi.dialog_calls == []
    assert _nothing_created()


def test_a_later_start_with_a_source_asks(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A start without Sources created nothing, so the start after one is added asks.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    first_run.run()
    make_source({"a.jpg": jpeg_bytes()})
    kodi.script_dialog("yesno", True)

    first_run.run()

    assert len(_questions(kodi)) == 1
    assert _files() == ["a.jpg"]


# --- Kodi shutting down --------------------------------------------------------------------------


def test_kodi_shutting_down_before_the_question_asks_and_creates_nothing(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Kodi is quitting as the service starts: no question, no library, so the next start asks.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.abort_requested = True

    first_run.run()

    assert kodi.dialog_calls == []
    assert _nothing_created()
    assert _first_run_lines(kodi)[-1] == SHUTTING_DOWN


@pytest.mark.parametrize("answer", [False, True], ids=["no", "yes"])
def test_kodi_shutting_down_while_asked_creates_nothing(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
    answer: bool,
) -> None:
    """Kodi's abort while the question is open: whatever Kodi returns, nothing is created.

    Kodi closes its dialogs as it shuts down; the closed question returns "no", or a "yes"
    nobody gave (Tier 2, 2026-11-27). Neither may create the library or scan.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
        answer: What the closed question returns.
    """
    make_source({"a.jpg": jpeg_bytes()})
    _while_asked(monkeypatch, kodi.raise_abort)
    kodi.script_dialog("yesno", answer)

    first_run.run()

    assert len(_questions(kodi)) == 1
    assert _nothing_created()
    assert kodi.progress == []
    assert _first_run_lines(kodi)[-1] == SHUTTING_DOWN
