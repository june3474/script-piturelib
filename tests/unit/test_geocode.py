"""Tests for ``picturelib.media.geocode`` (tasks T048, research R10).

The data file is gzip-compressed UTF-8 text built by ``tools/build_geonames.py``:

- header lines start with ``#``; ``#country<TAB>CC<TAB>English name`` lines form the country table,
  other header lines (the GeoNames CC BY 4.0 attribution) are ignored;
- every other line is ``name<TAB>CC<TAB>latitude<TAB>longitude<TAB>population``; files built
  before task T196 have no population column.

Distances are great-circle (haversine) on a sphere of radius ~6371 km, so one degree of latitude is
~111.195 km. Expected distances in the comments were worked out by hand from that figure.

The lookup answers the nearest city within 50 km, unless a city of the same country with at least
10 times its population lies within 10 km of the position: then it answers the largest such city
(task T196, research R10), so a photo in a district of a metropolis is placed in the metropolis.
"""

from __future__ import annotations

import gzip
from pathlib import Path
from typing import Sequence, Tuple

import pytest
from picturelib.media.geocode import Geocoder

_Row = Tuple[object, ...]
ATTRIBUTION = "#attribution\tGeoNames (https://www.geonames.org/), CC BY 4.0"


def _write_data(path: Path, countries: Sequence[tuple[str, str]], cities: Sequence[_Row]) -> str:
    """Write a small data file in the shipped format.

    Args:
        path: Where to write.
        countries: ``(code, English name)`` pairs.
        cities: ``(name, code, latitude, longitude[, population])`` rows, written tab-separated.

    Returns:
        The path as a string.
    """
    lines = [ATTRIBUTION]
    lines += [f"#country\t{code}\t{name}" for code, name in countries]
    lines += ["\t".join(str(column) for column in row) for row in cities]
    with gzip.open(path, "wt", encoding="utf-8", newline="\n") as file:
        file.write("\n".join(lines) + "\n")
    return str(path)


def _geocoder(tmp_path: Path, *cities: _Row) -> Geocoder:
    """Load a geocoder over the given cities, with a country table for ``KR``, ``FR``, ``XX``.

    Args:
        tmp_path: pytest's per-test directory.
        *cities: The city rows.

    Returns:
        The geocoder.
    """
    countries = [("KR", "South Korea"), ("FR", "France"), ("XX", "Testland")]
    return Geocoder.load(_write_data(tmp_path / "cities.tsv.gz", countries, cities))


def test_nearest_city_with_english_country_name(tmp_path: Path) -> None:
    """A position in Seoul is Seoul, South Korea; the country comes from the table.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Seoul", "KR", 37.566, 126.9784),
        ("Incheon", "KR", 37.45646, 126.70515),  # ~26 km west
        ("Paris", "FR", 48.85341, 2.3488),
    )

    assert geocoder.lookup(37.5665, 126.978) == ("South Korea", "Seoul")


def test_nearer_city_in_the_next_cell_wins(tmp_path: Path) -> None:
    """The nearest city counts, not the first one in the position's own 1 degree cell.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Same cell", "XX", 37.90, 127.0),  # 8.9 km south, cell 37
        ("Next cell", "XX", 38.02, 127.0),  # 4.4 km north, cell 38
    )

    assert geocoder.lookup(37.98, 127.0) == ("Testland", "Next cell")


@pytest.mark.parametrize(
    ("offset", "want"),
    [
        (0.4450, ("Testland", "Centre")),  # 49.48 km
        (-0.4450, ("Testland", "Centre")),
        (0.4550, None),  # 50.59 km
        (-0.4550, None),
    ],
)
def test_50_km_limit(tmp_path: Path, offset: float, want: tuple[str, str] | None) -> None:
    """A city up to 50 km away is used; beyond that the position has no country or city.

    Args:
        tmp_path: pytest's per-test directory.
        offset: Degrees of latitude between the city and the position.
        want: The expected result.
    """
    geocoder = _geocoder(tmp_path, ("Centre", "XX", 10.5, 20.5))

    assert geocoder.lookup(10.5 + offset, 20.5) == want


