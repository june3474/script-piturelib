"""Offline reverse geocoding to the nearest GeoNames city (tasks T055, T196, research R10).

The data file (``resources/data/geonames-cities15000.tsv.gz``, built by ``tools/build_geonames.py``)
is gzip-compressed UTF-8 text: ``#country<TAB>CC<TAB>English name`` lines, other ``#`` header lines
(the CC BY 4.0 attribution), and ``name<TAB>CC<TAB>latitude<TAB>longitude<TAB>population`` lines
(a missing or non-integer population is 0, so a four-column file still loads). Cities are indexed
in 1 degree cells; a lookup searches only the cells that a 50 km circle can reach, taking the
longitude wrap at +-180 and the poles into account, and picks the nearest city by haversine
distance.

GeoNames lists many districts of big cities as ordinary places ("Minato City" in Tokyo, "Paris 16
Passy", "City of Westminster"), so the nearest city to a photo in a metropolis is often a district.
In the same pass the lookup therefore keeps the cities within :data:`PROMOTE_KM` of the photo, and
answers the most populous one of the nearest city's country with at least :data:`PROMOTE_RATIO`
times its population instead of the nearest city.
"""

from __future__ import annotations

import gzip
import math
from typing import Dict, Iterable, Iterator, List, Tuple

RADIUS_KM = 50.0
"""The farthest a city can be from the photo, in kilometres."""

PROMOTE_KM = 10.0
"""How far from the photo (inclusive, in kilometres) a much larger city replaces the nearest one.

Tuned on the R10 ground-truth points (task T196): 10 km brings Tokyo Tower, the Eiffel Tower, the
Louvre, Big Ben and Copacabana into their metropolis; 15 km would also fix Haeundae (Busan) but
renames Newark NJ to New York City, and 20 km the Palace of Versailles to Paris.
"""

PROMOTE_RATIO = 10
"""How many times the nearest city's population a city needs (at least) to replace it.

Tuned with :data:`PROMOTE_KM` (task T196): 5 would also turn Manhattan into New York City, but
renames independent cities too (Higashiosaka and Amagasaki to Osaka, Yonkers to The Bronx).
"""

_EARTH_RADIUS_KM = 6371.0  # mean radius
_ANGLE = RADIUS_KM / _EARTH_RADIUS_KM  # the search radius in radians

# A city: (latitude, longitude, name, country code, population).
_City = Tuple[float, float, str, str, int]
_Cells = Dict[Tuple[int, int], List[_City]]


