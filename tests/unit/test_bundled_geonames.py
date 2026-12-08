"""Regression tests for the bundled ``resources/data/geonames-cities15000.tsv.gz`` (research R10).

The file is built by ``tools/build_geonames.py``, which leaves out GeoNames ``PPLX`` rows
("section of populated place": districts). In the full dump such a district is nearer than the city
for these city-centre positions (old results in the comments), so these tests fail if the file is
rebuilt without that filter. The expected names were read from the dump: ``Rome`` (PPLC, IT),
``Berlin`` (PPLC, DE) and ``Brooklyn`` (PPLA2, US).

Other districts are ordinary places in GeoNames; for them the geocoder answers a city of the same
country with at least 10 times the population within 10 km instead (task T196). The landmark
positions are the R10 ground-truth points checked on the real Kodi; the comments give the answer
before task T196.
"""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest
from picturelib.media.geocode import Geocoder

BUNDLED = Path(__file__).resolve().parents[2] / "resources" / "data" / "geonames-cities15000.tsv.gz"


@pytest.fixture(scope="module")
def bundled() -> Geocoder:
    """Load the bundled file once for this module; lookups do not change the geocoder.

    Returns:
        The geocoder over the bundled file.
    """
    return Geocoder.load(str(BUNDLED))


@pytest.mark.parametrize(
    ("latitude", "longitude", "want"),
    [
        (41.9028, 12.4964, ("Italy", "Rome")),  # was "Esquilino", 1.50 km vs Rome's 1.73 km
        (52.5200, 13.4050, ("Germany", "Berlin")),  # was "Mitte", 0.01 km vs Berlin's 0.61 km
        (40.6782, -73.9442, ("United States", "Brooklyn")),  # was "Bushwick", 2.79 vs 3.16 km
    ],
)
def test_city_centre_names_the_city_not_a_district(
    bundled: Geocoder, latitude: float, longitude: float, want: tuple[str, str]
) -> None:
    """A position in a city centre is named after the city, not one of its PPLX districts.

    Args:
        bundled: The geocoder over the bundled file.
        latitude: The position's latitude.
        longitude: The position's longitude.
        want: The expected ``(country, city)``.
    """
    assert bundled.lookup(latitude, longitude) == want


@pytest.mark.parametrize(
    ("latitude", "longitude", "want"),
    [
        (35.6586, 139.7454, ("Japan", "Tokyo")),  # Tokyo Tower, was "Minato City"
        (35.6595, 139.7005, ("Japan", "Tokyo")),  # Shibuya Crossing
        (48.8584, 2.2945, ("France", "Paris")),  # Eiffel Tower, was "Paris 16 Passy"
        (48.8606, 2.3376, ("France", "Paris")),  # Louvre, was "Paris 01 Louvre"
        (51.5007, -0.1246, ("United Kingdom", "London")),  # Big Ben, was "City of Westminster"
        (-22.9519, -43.2105, ("Brazil", "Rio de Janeiro")),  # Christ the Redeemer, was "Botafogo"
        (-22.9711, -43.1822, ("Brazil", "Rio de Janeiro")),  # Copacabana, was "Botafogo"
        (38.8893, -77.0502, ("United States", "Washington")),  # Lincoln Memorial, "Foggy Bottom"
        (29.9792, 31.1342, ("Egypt", "Giza")),  # Giza Pyramids, was "Kirdāsah"
        (40.7003, -73.9967, ("United States", "New York City")),  # Brooklyn Bridge Park
    ],
)
def test_a_landmark_in_a_metropolis_names_the_metropolis(
    bundled: Geocoder, latitude: float, longitude: float, want: tuple[str, str]
) -> None:
    """A photo in a district of a metropolis is placed in the metropolis.

    Args:
        bundled: The geocoder over the bundled file.
        latitude: The position's latitude.
        longitude: The position's longitude.
        want: The expected ``(country, city)``.
    """
    assert bundled.lookup(latitude, longitude) == want


