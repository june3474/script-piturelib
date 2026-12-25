"""Tests for the addon string files ``strings.po`` (tasks T004, T140).

The reader in this module follows how Kodi 20.5 loads an addon's ``strings.po``
(``CPODocument`` in ``xbmc/utils/POUtils.cpp``, ``LoadPO`` in ``xbmc/guilib/LocalizeStrings.cpp``):

- Entries are separated by blank lines. The first entry with a ``msgid`` must be the header
  (``msgid ""`` without a numeric ``msgctxt``), or Kodi rejects the whole file.
- An entry's ID is the number in ``msgctxt "#<id>"``.
- ``en_gb`` is the source language, so Kodi shows its ``msgid``.
- For another language, Kodi keeps the ``msgstr`` only if it is not empty and the entry's ``msgid``
  equals the ``en_gb`` ``msgid`` of the same ID. Otherwise it silently shows the English string.
"""

from __future__ import annotations

import ast
import re
import string
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from picturelib.ui import common, smart_manager

REPO_ROOT = Path(__file__).resolve().parents[2]
LANGUAGE_DIR = REPO_ROOT / "resources" / "language"
LANGUAGES = ["en_gb", "ko_kr"]

_FIELD_LINE = re.compile(r'^(msgctxt|msgid|msgstr) (".*")$')
_CONTINUATION_LINE = re.compile(r'^".*"$')
_NUMERIC_CONTEXT = re.compile(r"^#(\d+)$")


def _unquote(literal: str) -> str:
    """Decode one double-quoted PO string literal.

    Args:
        literal: The quoted literal, including its quotes.

    Returns:
        The decoded string.

    Raises:
        ValueError: If the literal is not a single string.
    """
    value = ast.literal_eval(literal)
    if not isinstance(value, str):
        raise ValueError(f"not a string literal: {literal!r}")
    return value


def _parse_fields(block: str) -> dict[str, str]:
    """Parse one blank-line-separated entry into its keyword fields, skipping comments.

    Args:
        block: The text of one entry.

    Returns:
        A mapping from keyword (``msgctxt``, ``msgid``, ``msgstr``) to its decoded value.

    Raises:
        ValueError: If a line is not PO syntax or a keyword appears twice.
    """
    fields: dict[str, str] = {}
    keyword = ""
    for line in block.splitlines():
        if line.startswith("#"):
            continue
        field = _FIELD_LINE.match(line)
        if field:
            keyword = field.group(1)
            if keyword in fields:
                raise ValueError(f"{keyword} repeated in entry: {block!r}")
            fields[keyword] = _unquote(field.group(2))
        elif keyword and _CONTINUATION_LINE.match(line):
            fields[keyword] += _unquote(line)
        else:
            raise ValueError(f"not a PO line: {line!r}")
    return fields


def _parse_entry(fields: dict[str, str]) -> tuple[int, str, str]:
    """Read the ID, ``msgid``, and ``msgstr`` of a numbered entry.

    Args:
        fields: The entry's keyword fields.

    Returns:
        The ID, the ``msgid``, and the ``msgstr``.

    Raises:
        ValueError: If the ID is missing or malformed, ``msgid`` is empty, or ``msgstr`` is
            missing.
    """
    context = _NUMERIC_CONTEXT.match(fields.get("msgctxt", ""))
    if context is None:
        raise ValueError(f"entry without a numeric msgctxt: {fields!r}")
    if not fields["msgid"] or "msgstr" not in fields:
        raise ValueError(f"entry needs a msgid and a msgstr: {fields!r}")
    return int(context.group(1)), fields["msgid"], fields["msgstr"]


def parse_po(text: str) -> dict[int, tuple[str, str]]:
    """Parse the text of an addon ``strings.po`` the way Kodi reads it.

    Args:
        text: The file's text.

    Returns:
        A mapping from string ID to its ``(msgid, msgstr)``.

    Raises:
        ValueError: If the header is missing, an entry is malformed, or an ID repeats.
    """
    entries: dict[int, tuple[str, str]] = {}
    header_seen = False
    for block in re.split(r"\n[ \t]*\n", text):
        fields = _parse_fields(block)
        if "msgid" not in fields:
            continue
        if not header_seen:
            if fields["msgid"] or "msgctxt" in fields:
                raise ValueError(f"first entry is not the header: {fields!r}")
            header_seen = True
            continue
        entry_id, msgid, msgstr = _parse_entry(fields)
        if entry_id in entries:
            raise ValueError(f"ID {entry_id} defined twice")
        entries[entry_id] = (msgid, msgstr)
    if not header_seen:
        raise ValueError("no header entry")
    return entries


def _read_strings(language: str) -> dict[int, tuple[str, str]]:
    """Read and parse the addon's ``strings.po`` for a language.

    Args:
        language: Kodi language folder suffix, such as ``en_gb``.

    Returns:
        The parsed entries.
    """
    path = LANGUAGE_DIR / f"resource.language.{language}" / "strings.po"
    return parse_po(path.read_text(encoding="utf-8"))