def test_open_ocean_is_none(tmp_path: Path) -> None:
    """With no city in any nearby cell the result is ``None``.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(tmp_path, ("Seoul", "KR", 37.566, 126.9784))

    assert geocoder.lookup(0.0, -150.0) is None


@pytest.mark.parametrize(
    ("city_lon", "query_lon"),
    [
        (179.9, -179.9),  # 21.9 km apart across the antimeridian
        (-179.9, 179.9),
        (-179.95, 180.0),  # 180 is the same meridian as -180
        (180.0, -179.95),
    ],
)
def test_longitude_wraps_at_180(tmp_path: Path, city_lon: float, query_lon: float) -> None:
    """Cells on both sides of the antimeridian are neighbours.

    Args:
        tmp_path: pytest's per-test directory.
        city_lon: The city's longitude.
        query_lon: The position's longitude.
    """
    geocoder = _geocoder(tmp_path, ("Dateline", "XX", 10.0, city_lon))

    assert geocoder.lookup(10.0, query_lon) == ("Testland", "Dateline")


def test_high_latitude_searches_more_than_one_cell_of_longitude(tmp_path: Path) -> None:
    """At 75 deg N a city 1.7 deg of longitude away is 48.9 km away, two cells over.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(tmp_path, ("Arctic", "XX", 75.0, 10.5))

    assert geocoder.lookup(75.0, 12.2) == ("Testland", "Arctic")


def test_high_latitude_still_applies_the_limit(tmp_path: Path) -> None:
    """At 75 deg N, 2.0 deg of longitude is 57.6 km: too far.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(tmp_path, ("Arctic", "XX", 75.0, 10.5))

    assert geocoder.lookup(75.0, 12.5) is None


@pytest.mark.parametrize("latitude", [89.9, -89.9])
def test_across_the_pole(tmp_path: Path, latitude: float) -> None:
    """Near a pole every longitude is close: 89.9 deg on opposite meridians is 22.2 km apart.

    Args:
        tmp_path: pytest's per-test directory.
        latitude: The latitude of both points.
    """
    geocoder = _geocoder(tmp_path, ("Polar station", "XX", latitude, 0.0))

    assert geocoder.lookup(latitude, 180.0) == ("Testland", "Polar station")


def test_exactly_at_the_pole(tmp_path: Path) -> None:
    """Latitude 90 is its own cell and finds a city 11 km away.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(tmp_path, ("Polar station", "XX", 89.9, 45.0))

    assert geocoder.lookup(90.0, -100.0) == ("Testland", "Polar station")


def test_country_without_a_table_entry_falls_back_to_its_code(tmp_path: Path) -> None:
    """A code missing from the country table is shown as the code.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(tmp_path, ("Pristina", "XK", 42.67272, 21.16688))

    assert geocoder.lookup(42.67, 21.17) == ("XK", "Pristina")


def test_utf8_city_and_country_names(tmp_path: Path) -> None:
    """Korean, Japanese, and accented names survive the gzip UTF-8 file unchanged.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = _write_data(
        tmp_path / "cities.tsv.gz",
        [("KR", "대한민국"), ("JP", "日本"), ("CH", "Schweiz")],
        [
            ("서울", "KR", 37.566, 126.9784),
            ("東京", "JP", 35.6895, 139.69171),
            ("Zürich", "CH", 47.36667, 8.55),
        ],
    )
    geocoder = Geocoder.load(path)

    assert geocoder.lookup(37.5665, 126.978) == ("대한민국", "서울")
    assert geocoder.lookup(35.69, 139.69) == ("日本", "東京")
    assert geocoder.lookup(47.37, 8.54) == ("Schweiz", "Zürich")


def test_load_does_not_read_the_file(tmp_path: Path) -> None:
    """``load`` is lazy: a missing file is noticed by the first lookup, not by ``load``.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = Geocoder.load(str(tmp_path / "missing.tsv.gz"))

    with pytest.raises(FileNotFoundError):
        geocoder.lookup(37.5665, 126.978)


def test_file_is_read_once(tmp_path: Path) -> None:
    """After the first lookup the data stays in memory.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(tmp_path, ("Seoul", "KR", 37.566, 126.9784))
    assert geocoder.lookup(37.5665, 126.978) == ("South Korea", "Seoul")
    (tmp_path / "cities.tsv.gz").unlink()

    assert geocoder.lookup(37.5665, 126.978) == ("South Korea", "Seoul")


# Promotion to a much larger city close by (task T196). The photo is at (0.0, 20.0) on the equator
# unless a test says otherwise; offsets are degrees of latitude north of it.


