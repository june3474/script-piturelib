"""Tests for reading Kodi's regional short date format, ``ui/date_format.py`` (T237).

The table holds every ``shortDateFormats`` entry of Kodi 21.3 ``xbmc/LangInfo.cpp`` (the first,
``DD/MM/YYYY``, is also the regional default) in both forms Kodi gives it: the Kodi 21
``getRegion('dateshortraw')`` raw form and the Kodi 20.5 ``getRegion('dateshort')`` strftime form.
The strftime forms were worked out by hand from 20.5 ``ModuleXbmc.cpp`` ``getRegion``, which
replaces ``MM`` -> ``%m``, ``DD`` -> ``%d``, ``M`` -> ``%-m``, ``D`` -> ``%-d`` (``%#m``, ``%#d`` on
Windows), ``YYYY`` -> ``%Y`` in that order and leaves ``mmm`` and ``YY`` as they are.
"""

from __future__ import annotations

import random

import pytest
from picturelib.ui import date_format
from picturelib.ui.date_format import DateFormat, Part

# (Kodi 21 raw form, Kodi 20.5 strftime form, normalised template)
KODI_SHORT_DATE_FORMATS = [
    ("DD/MM/YYYY", "%d/%m/%Y", "DD/MM/YYYY"),
    ("MM/DD/YYYY", "%m/%d/%Y", "MM/DD/YYYY"),
    ("YYYY/MM/DD", "%Y/%m/%d", "YYYY/MM/DD"),
    ("D/M/YYYY", "%-d/%-m/%Y", "DD/MM/YYYY"),
    ("DD-MM-YYYY", "%d-%m-%Y", "DD-MM-YYYY"),
    ("MM-DD-YYYY", "%m-%d-%Y", "MM-DD-YYYY"),
    ("YYYY-MM-DD", "%Y-%m-%d", "YYYY-MM-DD"),
    ("YYYY-M-D", "%Y-%-m-%-d", "YYYY-MM-DD"),
    ("DD.MM.YYYY", "%d.%m.%Y", "DD.MM.YYYY"),
    ("DD.M.YYYY", "%d.%-m.%Y", "DD.MM.YYYY"),
    ("D.M.YYYY", "%-d.%-m.%Y", "DD.MM.YYYY"),
    ("D. M. YYYY", "%-d. %-m. %Y", "DD. MM. YYYY"),
    ("YYYY.MM.DD", "%Y.%m.%d", "YYYY.MM.DD"),
    ("D-mmm-YY", "%-d-mmm-YY", "DD-MM-YYYY"),
    ("DD-mmm-YY", "%d-mmm-YY", "DD-MM-YYYY"),
    ("D mmm YY", "%-d mmm YY", "DD MM YYYY"),
    ("DD mmm YY", "%d mmm YY", "DD MM YYYY"),
]


@pytest.mark.parametrize(
    ("raw", "strftime", "template"),
    KODI_SHORT_DATE_FORMATS,
    ids=[raw for raw, _, _ in KODI_SHORT_DATE_FORMATS],
)
def test_kodi_21_raw_form_is_normalised_to_two_digit_day_month_and_four_digit_year(
    raw: str, strftime: str, template: str
) -> None:
    """Kodi 21 ``dateshortraw`` becomes the template the window shows.

    Args:
        raw: The Kodi 21 raw form.
        strftime: The Kodi 20.5 form (unused here).
        template: The expected template.
    """
    assert date_format.parse(raw).template == template


@pytest.mark.parametrize(
    ("raw", "strftime", "template"),
    KODI_SHORT_DATE_FORMATS,
    ids=[strftime for _, strftime, _ in KODI_SHORT_DATE_FORMATS],
)
def test_kodi_20_strftime_form_gives_the_same_format_as_the_raw_form(
    raw: str, strftime: str, template: str
) -> None:
    """Kodi 20.5 ``dateshort`` of a setting reads the same as Kodi 21 ``dateshortraw`` of it.

    Args:
        raw: The Kodi 21 raw form.
        strftime: The Kodi 20.5 form.
        template: The expected template.
    """
    parsed = date_format.parse(strftime)

    assert (parsed.template, parsed) == (template, date_format.parse(raw))


@pytest.mark.parametrize(
    ("text", "template"),
    [("%#d/%#m/%Y", "DD/MM/YYYY"), ("%Y-%#m-%#d", "YYYY-MM-DD")],
)
def test_windows_strftime_flag_reads_like_the_dash_flag(text: str, template: str) -> None:
    """Kodi 20.5 on Windows writes ``%#d`` and ``%#m`` for the single-digit day and month.

    Args:
        text: The Windows form.
        template: The expected template.
    """
    assert date_format.parse(text).template == template


@pytest.mark.parametrize(
    ("text", "order"),
    [
        ("DD/MM/YYYY", ("day", "month", "year")),
        ("MM/DD/YYYY", ("month", "day", "year")),
        ("YYYY-MM-DD", ("year", "month", "day")),
        ("%d.%m.%Y", ("day", "month", "year")),
    ],
)
def test_order_lists_the_numeric_kinds_in_display_order(text: str, order: tuple[str, ...]) -> None:
    """``order`` is the order of the day, month and year blocks.

    Args:
        text: The format.
        order: The expected order.
    """
    assert date_format.parse(text).order == order