def _placeholders(text: str) -> set[str]:
    """Collect the ``str.format`` field names in a string.

    Args:
        text: A format string.

    Returns:
        The set of field names.
    """
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


HEADER = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n'


def test_reader_round_trips_korean_text_through_utf8(tmp_path: Path) -> None:
    """Korean text, an escaped quote, and a continuation line survive a UTF-8 round trip."""
    path = tmp_path / "strings.po"
    path.write_text(
        HEADER + '\nmsgctxt "#30000"\nmsgid "Album \\"A\\""\nmsgstr "앨범 "\n"\\"가\\""\n',
        encoding="utf-8",
    )

    assert parse_po(path.read_text(encoding="utf-8")) == {30000: ('Album "A"', '앨범 "가"')}


def test_reader_rejects_file_without_header() -> None:
    """A file whose first entry is numbered is rejected, as Kodi rejects it."""
    with pytest.raises(ValueError, match="header"):
        parse_po('msgctxt "#30000"\nmsgid "OK"\nmsgstr ""\n')


def test_reader_rejects_repeated_id() -> None:
    """An ID defined twice is rejected instead of one definition silently winning."""
    text = (
        HEADER
        + '\nmsgctxt "#30000"\nmsgid "A"\nmsgstr ""\n'
        + '\nmsgctxt "#30000"\nmsgid "B"\nmsgstr ""\n'
    )

    with pytest.raises(ValueError, match="30000"):
        parse_po(text)


@pytest.mark.parametrize("language", LANGUAGES)
def test_strings_file_reads_as_po_with_entries(language: str) -> None:
    """Each language file is UTF-8 PO with a header and at least one numbered entry.

    Args:
        language: Kodi language folder suffix.
    """
    assert _read_strings(language)


def test_languages_define_the_same_ids() -> None:
    """Every ID exists in both languages, so neither falls back or misses a string."""
    assert _read_strings("ko_kr").keys() == _read_strings("en_gb").keys()


@pytest.mark.parametrize("language", LANGUAGES)
def test_ids_are_in_addon_range(language: str) -> None:
    """All IDs are in 30000-30999, the range Kodi reserves for addon strings.

    Args:
        language: Kodi language folder suffix.
    """
    assert [i for i in _read_strings(language) if not 30000 <= i <= 30999] == []


def _shipped_code_and_xml() -> str:
    """Read the add-on's own code and XML: the entry points, ``resources`` and ``addon.xml``.

    Returns:
        Their texts, joined.
    """
    resources = REPO_ROOT / "resources"
    paths = [
        *REPO_ROOT.glob("*.py"),
        *resources.rglob("*.py"),
        *resources.rglob("*.xml"),
        REPO_ROOT / "addon.xml",
    ]
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


_ADDON_RANGE = range(30000, 31000)
_ADDON_INFOLABEL = re.compile(r"\$ADDON\[script\.picturelib ([0-9]+)\]")
_NUMBER = re.compile(r"[0-9]+")


def _python_ids(source: str) -> set[int]:
    """Collect the integer literals in the add-on's string range from Python source.

    Args:
        source: The module's text.

    Returns:
        The IDs.
    """
    return {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and type(node.value) is int and node.value in _ADDON_RANGE
    }


def _xml_ids(data: bytes) -> set[int]:
    """Collect the IDs written as a whole attribute value (other than ``id``) or element text.

    Args:
        data: The XML file's bytes.

    Returns:
        The IDs.
    """
    found: set[int] = set()
    for element in ET.fromstring(data).iter():
        values = [value for name, value in element.attrib.items() if name != "id"]
        values.append((element.text or "").strip())
        found.update(int(value) for value in values if _NUMBER.fullmatch(value))
    return {i for i in found if i in _ADDON_RANGE}


def referenced_ids(path: Path) -> set[int]:
    """Read the string IDs a shipped ``.py`` or ``.xml`` file refers to.

    A file refers to an ID by ``$ADDON[script.picturelib <id>]`` anywhere in it; a ``.py`` file
    also by an integer literal in 30000-30999 (the code's string constants); an ``.xml`` file also
    by a whole attribute value other than ``id``, or a whole element text, in that range (a
    settings ``label``/``help``, a menu item's ``<label>``). Comments are not references.

    Args:
        path: The file.

    Returns:
        The IDs.
    """
    data = path.read_bytes()
    text = data.decode("utf-8")
    found = {int(i) for i in _ADDON_INFOLABEL.findall(text)}
    return found | (_python_ids(text) if path.suffix == ".py" else _xml_ids(data))


def _shipped_files() -> list[Path]:
    """List the add-on's own code and XML: the entry points, ``resources`` and ``addon.xml``.

    Returns:
        The files.
    """
    resources = REPO_ROOT / "resources"
    return [
        *REPO_ROOT.glob("*.py"),
        *resources.rglob("*.py"),
        *resources.rglob("*.xml"),
        REPO_ROOT / "addon.xml",
    ]