def test_a_city_ten_times_larger_within_10_km_is_answered(tmp_path: Path) -> None:
    """A photo in a suburb of 50,000 is placed in the metropolis of 1,000,000 5.5 km away.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Suburb", "XX", 0.0, 20.0, 50000),
        ("Metropolis", "XX", 0.0495, 20.0, 1000000),  # 5.50 km
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", "Metropolis")


@pytest.mark.parametrize(
    ("suburb_population", "want"),
    [
        (100000, "Metropolis"),  # 1,000,000 is exactly 10 times
        (100001, "Suburb"),  # just under 10 times
        (500000, "Suburb"),  # twice as large is not enough
    ],
)
def test_promotion_needs_at_least_ten_times_the_population(
    tmp_path: Path, suburb_population: int, want: str
) -> None:
    """The larger city must have at least 10 times the nearest city's population.

    Args:
        tmp_path: pytest's per-test directory.
        suburb_population: The nearest city's population.
        want: The expected city.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Suburb", "XX", 0.0, 20.0, suburb_population),
        ("Metropolis", "XX", 0.0495, 20.0, 1000000),  # 5.50 km
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", want)


@pytest.mark.parametrize(
    ("offset", "want"),
    [
        (0.0899, "Metropolis"),  # 9.996 km
        (0.08993216059187306, "Metropolis"),  # degrees(10 / 6371): exactly 10.0 km
        (0.0900, "Suburb"),  # 10.008 km
        (0.1079, "Suburb"),  # 12.0 km
    ],
)
def test_promotion_reaches_10_km_inclusive(tmp_path: Path, offset: float, want: str) -> None:
    """The larger city counts up to and including 10 km from the photo.

    Args:
        tmp_path: pytest's per-test directory.
        offset: Degrees of latitude between the photo and the metropolis.
        want: The expected city.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Suburb", "XX", 0.0, 20.0, 50000),
        ("Metropolis", "XX", offset, 20.0, 1000000),
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", want)


@pytest.mark.parametrize(
    ("town_offset", "metropolis_offset", "want"),
    [
        (-0.0360, 0.0809, "Metropolis"),  # 4.0 km S and 9.0 km N: 13.0 km from the town
        (0.0360, 0.1169, "Town"),  # 4.0 km N and 13.0 km N: 9.0 km from the town
    ],
)
def test_promotion_radius_is_measured_from_the_photo(
    tmp_path: Path, town_offset: float, metropolis_offset: float, want: str
) -> None:
    """The 10 km are measured from the photo, not from the nearest city.

    Args:
        tmp_path: pytest's per-test directory.
        town_offset: Degrees of latitude between the photo and the nearest city.
        metropolis_offset: Degrees of latitude between the photo and the larger city.
        want: The expected city.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Town", "XX", town_offset, 20.0, 30000),
        ("Metropolis", "XX", metropolis_offset, 20.0, 1000000),
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", want)


def test_the_largest_of_several_larger_cities_is_answered(tmp_path: Path) -> None:
    """Of two qualifying cities the more populous one wins, though it is farther away.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Suburb", "XX", 0.0, 20.0, 50000),
        ("City", "XX", 0.0270, 20.0, 1000000),  # 3.0 km
        ("Metropolis", "XX", 0.0719, 20.0, 2000000),  # 8.0 km
        ("Town", "XX", 0.0360, 20.0, 40000),  # 4.0 km, smaller than the suburb
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", "Metropolis")


@pytest.mark.parametrize(
    "twins",
    [
        [("Far twin", "XX", 0.0719, 20.0, 1000000), ("Near twin", "XX", 0.0270, 20.0, 1000000)],
        [("Near twin", "XX", 0.0270, 20.0, 1000000), ("Far twin", "XX", 0.0719, 20.0, 1000000)],
    ],
)
def test_equal_populations_the_nearer_city_wins(tmp_path: Path, twins: list[_Row]) -> None:
    """Two qualifying cities of the same population: the nearer one, whatever the file order.

    Args:
        tmp_path: pytest's per-test directory.
        twins: The two cities (3.0 km and 8.0 km away) in file order.
    """
    geocoder = _geocoder(tmp_path, ("Suburb", "XX", 0.0, 20.0, 50000), *twins)

    assert geocoder.lookup(0.0, 20.0) == ("Testland", "Near twin")


def test_a_nearest_city_that_is_the_largest_is_kept(tmp_path: Path) -> None:
    """In the metropolis itself the smaller cities around it change nothing.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Town", "XX", 0.0270, 20.0, 40000),  # 3.0 km
        ("Metropolis", "XX", 0.0, 20.0, 1000000),
        ("Suburb", "XX", 0.0495, 20.0, 50000),  # 5.5 km
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", "Metropolis")


