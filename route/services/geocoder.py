"""Turns 'City, ST' or 'lat,lon' into a location, using a local file."""
import csv
import re

from route.entities import Location, LocationError
from route.services.geo import miles_between
from route.station_data.station_locator import city_key


_STATES = (
    "AL Alabama,"
    "AZ Arizona,"
    "AR Arkansas,"
    "CA California,"
    "CO Colorado,"
    "CT Connecticut,"
    "DE Delaware,"
    "DC District of Columbia,"
    "FL Florida,"
    "GA Georgia,"
    "ID Idaho,"
    "IL Illinois,"
    "IN Indiana,"
    "IA Iowa,"
    "KS Kansas,"
    "KY Kentucky,"
    "LA Louisiana,"
    "ME Maine,"
    "MD Maryland,"
    "MA Massachusetts,"
    "MI Michigan,"
    "MN Minnesota,"
    "MS Mississippi,"
    "MO Missouri,"
    "MT Montana,"
    "NE Nebraska,"
    "NV Nevada,"
    "NH New Hampshire,"
    "NJ New Jersey,"
    "NM New Mexico,"
    "NY New York,"
    "NC North Carolina,"
    "ND North Dakota,"
    "OH Ohio,"
    "OK Oklahoma,"
    "OR Oregon,"
    "PA Pennsylvania,"
    "RI Rhode Island,"
    "SC South Carolina,"
    "SD South Dakota,"
    "TN Tennessee,"
    "TX Texas,"
    "UT Utah,"
    "VT Vermont,"
    "VA Virginia,"
    "WA Washington,"
    "WV West Virginia,"
    "WI Wisconsin,"
    "WY Wyoming"
)
CODES_BY_NAME = {name.lower(): code for code, name in (item.split(" ", 1) for item in _STATES.split(","))}


COORDINATES = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
CITY_STATE = re.compile(r"^\s*([^,]+?)\s*,\s*([A-Za-z][A-Za-z .]*?)\s*(?:,\s*(?:USA?|United States)\s*)?$", re.I)
MAX_MILES_FROM_A_CITY = 25  # how "inside the USA" is judged for raw coordinates


class CityGeocoder:
    """Geocoder for 'City, ST' or 'lat,lon', using a local city file (no API calls)."""

    def __init__(self, path):
        with open(path, newline="", encoding="utf-8") as file:
            self.cities = {
                (r["city_key"], r["state"]): (float(r["latitude"]), float(r["longitude"])) for r in csv.DictReader(file)
            }

    def locate(self, query: str) -> Location:
        if match := COORDINATES.match(query):
            return self._from_coordinates(float(match[1]), float(match[2]))
        if match := CITY_STATE.match(query):
            key, state = city_key(match[1]), match[2].upper()
            state = CODES_BY_NAME.get(" ".join(state.lower().split()), state)
            # GeoNames calls it "New York City"
            point = self.cities.get((key, state)) or self.cities.get((key + "city", state))
            if point:
                return Location(*point)
            raise LocationError(f"Unknown city '{query.strip()}'. Alaska and Hawaii are not covered.")
        raise LocationError(f"'{query}' must be 'City, ST' or 'lat,lon'.")

    def _from_coordinates(self, lat, lon):
        # linear scan with a cheap box filter; spatial grid if it shows up in timings
        near = any(
            abs(a - lat) < 0.5 and abs(b - lon) < 0.7 and miles_between((lat, lon), (a, b)) <= MAX_MILES_FROM_A_CITY
            for a, b in self.cities.values()
        )
        if not near:
            raise LocationError(f"{lat},{lon} is not within the covered USA.")
        return Location(lat, lon)