def test_reference_reader_finds_each_form_of_reference(tmp_path: Path) -> None:
    """Code constants, settings labels, menu labels and ``$ADDON`` labels count; others do not.

    Catches: a reader that misses a form, so an undefined ID in that form would pass unseen.
    """
    code = tmp_path / "a.py"
    code.write_text(
        '"""Mentions 30900 only in a docstring string."""\n# 30901 in a comment\n'
        '_TITLE = 30001\n_TEXT = "$ADDON[script.picturelib 30002]"\n_TIMEOUT = 29999\n'
        "_FLAG = True\n",
        encoding="utf-8",
    )
    xml = tmp_path / "a.xml"
    xml.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<!-- 30902 -->\n<window id="30903">'
        '<setting label="30003" help="30004"><option label="30005">500</option></setting>'
        "<item><label>30006</label></item><control><label>$ADDON[script.picturelib 30007]</label>"
        "<posx>31000</posx><description>사진 30904개</description></control></window>",
        encoding="utf-8",
    )

    assert (referenced_ids(code), referenced_ids(xml)) == (
        {30001, 30002},
        {30003, 30004, 30005, 30006, 30007},
    )


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_referenced_id_is_defined(language: str) -> None:
    """Every ID the shipped code and XML refer to is in the language file (T140).

    An ID missing from ``en_gb`` shows as an empty label; one missing only from ``ko_kr`` falls
    back to English. What :func:`referenced_ids` cannot see: an ID computed at run time (such as
    ``base + offset``) or read from data; it reports an integer literal in 30000-30999 that is not
    a string ID, which must then be written another way.

    Args:
        language: Kodi language folder suffix.
    """
    defined = _read_strings(language).keys()

    missing = {
        str(path.relative_to(REPO_ROOT)): sorted(referenced_ids(path) - defined)
        for path in _shipped_files()
    }

    assert {name: ids for name, ids in missing.items() if ids} == {}


def test_reference_reader_sees_every_defined_string() -> None:
    """The structured reader finds a reference for each defined ID, not only the number search.

    Catches: an ID used only in a comment or in a form the reader does not know, whose
    definitions the check above would then never compare.
    """
    referenced = set().union(*(referenced_ids(path) for path in _shipped_files()))

    assert sorted(_read_strings("en_gb").keys() - referenced) == []


_TEXT_PACKAGES = ("ui", "lookup")
_HANGUL = re.compile("[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3]")
# Two words in a row, a capitalised word, or an all-capitals word such as "OK".
_ENGLISH = re.compile(r"[A-Za-z]{2,} [A-Za-z]{2,}|\b[A-Z][a-z]+|\b[A-Z]{2,}\b")
_LOG_CALLS = ("debug", "info", "warning", "error")
# Literals of ui/ and lookup/ that look like text but are not words for the user to read.
_NOT_TEXT = {
    "Default": "the skin folder a WindowXML loads its XML from",
    "ActivateWindow(Pictures,": "a Kodi built-in command",
    "Container.Refresh": "a Kodi built-in command",
    "DefaultFolder.png": "an icon of Kodi's skin",
    "DefaultFolderBack.png": "an icon of Kodi's skin",
    "DefaultPicture.png": "an icon of Kodi's skin",
    "DefaultPlaylist.png": "an icon of Kodi's skin",
    "DefaultSets.png": "an icon of Kodi's skin",
    "DefaultVideo.png": "an icon of Kodi's skin",
    "[CR]": "Kodi's line break in a label",
    "[COLOR FF12B2E7]{}[/COLOR]": "Kodi colour markup around a translated text",
    "[COLOR FF5A616B]{}[/COLOR]": "Kodi colour markup around a translated text",
    "[COLOR FFFFC107]{}[/COLOR]": "Kodi colour markup around a translated text",
    "    [COLOR 00FFFFFF]• [/COLOR]": "a transparent bullet that indents a wrapped line",
    "DD": "the day block of a date format, written as Kodi's region settings write it",
    "MM": "the month block of a date format, written as Kodi's region settings write it",
    "YYYY": "the year block of a date format, written as Kodi's region settings write it",
    "NFC": "a Unicode normal form name for unicodedata.normalize",
}


def _unshown_nodes(tree: ast.Module) -> set[int]:
    """Find the string nodes that never reach the screen.

    They are bare string statements (docstrings, attribute docstrings) and everything inside the
    arguments of a ``log.debug/info/warning/error`` call, which goes to ``kodi.log``.

    Args:
        tree: The parsed module.

    Returns:
        The ``id`` of each such node.
    """
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            found.add(id(node.value))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "log"
            and node.func.attr in _LOG_CALLS
        ):
            found.update(id(inner) for arg in node.args for inner in ast.walk(arg))
    return found


def text_literals(source: str) -> list[str]:
    """List the string literals of a module that look like words a user would read.

    A literal (an f-string's literal parts included) looks like such words if it has a Hangul
    letter, two English words in a row, a capitalised English word or an all-capitals one; see
    :func:`_unshown_nodes` for the literals left out.

    Args:
        source: The module's text.

    Returns:
        The literals, in walk order.
    """
    tree = ast.parse(source)
    unshown = _unshown_nodes(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in unshown
        and (_HANGUL.search(node.value) or _ENGLISH.search(node.value))
    ]


