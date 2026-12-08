r"""Build ``resources/data/geonames-cities15000.tsv.gz`` from the GeoNames dumps (tasks T054, R10).

Download https://download.geonames.org/export/dump/cities15000.zip (unzip it) and
https://download.geonames.org/export/dump/countryInfo.txt, then run::

    python -I tools/build_geonames.py cities15000.txt countryInfo.txt \
        resources/data/geonames-cities15000.tsv.gz

The output is gzip-compressed UTF-8 text, read by ``picturelib.media.geocode``:

- ``#attribution<TAB>...``: the GeoNames CC BY 4.0 credit;
- ``#country<TAB>CC<TAB>English name``: one line per ``countryInfo`` row;
- ``name<TAB>CC<TAB>latitude<TAB>longitude<TAB>population``: one line per city; the population
  is an integer (0 if the dump leaves it empty).

Rows with the feature code ``PPLX`` ("section of populated place": districts and neighbourhoods)
are omitted. Near a city centre they are nearer than the city itself, so the nearest-city lookup
would name a district ("Esquilino" for central Rome) instead of the city (research R10). Districts
that GeoNames codes as ordinary places (``PPL``, ``PPLA3``...) stay; the geocoder uses the
population to answer a much larger city close by instead of them (task T196).

A warning goes to stderr if the file is over the R10 size limit. This tool is not packaged.
"""

from __future__ import annotations

import argparse
import gzip
import os
import sys
from typing import Iterator, Sequence, Tuple

MAX_BYTES = 2_000_000  # research R10: the bundled compressed file is at most 2 MB
ATTRIBUTION = (
    "#attribution\tData from GeoNames (https://www.geonames.org/): cities15000 and countryInfo, "
    "licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). "
    "Converted by tools/build_geonames.py."
)

_City = Tuple[str, str, float, float, int]
_SECTION = "PPLX"  # GeoNames feature code of a district, left out


def _rows(path: str) -> Iterator[list[str]]:
    """Read the data rows of a GeoNames tab-separated UTF-8 file.

    Args:
        path: The file.

    Yields:
        The columns of each line that is neither empty nor a ``#`` comment.
    """
    with open(path, encoding="utf-8", newline="") as file:
        for line in file:
            text = line.rstrip("\r\n")
            if text and not text.startswith("#"):
                yield text.split("\t")


def read_countries(path: str) -> list[tuple[str, str]]:
    """Read the country codes and English names from ``countryInfo.txt``.

    Args:
        path: The file.

    Returns:
        ``(ISO code, country name)`` pairs in file order.
    """
    return [(columns[0], columns[4]) for columns in _rows(path)]


def read_cities(path: str) -> list[_City]:
    """Read the cities from ``cities15000.txt``, without the ``PPLX`` sections.

    Args:
        path: The file.

    Returns:
        ``(name, country code, latitude, longitude, population)`` in file order; an empty
        population is 0.

    Raises:
        IndexError: If a row has fewer than 15 columns.
        ValueError: If a latitude, longitude, or population is not a number.
    """
    return [
        (columns[1], columns[8], float(columns[4]), float(columns[5]), int(columns[14] or 0))
        for columns in _rows(path)
        if columns[7] != _SECTION
    ]


def write_data(path: str, countries: Sequence[tuple[str, str]], cities: Sequence[_City]) -> None:
    """Write the data file.

    Args:
        path: The output file.
        countries: ``(code, English name)`` pairs.
        cities: ``(name, code, latitude, longitude, population)`` rows.
    """
    with gzip.open(path, "wt", encoding="utf-8", newline="\n") as file:
        file.write(ATTRIBUTION + "\n")
        for code, name in countries:
            file.write(f"#country\t{code}\t{name}\n")
        for name, code, latitude, longitude, population in cities:
            file.write(f"{name}\t{code}\t{latitude}\t{longitude}\t{population}\n")


def main(argv: Sequence[str] | None = None) -> int:
    """Convert the GeoNames dumps and report the result.

    Args:
        argv: The arguments (cities file, country file, output file); ``None`` reads ``sys.argv``.

    Returns:
        The exit status, 0.
    """
    parser = argparse.ArgumentParser(description="Build the PictureLib reverse geocoding data.")
    parser.add_argument("cities", help="GeoNames cities15000.txt")
    parser.add_argument("country_info", help="GeoNames countryInfo.txt")
    parser.add_argument("output", help="the .tsv.gz file to write")
    arguments = parser.parse_args(argv)
    countries = read_countries(arguments.country_info)
    cities = read_cities(arguments.cities)
    write_data(arguments.output, countries, cities)
    size = os.path.getsize(arguments.output)
    print(f"{arguments.output}: {len(cities)} cities, {len(countries)} countries, {size} bytes")
    if size > MAX_BYTES:
        print(f"warning: {size} bytes is over the {MAX_BYTES}-byte limit (R10)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