def _lon_cell(degrees_floor: int) -> int:
    """Map a floored longitude to its cell, so that 180 and -180 share one.

    Args:
        degrees_floor: ``floor(longitude)``, possibly outside -180..179 after widening a search.

    Returns:
        The cell, -180 to 179.
    """
    return (degrees_floor + 180) % 360 - 180


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Measure the great-circle (haversine) distance between two points.

    Args:
        lat1: First latitude, degrees.
        lon1: First longitude, degrees.
        lat2: Second latitude, degrees.
        lon2: Second longitude, degrees.

    Returns:
        The distance in kilometres.
    """
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    half_dlat = (phi2 - phi1) / 2
    half_dlon = math.radians(lon2 - lon1) / 2
    a = math.sin(half_dlat) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(half_dlon) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _lat_cells(latitude: float) -> range:
    """List the latitude cells within the search radius.

    Args:
        latitude: The position's latitude.

    Returns:
        The cells, clipped to -90..90.
    """
    spread = math.degrees(_ANGLE)
    first, last = math.floor(latitude - spread), math.floor(latitude + spread)
    return range(max(-90, first), min(90, last) + 1)


def _lon_cells(latitude: float, longitude: float) -> Iterable[int]:
    """List the longitude cells within the search radius.

    The circle spans ``asin(sin(r) / cos(latitude))`` of longitude each way; if it reaches a pole
    it spans every longitude.

    Args:
        latitude: The position's latitude.
        longitude: The position's longitude.

    Returns:
        The cells, wrapped to -180..179.
    """
    cos_lat = math.cos(math.radians(latitude))
    if math.sin(_ANGLE) >= cos_lat:
        return range(-180, 180)
    spread = math.degrees(math.asin(math.sin(_ANGLE) / cos_lat))
    first, last = math.floor(longitude - spread), math.floor(longitude + spread)
    return {_lon_cell(cell) for cell in range(first, last + 1)}


def _population(columns: list[str]) -> int:
    """Read the population column of a city line.

    Args:
        columns: The tab-separated columns of the line.

    Returns:
        The fifth column as an integer; 0 if it is missing (a file built before task T196) or is
        not an integer.
    """
    try:
        return int(columns[4])
    except (IndexError, ValueError):
        return 0


def _promote(nearest: _City, close: list[tuple[float, _City]]) -> _City:
    """Prefer the largest much larger city of the same country close to the photo.

    Args:
        nearest: The nearest city.
        close: ``(distance, city)`` of the cities within :data:`PROMOTE_KM` of the photo.

    Returns:
        The most populous city in the nearest city's country with at least
        :data:`PROMOTE_RATIO` times its population (0 counts as 1), the nearer one on a tie; the
        nearest city if there is none.
    """
    needed = max(nearest[4], 1) * PROMOTE_RATIO
    larger = [
        (distance, city) for distance, city in close if city[4] >= needed and city[3] == nearest[3]
    ]
    if not larger:
        return nearest
    return min(larger, key=lambda item: (-item[1][4], item[0]))[1]


class Geocoder:
    """The city of a position (see the module). The data file is read on the first lookup."""

    def __init__(self, path: str) -> None:
        """Remember the data file without reading it.

        Args:
            path: The ``.tsv.gz`` data file (a local path).
        """
        self._path = path
        self._countries: dict[str, str] = {}
        self._cells: _Cells | None = None

    @classmethod
    def load(cls, path: str) -> Geocoder:
        """Prepare a geocoder for a data file; the file is read by the first :meth:`lookup`.

        Args:
            path: The ``.tsv.gz`` data file (a local path).

        Returns:
            The geocoder.
        """
        return cls(path)

    def _read(self) -> _Cells:
        """Read the data file into the country table and the cell index.

        Returns:
            Cities by ``(floor(latitude), longitude cell)``.

        Raises:
            OSError: If the file cannot be read.
        """
        cells: _Cells = {}
        with gzip.open(self._path, "rt", encoding="utf-8") as file:
            for line in file:
                columns = line.rstrip("\n").split("\t")
                if columns[0] == "#country":
                    self._countries[columns[1]] = columns[2]
                elif not columns[0].startswith("#"):
                    latitude, longitude = float(columns[2]), float(columns[3])
                    key = (math.floor(latitude), _lon_cell(math.floor(longitude)))
                    city = (latitude, longitude, columns[0], columns[1], _population(columns))
                    cells.setdefault(key, []).append(city)
        return cells

    def _candidates(self, latitude: float, longitude: float) -> Iterator[_City]:
        """List the cities in every cell the search circle can reach.

        Args:
            latitude: The position's latitude.
            longitude: The position's longitude.

        Yields:
            Candidate cities.
        """
        if self._cells is None:
            self._cells = self._read()
        for lat_cell in _lat_cells(latitude):
            for lon_cell in _lon_cells(latitude, longitude):
                yield from self._cells.get((lat_cell, lon_cell), ())

    def lookup(self, latitude: float, longitude: float) -> tuple[str, str] | None:
        """Find the country and city of a position.

        Args:
            latitude: Degrees, -90 to 90.
            longitude: Degrees, -180 to 180.

        Returns:
            ``(country, city)`` of the nearest city at most 50 km away, or of the much larger city
            that replaces it (see the module); the country is the English name from the country
            table (the code if the table lacks it). ``None`` if no city is that close.

        Raises:
            OSError: On the first lookup, if the data file cannot be read.
        """
        best: _City | None = None
        best_km = RADIUS_KM
        close: list[tuple[float, _City]] = []
        for city in self._candidates(latitude, longitude):
            distance = _distance_km(latitude, longitude, city[0], city[1])
            if distance <= best_km:
                best, best_km = city, distance
            if distance <= PROMOTE_KM:
                close.append((distance, city))
        if best is None:
            return None
        best = _promote(best, close)
        return self._countries.get(best[3], best[3]), best[2]