def test_text_literal_finder_flags_korean_and_english_words_only(tmp_path: Path) -> None:
    """Korean and English words are flagged; keys, docstrings and log messages are not.

    The module goes through a UTF-8 file, so the Korean literal is read back as written.
    """
    module = tmp_path / "m.py"
    module.write_text(
        '"""Module docstring Text."""\n'
        "from picturelib.kodi import log\n"
        "_KEY = 'picturelib.kind'\n"
        '_ATTR = "x"\n'
        '"""Attribute docstring Text."""\n'
        "def f(n: int) -> str:\n"
        '    """Docstring Text."""\n'
        '    log.warning(f"no folder {n} Found")\n'
        '    return f"Saved {n}" + "사진 앨범" + "OK" + "add to album" + "asc" + "{n}/{n}"\n',
        encoding="utf-8",
    )

    found = text_literals(module.read_text(encoding="utf-8"))

    assert sorted(found) == ["OK", "Saved ", "add to album", "사진 앨범"]


def test_ui_and_lookup_write_no_text_for_the_user_in_code() -> None:
    """``ui/`` and ``lookup/`` take every word the user reads from ``strings.po`` (T140).

    A literal is treated as text for the user when :func:`text_literals` flags it and it is not
    in ``_NOT_TEXT``, the allowlist of literals that look like words but are Kodi commands,
    markup or format notation. What this cannot see: a single lowercase English word (it looks
    like the keys and identifiers the code is full of), text built from characters (``chr``),
    text read from data files, text in modules outside ``ui/`` and ``lookup/``, and text a log
    message carries to the screen some other way.
    """
    package = REPO_ROOT / "resources" / "lib" / "picturelib"
    found = [
        f"{path.relative_to(package)}: {literal!r}"
        for folder in _TEXT_PACKAGES
        for path in sorted((package / folder).rglob("*.py"))
        for literal in text_literals(path.read_text(encoding="utf-8"))
        if literal not in _NOT_TEXT
    ]

    assert found == []


def test_every_allowed_literal_is_still_in_ui_or_lookup() -> None:
    """An allowlist entry goes when its literal does, so the list cannot hide a later text."""
    package = REPO_ROOT / "resources" / "lib" / "picturelib"
    present = {
        literal
        for folder in _TEXT_PACKAGES
        for path in (package / folder).rglob("*.py")
        for literal in text_literals(path.read_text(encoding="utf-8"))
    }

    assert sorted(_NOT_TEXT.keys() - present) == []


def test_every_string_is_used_by_the_add_on() -> None:
    """Every ID of ``strings.po`` appears in the add-on's code or XML: none outlives its use.

    An ID is found by its number: a Python constant, ``$ADDON[script.picturelib <id>]`` in a
    window, or a settings label. The poster's ``Change`` button went on 2026-11-19, and its string
    with it.
    """
    shipped = _shipped_code_and_xml()

    unused = [i for i in _read_strings("en_gb") if not re.search(rf"(?<!\d){i}(?!\d)", shipped)]
    assert unused == []


def test_korean_entries_keep_the_english_msgid() -> None:
    """Each Korean ``msgid`` equals the English one, or Kodi discards the translation."""
    english = _read_strings("en_gb")
    korean = _read_strings("ko_kr")

    assert [i for i in korean if korean[i][0] != english[i][0]] == []


def test_korean_entries_are_translated() -> None:
    """Every Korean entry has a ``msgstr``; an empty one makes Kodi show English."""
    assert [i for i, (_, msgstr) in _read_strings("ko_kr").items() if not msgstr] == []


def test_korean_translations_use_the_english_placeholders() -> None:
    """Format fields match per ID, so formatting a Korean string never raises ``KeyError``."""
    english = _read_strings("en_gb")
    korean = _read_strings("ko_kr")

    mismatched = [i for i in korean if _placeholders(korean[i][1]) != _placeholders(english[i][0])]
    assert mismatched == []


@pytest.mark.parametrize("string_id", [30119, 30124, 30404, 30406, 30407, 30410, 30434, 30441])
def test_korean_record_counts_carry_the_record_unit(string_id: int) -> None:
    """Deletion summaries, progress and results put "레코드" right after the count (FR-019).

    The fakes show only English, so this is the check the Korean text gets.

    Args:
        string_id: The deletion summary (#30119), the removal result (#30124), the clean's
            deletion progress unit (#30404), summary lines (#30406, #30407, #30441), result (#30410)
            or the automatic update's "deleted" part (#30434).
    """
    msgstr = _read_strings("ko_kr")[string_id][1]

    assert "7레코드" in msgstr.format(count=7, sources="/m/usb")