def test_parts_keep_the_literals_between_the_blocks() -> None:
    """Literals keep their spaces and adjacent literal characters merge into one part."""
    assert date_format.parse("D. M. YYYY").parts == (
        Part("day"),
        Part("text", ". "),
        Part("month"),
        Part("text", ". "),
        Part("year"),
    )


@pytest.mark.parametrize(
    ("text", "template"),
    [
        ("YYYY'년 'MM'월 'DD'일'", "YYYY년 MM월 DD일"),
        ("DD 'de' MM 'de' YYYY", "DD de MM de YYYY"),
        ("DD'/'MM'/'YYYY", "DD/MM/YYYY"),
        ("YYYY'''-'''MM-DD", "YYYY'-'MM-DD"),
        ("'D'DD.MM.YYYY", "DDD.MM.YYYY"),
        ("DD.MM.YYYY 'tail", "DD.MM.YYYY tail"),
    ],
    ids=["cjk", "words", "slash", "doubled-quote", "letter", "unterminated"],
)
def test_quoted_text_is_a_literal(text: str, template: str) -> None:
    """Text in single quotes is literal, ``''`` in it is one quote, as Kodi parses it.

    Args:
        text: The format.
        template: The expected template.
    """
    assert date_format.parse(text).template == template


def test_quoted_letters_are_not_blocks() -> None:
    """A quoted ``D`` is text, so it adds no second day block."""
    assert date_format.parse("'D'DD.MM.YYYY").parts[0] == Part("text", "D")


@pytest.mark.parametrize(
    ("text", "template"),
    [
        ("DDDD, DD/MM/YYYY", ", DD/MM/YYYY"),
        ("ddd DD.MM.YYYY", " DD.MM.YYYY"),
        ("%a %d/%m/%Y", " DD/MM/YYYY"),
        ("%A, %d.%m.%Y", ", DD.MM.YYYY"),
    ],
)
def test_weekday_names_are_dropped(text: str, template: str) -> None:
    """A weekday (three or more ``D``/``d``, ``%a``, ``%A``) is no block and no literal.

    Args:
        text: The format.
        template: The expected template.
    """
    assert date_format.parse(text).template == template


@pytest.mark.parametrize(
    ("text", "template"),
    [("DD MMMM YYYY", "DD MM YYYY"), ("%d %b %Y", "DD MM YYYY"), ("%B %d, %Y", "MM DD, YYYY")],
)
def test_month_names_are_two_digit_months(text: str, template: str) -> None:
    """A month name (``mmm``, ``MMMM``, ``%b``, ``%B``) becomes the two-digit month.

    Args:
        text: The format.
        template: The expected template.
    """
    assert date_format.parse(text).template == template


@pytest.mark.parametrize(
    ("text", "template"),
    [("DD.MM.yy", "DD.MM.YYYY"), ("%d/%m/%y", "DD/MM/YYYY"), ("YYYYY-MM-DD", "YYYY-MM-DD")],
)
def test_any_year_run_is_a_four_digit_year(text: str, template: str) -> None:
    """A year of any length or case, and ``%y``, becomes ``YYYY``.

    Args:
        text: The format.
        template: The expected template.
    """
    assert date_format.parse(text).template == template


def test_other_strftime_directives_are_dropped() -> None:
    """A directive that is not a date part (``%H``, ``%j``, ``%%``) adds nothing."""
    assert date_format.parse("%d/%m/%Y%H%j%%").template == "DD/MM/YYYY"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "hello",
        "DD/MM",
        "MM/YYYY",
        "DD/YYYY",
        "DD/MM/YYYY DD",
        "DD/MM/YYYY/MM",
        "YYYY-MM-DD YYYY",
        "%d/%m/%Y %d",
        "DdMM.YYYY",
        "'DD/MM/YYYY'",
        "%",
        "%-",
        "2026-12-01",
        "DDDD",
    ],
)
def test_format_without_exactly_one_day_month_and_year_is_the_default(text: str) -> None:
    """Missing, duplicate or no parts at all give ``YYYY-MM-DD``.

    ``2026-12-01`` is what Kodi 21 ``dateshort`` gives (a formatted date, not a format).

    Args:
        text: The format.
    """
    parsed = date_format.parse(text)

    assert (parsed.template, parsed.order) == ("YYYY-MM-DD", ("year", "month", "day"))


def test_default_is_year_month_day_with_dashes() -> None:
    """``DEFAULT`` is the ISO order the window falls back to."""
    assert date_format.DEFAULT.parts == (
        Part("year"),
        Part("text", "-"),
        Part("month"),
        Part("text", "-"),
        Part("day"),
    )


