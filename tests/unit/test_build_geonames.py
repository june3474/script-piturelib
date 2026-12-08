"""Tests for the development tool ``tools/build_geonames.py`` (tasks T054, research R10).

The inputs mimic the GeoNames dumps: ``cities15000.txt`` has 19 tab-separated columns (name in
column 2, latitude/longitude in 5/6, country code in 9) and ``countryInfo.txt`` has ``#`` comment
lines and the English country name in column 5. The output is read back as gzip UTF-8 text and with
``picturelib.media.geocode``, which ships with the addon. Feature codes are in column 8: ``PPLX``
("section of populated place", a district) rows are left out, every other code is kept. The
population is column 15; the geocoder uses it to prefer a much larger city close by.
"""

from __future__ import annotations

import gzip
import subprocess
import sys
from pathlib import Path

import pytest
from picturelib.media.geocode import Geocoder

from tools import build_geonames

TOOL = Path(__file__).resolve().parents[2] / "tools" / "build_geonames.py"
CITIES = (
    "1835848\tSeoul\tSeoul\tSeul,서울\t37.566\t126.9784\tP\tPPLC\tKR\t\t11\t\t\t\t10349312\t\t38\t"
    "Asia/Seoul\t2024-01-01\n"
    "1832427\t서귀포\tSeogwipo\t\t33.25333\t126.56181\tP\tPPLA2\tKR\t\t17\t\t\t\t155691\t\t50\t"
    "Asia/Seoul\t2024-01-01\n"
    "2657896\tZürich\tZurich\tZurigo\t47.36667\t8.55\tP\tPPLA\tCH\t\t25\t112\t261\t\t341730\t\t409\t"
    "Europe/Zurich\t2024-01-01\n"
    "2147714\tSydney\tSydney\t\t-33.86785\t151.20732\tP\tPPLA\tAU\t\t02\t\t\t\t4627345\t\t58\t"
    "Australia/Sydney\t2024-01-01\n"
)
# Real dump rows (alternate names cut): a capital (PPLC), one of its districts coded PPLX, and a
# Paris district that GeoNames codes PPL, which is kept.
CITIES_WITH_A_SECTION = (
    "3169070\tRome\tRome\tRoma\t41.89193\t12.51133\tP\tPPLC\tIT\t\t07\tRM\t058091\t\t2318895\t20\t52\t"
    "Europe/Rome\t2025-07-22\n"
    "6545157\tEsquilino\tEsquilino\t\t41.89931\t12.5139\tP\tPPLX\tIT\t\t07\tRM\t058091\t05809102\t"
    "21263\t\t56\tEurope/Rome\t2026-03-30\n"
    "3013131\tParis 04 Hôtel-de-Ville\tParis 04 Hotel-de-Ville\tIVe\t48.8601\t2.3507\tP\tPPL\tFR\t"
    "\t11\t75\t751\t75056\t27332\t\t44\tEurope/Paris\t2026-03-30\n"
)
COUNTRY_INFO = (
    "# GeoNames.org Country Information\n"
    "#ISO\tISO3\tISO-Numeric\tfips\tCountry\tCapital\tArea(in sq km)\tPopulation\tContinent\ttld\t"
    "CurrencyCode\tCurrencyName\tPhone\tPostal Code Format\tPostal Code Regex\tLanguages\t"
    "geonameid\tneighbours\tEquivalentFipsCode\n"
    "AU\tAUS\t036\tAS\tAustralia\tCanberra\t7686850\t24992369\tOC\t.au\tAUD\tDollar\t61\t####\t"
    "^(\\d{4})$\ten-AU\t2077456\t\t\n"
    "CH\tCHE\t756\tSZ\tSwitzerland\tBern\t41290\t8516543\tEU\t.ch\tCHF\tFranc\t41\t####\t"
    "^(\\d{4})$\tde-CH,fr-CH,it-CH,rm\t2658434\tDE,IT,LI,FR,AT\t\n"
    "KR\tKOR\t410\tKS\tSouth Korea\tSeoul\t98480\t51635256\tAS\t.kr\tKRW\tWon\t82\tSEOUL ###-###\t"
    "^(?:SEOUL)*(\\d{6})$\tko-KR,en\t1835841\tKP\t\n"
)


def _inputs(tmp_path: Path, cities_text: str = CITIES) -> list[str]:
    """Write the two input files and choose the output path.

    Args:
        tmp_path: pytest's per-test directory.
        cities_text: The content of ``cities15000.txt``.

    Returns:
        The tool arguments: cities file, country file, output file.
    """
    cities = tmp_path / "cities15000.txt"
    countries = tmp_path / "countryInfo.txt"
    cities.write_text(cities_text, encoding="utf-8")
    countries.write_text(COUNTRY_INFO, encoding="utf-8")
    return [str(cities), str(countries), str(tmp_path / "out.tsv.gz")]


def _output_lines(path: str) -> list[str]:
    """Read the output file as gzip-compressed UTF-8 text.

    Args:
        path: The output file.

    Returns:
        Its lines without line ends.
    """
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return file.read().splitlines()


def test_city_rows_have_name_code_latitude_longitude_population(tmp_path: Path) -> None:
    """Every city becomes ``name, code, latitude, longitude, population`` in input order.

    Names stay UTF-8; the population is GeoNames column 15, written as an integer.

    Args:
        tmp_path: pytest's per-test directory.
    """
    arguments = _inputs(tmp_path)

    assert build_geonames.main(arguments) == 0

    rows = [line for line in _output_lines(arguments[2]) if not line.startswith("#")]
    assert rows == [
        "Seoul\tKR\t37.566\t126.9784\t10349312",
        "서귀포\tKR\t33.25333\t126.56181\t155691",
        "Zürich\tCH\t47.36667\t8.55\t341730",
        "Sydney\tAU\t-33.86785\t151.20732\t4627345",
    ]