def test_korean_texts_call_a_source_by_kodis_word() -> None:
    """Korean text says "소스", as Kodi's Korean screens do, never "Source" (T145)."""
    addon = ET.parse(REPO_ROOT / "addon.xml").getroot()
    shown = [msgstr for _, msgstr in _read_strings("ko_kr").values()]
    shown += [node.text or "" for node in addon.iter() if node.get("lang") == "ko_KR"]

    assert [text for text in shown if "Source" in text] == []


@pytest.mark.parametrize("string_id", [30653, 30654, 30661, 30662, 30663])
def test_korean_setting_help_calls_a_record_a_record(string_id: int) -> None:
    """The settings' help says "레코드" like the dialogs, not "기록" (T145).

    Args:
        string_id: The help text of the automatic update (#30653), its confirmation (#30654),
            the clean (#30661), Export (#30662) or Import (#30663).
    """
    msgstr = _read_strings("ko_kr")[string_id][1]

    assert ("레코드" in msgstr, "기록" in msgstr) == (True, False)


def test_confirm_delete_help_names_the_update_action() -> None:
    """The deletion confirmation's help also names ``action=update`` (T255, decided 2026-12-05)."""
    assert _read_strings("ko_kr")[30654] == (
        "Show a summary and ask before the automatic update deletes records."
        " Without an answer nothing is deleted. Also applies to action=update.",
        "자동 업데이트가 레코드를 삭제하기 전에 요약을 보여 주고 확인을 받습니다. "
        "응답이 없으면 삭제하지 않습니다. action=update로 실행한 업데이트에도 적용됩니다.",
    )


def test_korean_newer_library_refusal_names_the_version() -> None:
    """A library of a newer add-on is refused with the version named and what to do (T145)."""
    assert _read_strings("ko_kr")[30009][1] == (
        "더 새 버전의 PictureLib에서 만든 라이브러리입니다. 애드온을 업데이트하세요."
    )


def test_korean_damaged_library_notice_is_the_given_text() -> None:
    """A library file SQLite cannot read gets the Korean notice given for T266.

    The fakes show only English, so this is the check the Korean text gets.
    """
    assert _read_strings("ko_kr")[30013] == (
        "Library database is damaged. Check the log.",
        "라이브러리 DB가 손상되었습니다. 로그를 확인하세요.",
    )


@pytest.mark.parametrize(
    ("string_id", "shown"),
    [
        (30430, "추가 7파일"),
        (30431, "갱신 7파일"),
        (30432, "제외 7파일"),
        (30433, "실패 7건"),
        (30434, "삭제 7레코드"),
    ],
    ids=["added", "updated", "excluded", "failed", "deleted"],
)
def test_korean_result_parts_count_files_items_and_records(string_id: int, shown: str) -> None:
    """The result notifications' parts count files, failed items and deleted records (FR-019).

    The fakes show only English, so this is the check the Korean text gets.

    Args:
        string_id: The part's string ID.
        shown: The part with a count of 7.
    """
    assert _read_strings("ko_kr")[string_id][1].format(count=7) == shown


@pytest.mark.parametrize(
    ("count", "shown"),
    [("1,234", "파일 1,234개"), ("1,234 / 2,900", "파일 1,234 / 2,900개")],
    ids=["without-total", "with-total"],
)
def test_korean_file_unit_wraps_the_progress_count(count: str, shown: str) -> None:
    """The scan progress unit (#30136) puts "파일" before and "개" after the count (T165).

    The fakes show only English, so this is the check the Korean text gets.

    Args:
        count: The count as the progress dialog formats it.
        shown: The expected Korean text.
    """
    msgstr = _read_strings("ko_kr")[30136][1]

    assert msgstr.format(count=count) == shown


@pytest.mark.parametrize(
    ("count", "shown"),
    [("0", "0개"), ("1", "1개"), ("9,500", "9,500개")],
    ids=["zero", "one", "thousands"],
)
def test_korean_item_unit_follows_the_album_count(count: str, shown: str) -> None:
    """The album list's count unit (#30239) puts "개" right after the count.

    The fakes show only English, so this is the check the Korean text gets.

    Args:
        count: The count as the album list formats it.
        shown: The expected Korean text.
    """
    msgstr = _read_strings("ko_kr")[30239][1]

    assert msgstr.format(count=count) == shown


@pytest.mark.parametrize(
    ("name", "count", "shown"),
    [("시스템", "5", "시스템 (5)"), ("사용자", "0", "사용자 (0)")],
    ids=["system", "user-empty"],
)
def test_korean_group_heading_puts_the_count_in_brackets_after_the_name(
    name: str, count: str, shown: str
) -> None:
    """The album list's group heading (#30245) is the heading name, then its count in brackets.

    The fakes show only English, so this is the check the Korean text gets (T178).

    Args:
        name: The Korean heading name (#30240 or #30241).
        count: The group's album count as the album list formats it.
        shown: The expected Korean text.
    """
    msgstr = _read_strings("ko_kr")[30245][1]

    assert msgstr.format(name=name, count=count) == shown