@pytest.mark.parametrize(
    ("latitude", "longitude", "want"),
    [
        (48.8049, 2.1204, ("France", "Versailles")),  # Palace of Versailles, 17.6 km from Paris
        (35.4437, 139.6380, ("Japan", "Yokohama")),
        (34.6901, 135.1955, ("Japan", "Kobe")),
        (37.8044, -122.2712, ("United States", "Oakland")),
        (40.7357, -74.1724, ("United States", "Newark")),
        (52.3906, 13.0645, ("Germany", "Potsdam")),
        (52.2053, 0.1218, ("United Kingdom", "Cambridge")),
    ],
)
def test_a_city_next_to_a_metropolis_keeps_its_name(
    bundled: Geocoder, latitude: float, longitude: float, want: tuple[str, str]
) -> None:
    """A city of its own near a metropolis is not absorbed into it.

    Args:
        bundled: The geocoder over the bundled file.
        latitude: The position's latitude.
        longitude: The position's longitude.
        want: The expected ``(country, city)``.
    """
    assert bundled.lookup(latitude, longitude) == want


@pytest.mark.parametrize(
    ("latitude", "longitude", "want"),
    [
        # Accepted side effect (task T196): Saint-Denis is 9.2 km from Paris's GeoNames point.
        (48.9362, 2.3574, ("France", "Paris")),
        # Known side effect: New York City's point is 3.2 km from Jersey City (was "Hoboken").
        (40.7178, -74.0431, ("United States", "New York City")),
        # Known limits. Times Square: New York City has only 5.9 times Manhattan's population.
        # The others have no much larger city within 10 km: Busan's point is 13.4 km from
        # Haeundae, Jeju City is 39 km from Seongsan, Andong is 19 km from Hahoe (Yecheon 14 km),
        # and the falls are nearest to Puerto Iguazú (Argentina), promotion never crossing a border.
        (40.7580, -73.9855, ("United States", "Manhattan")),  # Times Square
        (35.1587, 129.1604, ("South Korea", "Gijang")),  # Haeundae Beach, Busan
        (33.4580, 126.9425, ("South Korea", "Ara-dong")),  # Seongsan Ilchulbong, Jeju
        (36.5392, 128.5185, ("South Korea", "Yecheon")),  # Hahoe Village, Andong
        (-25.6953, -54.4367, ("Argentina", "Puerto Iguazú")),  # Iguazu Falls, Brazilian side
    ],
)
def test_known_side_effects_and_limits(
    bundled: Geocoder, latitude: float, longitude: float, want: tuple[str, str]
) -> None:
    """Pin the answers that are knowingly not the city a person would name.

    Args:
        bundled: The geocoder over the bundled file.
        latitude: The position's latitude.
        longitude: The position's longitude.
        want: The expected ``(country, city)``.
    """
    assert bundled.lookup(latitude, longitude) == want


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (36.0544, -112.1401),  # Grand Canyon South Rim
        (-25.3444, 131.0369),  # Uluru
        (63.9917, -19.0600),  # Landmannalaugar
        (-38.6624, 143.1052),  # Twelve Apostles
    ],
)
def test_remote_sights_have_no_city(bundled: Geocoder, latitude: float, longitude: float) -> None:
    """No city of 15,000 people lies within 50 km of these sights.

    Args:
        bundled: The geocoder over the bundled file.
        latitude: The position's latitude.
        longitude: The position's longitude.
    """
    assert bundled.lookup(latitude, longitude) is None


def test_file_is_within_the_size_limit() -> None:
    """The bundled file stays within the 2 MB limit of research R10."""
    assert BUNDLED.stat().st_size <= 2_000_000


def test_file_credits_geonames_first() -> None:
    """The first line carries the GeoNames CC BY 4.0 attribution the license requires."""
    with gzip.open(BUNDLED, "rt", encoding="utf-8") as file:
        first = file.readline()

    assert first.startswith("#attribution\t")
    assert "GeoNames" in first
    assert "CC BY 4.0" in first