def test_no_promotion_without_a_city_within_50_km(tmp_path: Path) -> None:
    """A metropolis 55 km away is not answered, though it is 10 km from a town 45 km away.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Town", "XX", 0.4047, 20.0, 20000),  # 45.0 km
        ("Metropolis", "XX", 0.4946, 20.0, 1000000),  # 55.0 km
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", "Town")
    assert geocoder.lookup(-0.0500, 20.0) is None  # 50.6 km from the town


@pytest.mark.parametrize(
    ("village_population", "want"),
    [
        (9, "Hamlet"),
        (10, "Village"),  # a population of 0 counts as 1
    ],
)
def test_a_nearest_city_of_population_0_counts_as_1(
    tmp_path: Path, village_population: int, want: str
) -> None:
    """With no population for the nearest city, a city of at least 10 people qualifies.

    Args:
        tmp_path: pytest's per-test directory.
        village_population: The population of the city 3.0 km away.
        want: The expected city.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Hamlet", "XX", 0.0, 20.0, 0),
        ("Village", "XX", 0.0270, 20.0, village_population),
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", want)


def test_promotion_across_the_antimeridian(tmp_path: Path) -> None:
    """In the southern hemisphere, a metropolis 3.2 km away across 180 degrees is answered.

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Suburb", "XX", -17.0, 179.99, 50000),
        ("Metropolis", "XX", -17.0, -179.98, 1000000),  # 0.03 deg * cos(17 deg) = 3.19 km
    )

    assert geocoder.lookup(-17.0, 179.99) == ("Testland", "Metropolis")


def test_promotion_keeps_cjk_names(tmp_path: Path) -> None:
    """A promoted Japanese city name and country name round-trip through the UTF-8 file.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = _write_data(
        tmp_path / "cities.tsv.gz",
        [("JP", "日本")],
        [("港区", "JP", 35.6581, 139.7516, 260486), ("東京", "JP", 35.6895, 139.6917, 9733276)],
    )

    assert Geocoder.load(path).lookup(35.6586, 139.7454) == ("日本", "東京")  # 0.6 and 5.9 km


@pytest.mark.parametrize(
    ("suburb", "metropolis", "want"),
    [
        (("Suburb", "XX", 0.0, 20.0), ("Metropolis", "XX", 0.0495, 20.0), "Suburb"),
        (("Suburb", "XX", 0.0, 20.0), ("Metropolis", "XX", 0.0495, 20.0, 1000000), "Metropolis"),
        (("Suburb", "XX", 0.0, 20.0, 50000), ("Metropolis", "XX", 0.0495, 20.0), "Suburb"),
    ],
)
def test_a_row_without_population_counts_as_0(
    tmp_path: Path, suburb: _Row, metropolis: _Row, want: str
) -> None:
    """A four-column row (a file built before task T196) loads, with population 0.

    Args:
        tmp_path: pytest's per-test directory.
        suburb: The nearest city's row (5.5 km from the metropolis).
        metropolis: The larger city's row.
        want: The expected city.
    """
    geocoder = _geocoder(tmp_path, suburb, metropolis)

    assert geocoder.lookup(0.0, 20.0) == ("Testland", want)


@pytest.mark.parametrize(
    ("suburb_population", "metropolis_population", "want"),
    [
        ("unknown", 1000000, "Metropolis"),
        ("", 1000000, "Metropolis"),
        (50000, "unknown", "Suburb"),
        (50000, "1,000,000", "Suburb"),
    ],
)
def test_a_population_that_is_not_a_number_counts_as_0(
    tmp_path: Path, suburb_population: object, metropolis_population: object, want: str
) -> None:
    """A population column that is not an integer is read as 0 instead of failing the load.

    Args:
        tmp_path: pytest's per-test directory.
        suburb_population: The nearest city's population column.
        metropolis_population: The population column of the city 5.5 km away.
        want: The expected city.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Suburb", "XX", 0.0, 20.0, suburb_population),
        ("Metropolis", "XX", 0.0495, 20.0, metropolis_population),
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", want)


def test_a_larger_city_in_another_country_is_not_answered(tmp_path: Path) -> None:
    """A border town keeps its own name and country next to a foreign metropolis 5.5 km away.

    Without this a photo in Kehl (Germany) would be placed in Strasbourg (France), or one in a
    Singapore estate in Johor Bahru (Malaysia).

    Args:
        tmp_path: pytest's per-test directory.
    """
    geocoder = _geocoder(
        tmp_path,
        ("Border town", "XX", 0.0, 20.0, 30000),
        ("Foreign metropolis", "FR", 0.0495, 20.0, 1000000),  # 5.50 km
    )

    assert geocoder.lookup(0.0, 20.0) == ("Testland", "Border town")