def test_korean_removal_confirmation_is_the_users_question_then_the_summary() -> None:
    """The removal question (#30118) is the user's wording (T191), the summary on its own line.

    The fakes show only English, so this is the check the Korean text gets.
    """
    msgstr = _read_strings("ko_kr")[30118][1]

    assert msgstr.format(summary="삭제 대상: 2레코드") == (
        "PictureLib에서 삭제할까요? 원본 파일은 삭제되지 않습니다.[CR]삭제 대상: 2레코드"
    )


@pytest.mark.parametrize(
    ("string_id", "label"),
    [(30109, "PictureLib에서 삭제"), (30122, "삭제"), (30123, "삭제하고 스캔 제외")],
)
def test_korean_removal_labels_are_the_users_words(string_id: int, label: str) -> None:
    """The removal says 삭제 (T191): the menu entry, and buttons [삭제][삭제하고 스캔 제외][취소].

    Args:
        string_id: The label's string ID.
        label: The user's Korean label.
    """
    assert _read_strings("ko_kr")[string_id][1] == label


@pytest.mark.parametrize(
    ("string_id", "fields", "shown"),
    [
        (30117, {"name": "여행"}, "PictureLib에서 삭제할 사진이 없습니다: 여행"),
        (30124, {"count": 3}, "PictureLib에서 3레코드를 삭제했습니다."),
    ],
)
def test_korean_removal_notices_say_delete(
    string_id: int, fields: dict[str, object], shown: str
) -> None:
    """The removal's notices use the same word as its menu entry and buttons (T191).

    Args:
        string_id: The notice's string ID.
        fields: Values for its placeholders.
        shown: The text the user sees.
    """
    assert _read_strings("ko_kr")[string_id][1].format(**fields) == shown


def test_korean_excluded_paths_hint_is_the_users_text() -> None:
    """The hint under the excluded paths picker (#30137) is the user's wording (T192)."""
    assert _read_strings("ko_kr")[30137][1] == (
        "Enter, Space 또는 0 키를 눌러 경로를 선택하거나 선택을 해제합니다."
    )


@pytest.mark.parametrize(
    ("string_id", "english", "korean"),
    [
        (30420, "Recursive slideshow(PictureLib)", "재귀 슬라이드쇼(PictureLib)"),
        (
            30616,
            "Add recursive slideshow(PictureLib) context menu",
            "재귀 슬라이드쇼(PictureLib) 컨텍스트 메뉴 추가",
        ),
        (30618, "  - Exclude videos from slideshow", "  - 슬라이드쇼에서 비디오 제외"),
    ],
    ids=["menu-item", "menu-setting", "video-sub-option"],
)
def test_slideshow_menu_texts_are_the_users_words(
    string_id: int, english: str, korean: str
) -> None:
    """The menu item (#30420), its setting (#30616) and sub-option (#30618) are the user's texts.

    The user gave them on 2026-11-26.

    Args:
        string_id: The string ID.
        english: The ``en_gb`` ``msgid``.
        korean: The ``ko_kr`` ``msgstr``.
    """
    shown = (_read_strings("en_gb")[string_id][0], _read_strings("ko_kr")[string_id][1])

    assert shown == (english, korean)


@pytest.mark.parametrize(
    ("string_id", "english"),
    [
        (30250, "All albums"),
        (30251, "System albums"),
        (30252, "User albums"),
        (30253, "Recently added albums"),
        (30254, "Random albums"),
        (30255, "Albums by years"),
        (30256, "Albums by places"),
    ],
)
def test_album_node_names_are_the_users_words(string_id: int, english: str) -> None:
    """The seven album node names (PRD §7.6.1) are the English names the user chose (2026-11-26).

    Args:
        string_id: The string ID.
        english: The ``en_gb`` ``msgid``.
    """
    assert _read_strings("en_gb")[string_id][0] == english


def test_slideshow_menu_item_differs_from_kodis_own_recursive_slideshow() -> None:
    """Kodi adds its own "Recursive slideshow" (string 13318) to every folder; ours must differ.

    Kodi's Korean text for 13318 is "순환 슬라이드쇼".
    """
    english = _read_strings("en_gb")[30420][0]
    korean = _read_strings("ko_kr")[30420][1]

    assert (english == "Recursive slideshow", korean == "순환 슬라이드쇼") == (False, False)


def test_retry_message_formats_job_reason_and_action() -> None:
    """The FR-052 retry message has fields for the failed job, the reason, and the action."""
    retry_messages = [
        msgid
        for msgid, _ in _read_strings("en_gb").values()
        if _placeholders(msgid) == {"job", "reason", "action"}
    ]

    assert len(retry_messages) == 1