def test_parse_never_raises_and_always_gives_one_of_each_block() -> None:
    """Random short strings of format characters never break the scanner."""
    rng = random.Random(237)
    alphabet = "DdMmYy%-#'/. ,abBH년월일"
    for _ in range(5000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))

        parsed = date_format.parse(text)

        assert isinstance(parsed, DateFormat)
        assert sorted(parsed.order) == ["day", "month", "year"], text


# --- rendering a stored date (T240) ------------------------------------------------------------

# The table's formats with 2024-03-05 as each shows it: day and month two digits, year four.
RENDERED_2024_03_05 = {
    "DD/MM/YYYY": "05/03/2024",
    "MM/DD/YYYY": "03/05/2024",
    "YYYY/MM/DD": "2024/03/05",
    "D/M/YYYY": "05/03/2024",
    "DD-MM-YYYY": "05-03-2024",
    "MM-DD-YYYY": "03-05-2024",
    "YYYY-MM-DD": "2024-03-05",
    "YYYY-M-D": "2024-03-05",
    "DD.MM.YYYY": "05.03.2024",
    "DD.M.YYYY": "05.03.2024",
    "D.M.YYYY": "05.03.2024",
    "D. M. YYYY": "05. 03. 2024",
    "YYYY.MM.DD": "2024.03.05",
    "D-mmm-YY": "05-03-2024",
    "DD-mmm-YY": "05-03-2024",
    "D mmm YY": "05 03 2024",
    "DD mmm YY": "05 03 2024",
}


@pytest.mark.parametrize(
    ("raw", "strftime", "template"),
    KODI_SHORT_DATE_FORMATS,
    ids=[raw for raw, _, _ in KODI_SHORT_DATE_FORMATS],
)
def test_render_shows_an_iso_date_in_each_kodi_21_format(
    raw: str, strftime: str, template: str
) -> None:
    """A stored ``YYYY-MM-DD`` date shows in the format's order and literals, zero-padded.

    Args:
        raw: The Kodi 21 raw form.
        strftime: The Kodi 20.5 form (unused here).
        template: The normalised template (unused here).
    """
    assert date_format.render(date_format.parse(raw), "2024-03-05") == RENDERED_2024_03_05[raw]


@pytest.mark.parametrize(
    ("raw", "strftime", "template"),
    KODI_SHORT_DATE_FORMATS,
    ids=[strftime for _, strftime, _ in KODI_SHORT_DATE_FORMATS],
)
def test_render_shows_an_iso_date_in_each_kodi_20_strftime_format(
    raw: str, strftime: str, template: str
) -> None:
    """The Kodi 20.5 form of a setting shows a date as its Kodi 21 form does.

    Args:
        raw: The Kodi 21 raw form, the key of the expected text.
        strftime: The Kodi 20.5 form.
        template: The normalised template (unused here).
    """
    shown = date_format.render(date_format.parse(strftime), "2024-03-05")

    assert shown == RENDERED_2024_03_05[raw]


def test_render_in_the_default_format_is_the_iso_text() -> None:
    """Without a regional format the date shows as stored."""
    assert date_format.render(date_format.DEFAULT, "2024-03-05") == "2024-03-05"


@pytest.mark.parametrize(
    ("fmt", "value", "shown"),
    [
        ("DD/MM/YYYY", "0099-03-05", "05/03/0099"),
        ("DD/MM/YYYY", "0001-01-01", "01/01/0001"),
        ("MM/DD/YYYY", "9999-12-31", "12/31/9999"),
        ("D/M/YYYY", "2024-11-09", "09/11/2024"),
        ("DD/MM/YYYY", "2024-02-29", "29/02/2024"),
    ],
)
def test_render_pads_the_day_and_month_to_two_and_the_year_to_four_digits(
    fmt: str, value: str, shown: str
) -> None:
    """Boundary years and single-digit days and months keep their widths.

    Args:
        fmt: The regional format.
        value: The stored date.
        shown: The text shown.
    """
    assert date_format.render(date_format.parse(fmt), value) == shown


def test_render_keeps_korean_literals_whole() -> None:
    """A format with quoted Korean text shows it between the numbers, unchanged."""
    fmt = date_format.parse("YYYY'년 'MM'월 'DD'일'")

    assert date_format.render(fmt, "2024-03-05") == "2024년 03월 05일"


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        "2024-3-5",
        "2024-03-5",
        "20240305",
        "2024/03/05",
        "2024-02-30",
        "2023-02-29",
        "2024-13-01",
        "2024-00-10",
        "2024-01-00",
        "0000-01-01",
        " 2024-03-05",
        "2024-03-05 ",
        "2024-03-05\n",
        "2024-03-05T00:00",
        "２０２４-０３-０５",
        "2024-03-05' OR 1=1",
        "날짜",
        "30",
    ],
)
def test_render_returns_anything_but_an_exact_real_iso_date_unchanged(value: str) -> None:
    """A value that is not a real ``YYYY-MM-DD`` date shows as it is, never raising or blank.

    Args:
        value: The stored value.
    """
    assert date_format.render(date_format.parse("DD/MM/YYYY"), value) == value