def test_an_empty_population_is_written_as_zero(tmp_path: Path) -> None:
    """A row whose population column is empty is kept, with population 0.

    Args:
        tmp_path: pytest's per-test directory.
    """
    no_population = (
        "1\tNowhere\tNowhere\t\t10.5\t20.5\tP\tPPL\tXX\t\t00\t\t\t\t\t\t0\tEtc/UTC\t2024-01-01\n"
    )
    arguments = _inputs(tmp_path, no_population)

    build_geonames.main(arguments)

    rows = [line for line in _output_lines(arguments[2]) if not line.startswith("#")]
    assert rows == ["Nowhere\tXX\t10.5\t20.5\t0"]


def test_sections_of_a_populated_place_are_left_out(tmp_path: Path) -> None:
    """A ``PPLX`` row (a district) is dropped; the other rows keep their file order.

    Without this filter a district near a city centre is nearer than the city itself, so a photo
    taken in central Rome is placed in "Esquilino" instead of "Rome" (research R10).

    Args:
        tmp_path: pytest's per-test directory.
    """
    arguments = _inputs(tmp_path, CITIES_WITH_A_SECTION)

    build_geonames.main(arguments)

    rows = [line for line in _output_lines(arguments[2]) if not line.startswith("#")]
    assert rows == [
        "Rome\tIT\t41.89193\t12.51133\t2318895",
        "Paris 04 Hôtel-de-Ville\tFR\t48.8601\t2.3507\t27332",
    ]


def test_summary_counts_only_the_kept_cities(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The printed summary counts the cities written, not the rows read.

    Args:
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    build_geonames.main(_inputs(tmp_path, CITIES_WITH_A_SECTION))

    assert ": 2 cities, 3 countries, " in capsys.readouterr().out


def test_a_row_cut_before_the_feature_code_stops_the_build(tmp_path: Path) -> None:
    """A row of 7 columns (a truncated dump) fails loudly and leaves no output file.

    Args:
        tmp_path: pytest's per-test directory.
    """
    truncated = "6545157\tEsquilino\tEsquilino\t\t41.89931\t12.5139\tP\n"
    arguments = _inputs(tmp_path, CITIES_WITH_A_SECTION + truncated)

    with pytest.raises(IndexError):
        build_geonames.main(arguments)

    assert not Path(arguments[2]).exists()


def test_header_has_the_country_table(tmp_path: Path) -> None:
    """The header maps each ``countryInfo`` code to its English name; comment lines are skipped.

    Args:
        tmp_path: pytest's per-test directory.
    """
    arguments = _inputs(tmp_path)

    build_geonames.main(arguments)

    countries = [line for line in _output_lines(arguments[2]) if line.startswith("#country\t")]
    assert countries == [
        "#country\tAU\tAustralia",
        "#country\tCH\tSwitzerland",
        "#country\tKR\tSouth Korea",
    ]


def test_header_credits_geonames_under_cc_by_4(tmp_path: Path) -> None:
    """The data file carries the GeoNames CC BY 4.0 attribution the license requires.

    Args:
        tmp_path: pytest's per-test directory.
    """
    arguments = _inputs(tmp_path)

    build_geonames.main(arguments)

    lines = _output_lines(arguments[2])
    notes = [line for line in lines if line.startswith("#") and not line.startswith("#country\t")]
    assert any("GeoNames" in note and "CC BY 4.0" in note for note in notes)
    assert lines.index(notes[0]) == 0  # before any data


def test_geocoder_reads_the_output(tmp_path: Path) -> None:
    """``media/geocode.py`` finds the cities and English country names in the built file.

    Args:
        tmp_path: pytest's per-test directory.
    """
    arguments = _inputs(tmp_path)
    build_geonames.main(arguments)

    geocoder = Geocoder.load(arguments[2])

    assert geocoder.lookup(37.5665, 126.978) == ("South Korea", "Seoul")
    assert geocoder.lookup(33.25, 126.56) == ("South Korea", "서귀포")
    assert geocoder.lookup(47.37, 8.54) == ("Switzerland", "Zürich")
    assert geocoder.lookup(-33.87, 151.21) == ("Australia", "Sydney")


def test_warns_when_the_file_is_over_the_size_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Above the R10 limit the file is still written, with a warning on stderr.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: Lowers the limit so a tiny file exceeds it.
        capsys: Captures the tool's output.
    """
    monkeypatch.setattr(build_geonames, "MAX_BYTES", 10)
    arguments = _inputs(tmp_path)

    assert build_geonames.main(arguments) == 0

    assert Path(arguments[2]).stat().st_size > 10
    assert capsys.readouterr().err != ""


def test_no_warning_within_the_size_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file within the limit produces no warning.

    Args:
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    build_geonames.main(_inputs(tmp_path))

    assert capsys.readouterr().err == ""


def test_runs_as_an_isolated_script(tmp_path: Path) -> None:
    """``python -I tools/build_geonames.py CITIES COUNTRIES OUTPUT`` builds the file.

    Args:
        tmp_path: pytest's per-test directory.
    """
    arguments = _inputs(tmp_path)

    result = subprocess.run(
        [sys.executable, "-I", str(TOOL), *arguments],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Sydney\tAU\t-33.86785\t151.20732\t4627345" in _output_lines(arguments[2])