@pytest.mark.parametrize(
    ("string_id", "shown"),
    [
        pytest.param(30307, "비디오 클립", id="videos-are-video-clips-as-the-system-albums-say"),
        pytest.param(30310, "촬영일", id="condition-field-date-taken"),
        pytest.param(30311, "등록일", id="condition-field-date-added"),
        pytest.param(30322, "최근 N일 이내", id="within-days"),
        pytest.param(30323, "비어 있음", id="is-empty"),
        pytest.param(30324, "비어 있지 않음", id="is-not-empty"),
        pytest.param(30329, "시작함", id="starts-with"),
        pytest.param(30332, "촬영 시각", id="sort-time-taken"),
        pytest.param(30333, "등록 시각", id="sort-time-added"),
    ],
)
def test_korean_smart_album_names_are_the_prds_words(string_id: int, shown: str) -> None:
    """The smart manager's condition and sort names are the words of PRD §7.8 and the UI spec.

    Args:
        string_id: The string.
        shown: Its Korean text.
    """
    assert _read_strings("ko_kr")[string_id][1] == shown


def test_sorting_by_time_uses_the_time_names_not_the_date_condition_names() -> None:
    """Sorts say 촬영 시각 and 등록 시각 (UI spec §4); conditions say 촬영일 and 등록일."""
    korean = _read_strings("ko_kr")
    sort_names = smart_manager._SORT_NAMES
    field_names = smart_manager._FIELD_NAMES

    assert (korean[sort_names["taken_at"]][1], korean[sort_names["added_at"]][1]) == (
        "촬영 시각",
        "등록 시각",
    )
    assert (korean[field_names["taken"]][1], korean[field_names["added"]][1]) == (
        "촬영일",
        "등록일",
    )


def test_representative_date_field_is_named_date_in_both_languages() -> None:
    """The representative date, the date category's default field, reads Date and 날짜 (T239)."""
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")
    string_id = smart_manager._FIELD_NAMES["rep_date"]

    assert (english[string_id][0], korean[string_id][1]) == ("Date", "날짜")


def test_sorting_by_the_representative_date_is_named_date_in_both_languages() -> None:
    """The sort by the representative date reads Date and 날짜, as its condition field does."""
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")
    string_id = smart_manager._SORT_NAMES["rep_date"]

    assert (english[string_id][0], korean[string_id][1]) == ("Date", "날짜")


def test_date_window_backspace_reads_backspace_and_korean_jiugi() -> None:
    """The date window's Backspace button says 지우기 in Korean (album-manager-ui §4, T238)."""
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")
    string_id = int(_shipped_label(common.DATE_BACKSPACE))

    assert (english[string_id][0], korean[string_id][1]) == ("Backspace", "지우기")


def test_day_count_title_reads_days_and_korean_ilsu() -> None:
    """The date window entering a day count is titled Days, 일수 in Korean (T241)."""
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")
    string_id = smart_manager._DAYS

    assert (english[string_id][0], korean[string_id][1]) == ("Days", "일수")


def _shipped_label(control_id: int) -> str:
    """Give the add-on string ID a date window button shows.

    Args:
        control_id: The button.

    Returns:
        The ID, as written in ``$ADDON[script.picturelib <id>]``.
    """
    root = ET.parse(REPO_ROOT / "resources/skins/Default/1080i/script-picturelib-date.xml")
    (control,) = [c for c in root.getroot().iter("control") if c.get("id") == str(control_id)]
    match = re.match(r"^\$ADDON\[script\.picturelib (\d+)\]$", control.findtext("label", ""))
    assert match is not None
    return match.group(1)


def test_korean_check_button_is_the_users_word() -> None:
    """The smart manager's Check button says 확인 (user decision 2026-11-29, T224).

    It is the same word as the OK button (30001), which the user chose deliberately.
    """
    korean = _read_strings("ko_kr")

    assert (korean[30345][1], korean[30001][1]) == ("확인", "확인")


def test_check_cycle_notice_is_the_users_text_without_not_saved() -> None:
    """Check's cycle notice says the albums refer to each other, not "Not saved" (T228).

    It keeps the ``{albums}`` chain of Save's notice (30233), which still says "Not saved".
    """
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")

    assert (english[30358][0], korean[30358][1]) == (
        "These albums refer to each other: {albums}",
        "앨범이 서로를 참조합니다: {albums}",
    )


def test_no_conditions_refusal_is_the_users_text() -> None:
    """The refusal of a smart album without conditions is the user's sentence (T227)."""
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")

    assert (english[30359][0], korean[30359][1]) == (
        "This smart album has no conditions, so it would be empty."
        " Add a date, place, folder, album or path condition.",
        "조건이 없는 스마트 앨범은 비어 있습니다."
        " 날짜, 장소, 폴더, 앨범, 경로 조건을 하나 이상 넣으세요.",
    )


def test_path_row_strings_are_the_contracts_words() -> None:
    """The path heading, subject, operators and ``in`` refusal use the approved bilingual text."""
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")

    assert [(english[i][0], korean[i][1]) for i in range(30366, 30371)] == [
        ("Path", "경로"),
        ("Items", "항목"),
        ("are under", "하위 경로에 있음"),
        ("are in", "폴더 안에 있음"),
        (
            '"are in" can only be used as the album\'s only condition. Remove the other '
            'conditions, or choose "are under".',
            '"폴더 안에 있음"은 앨범의 유일한 조건일 때만 쓸 수 있습니다. 다른 조건을 '
            '지우거나 "하위 경로에 있음"을 고르세요.',
        ),
    ]


def test_album_row_subject_is_the_users_text() -> None:
    """An album row names what is in the album where other rows have a field (2026-12-01)."""
    english, korean = _read_strings("en_gb"), _read_strings("ko_kr")

    assert (english[30362][0], korean[30362][1]) == ("The Picture/Clip", "사진/비디오 클립")


@pytest.mark.parametrize(
    ("string_id", "fields", "shown"),
    [
        (30504, {}, "내보낼 폴더"),
        (30505, {"records": 3, "albums": 1}, "3 레코드, 1 앨범을 내보냈습니다."),
        (30506, {"count": 2}, "손상된 2 앨범은 제외했습니다."),
        (30507, {}, "가져올 파일"),
        (30508, {}, "PictureLib 내보내기 파일이 아니거나 읽을 수 없습니다."),
        (
            30509,
            {},
            "더 새 버전의 PictureLib에서 만든 파일입니다. 애드온을 업데이트한 뒤 다시 시도하세요.",
        ),
        (30510, {}, "파일 내용이 형식에 맞지 않아 가져오지 않았습니다. 로그를 확인하세요."),
        (30511, {}, "백업을 만들지 못해 가져오지 않았습니다."),
        (30512, {"records": 3, "albums": 1}, "추가: 3 레코드, 1 앨범"),
        (30513, {"records": 4, "albums": 5}, "갱신: 4 레코드, 5 앨범"),
        (30514, {"records": 8, "albums": 0}, "건너뛰는 항목(레코드 8, 앨범 0)"),
        (30524, {"count": 1}, "이미 있음 1"),
        (30525, {"count": 8}, "사진 소스 없음 8"),
        (30526, {"count": 3}, "접근 불가 3"),
        (30515, {"renamed": 1, "albums": 2}, "이름이 바뀌는 앨범 1, 구성원·조건이 빠지는 앨범 2"),
        (
            30516,
            {"sources": "/old/P, smb://nas/사진"},
            "미등록 사진 소스: /old/P, smb://nas/사진",
        ),
        (
            30517,
            {"summary": "추가: 1 레코드, 0 앨범"},
            "추가: 1 레코드, 0 앨범[CR][CR]가져올까요?",
        ),
        (30527, {}, "가져오기 요약"),
        (30518, {"records": 3, "albums": 7}, "3 레코드, 7 앨범을 가져왔습니다."),
        (
            30519,
            {"records": 7, "albums": 2},
            "이미 있거나 가져올 수 없는 항목(7 레코드, 2 앨범)은 건너뛰었습니다."
            "[CR]로그를 확인하세요.",
        ),
        (
            30520,
            {"count": 2, "albums": "가족 여행, 빈 앨범"},
            "빈 앨범 2개가 생성되었습니다: 가족 여행, 빈 앨범",
        ),
        (
            30521,
            {},
            '"빈 앨범 자동 삭제"가 켜져 있으면 다음에 사진이나 앨범을 삭제할 때'
            "[CR](라이브러리 정리 포함) 함께 지워집니다.",
        ),
    ],
)
def test_korean_import_and_export_texts_are_the_users_approved_wording(
    string_id: int, fields: dict[str, object], shown: str
) -> None:
    """Export, import and their dialogs say what export-format §1, §3, §4 give (2026-12-03).

    Counts carry no ``(s)`` and records are "레코드". The fakes show only English, so this is the
    check the Korean text gets.

    Args:
        string_id: The string ID.
        fields: Values for its placeholders.
        shown: The text the user sees.
    """
    assert _read_strings("ko_kr")[string_id][1].format(**fields) == shown


def test_korean_export_write_failure_is_the_users_sentence() -> None:
    """The export's write failure reads as the user approved it (2026-12-03, real Kodi check).

    It is the FR-052 template (#30006) with the export's label (#30612), its reason (#30522) and
    what to check (#30523). The fakes show only English, so this is the check the Korean gets.
    """
    korean = _read_strings("ko_kr")

    shown = korean[30006][1].format(
        job=korean[30612][1], reason=korean[30522][1], action=korean[30523][1]
    )

    assert shown == (
        "내보내기 실패: 선택한 폴더에 파일을 쓸 수 없습니다. 쓰기 권한과 남은 공간을 확인하세요."
    )


@pytest.mark.parametrize(("language", "column"), [("en_gb", 0), ("ko_kr", 1)])
def test_empty_album_note_of_the_import_names_the_setting_by_its_label(
    language: str, column: int
) -> None:
    """The note after the import's empty albums (#30521) quotes the setting's label (#30610).

    Catches: the note naming a setting the user cannot find, after either text changes.

    Args:
        language: Kodi language folder suffix.
        column: 0 for the ``msgid`` (English), 1 for the ``msgstr``.
    """
    strings = _read_strings(language)

    assert f'"{strings[30610][column]}"' in strings[30521][column]
