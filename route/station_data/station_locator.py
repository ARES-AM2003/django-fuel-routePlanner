"""Offline matching of truck stops to coordinates, using OpenStreetMap and GeoNames extracts.

Order of preference: named fuel station near the exit, the exit itself,
named fuel station near the city, city centre."""
import collections
import io
import re
import zipfile

from route.services.geo import miles_between


EXIT_PATTERN = re.compile(r"\bEX(?:IT)?[\s#.-]*(\d+)[\s-]?([A-Z])?\b", re.I)
GENERIC_WORDS = re.compile(
    r"\b(travel|center|centers|centre|stop|stops|truck|plaza|the|fuel|mart|market|express"
    r"|country|store|stores|shop|food|gas|station|inc|llc)\b"
)
EXIT_RADIUS = 15  # exit to city centre, miles
STATION_AT_EXIT_RADIUS = 3
STATION_NEAR_CITY_RADIUS = 10


def city_key(name):
    name = name.lower()
    for long, short in (("saint", "st"), ("fort", "ft"), ("mount", "mt")):
        name = re.sub(rf"\b{long}\b", short, name)
    return re.sub(r"[^a-z]", "", name)


def brand_key(name):
    name = name.split("#")[0].lower().replace("'", "")
    return re.sub(r"[^a-z0-9]", "", GENERIC_WORDS.sub(" ", name))


def read_cities(geonames_zip):
    """{(city_key, state): (lat, lon)}, keeping the most populous place of a name."""
    best = {}
    with zipfile.ZipFile(geonames_zip).open("US.txt") as raw:
        for line in io.TextIOWrapper(raw, encoding="utf-8"):
            f = line.split("\t")
            if f[6] != "P":  # populated places only
                continue
            for name in (f[1], f[2]):
                key, population = (city_key(name), f[10]), int(f[14] or 0)
                if key not in best or population > best[key][0]:
                    best[key] = (population, (float(f[4]), float(f[5])))
    return {key: point for key, (_, point) in best.items()}


class Locator:
    def __init__(self, cities, junction_rows, fuel_rows):
        """junction_rows: (lat, lon, ref); fuel_rows: (lat, lon, name, brand, ref)."""
        self.cities = cities
        self.exits = collections.defaultdict(list)
        for lat, lon, refs in junction_rows:
            for ref in refs.upper().replace(" ", "").split(";"):
                self.exits[ref].append((float(lat), float(lon)))
        self.grid = collections.defaultdict(list)  # quarter-degree cells
        for lat, lon, name, brand, ref in fuel_rows:
            point = (float(lat), float(lon))
            brands = {brand_key(name), brand_key(brand)} - {""}
            self.grid[self._cell(point)].append((point, brands, ref.lstrip("0")))

    @staticmethod
    def _cell(point):
        return int(point[0] * 4), int(point[1] * 4)

    def locate(self, name, address, city, state):
        """((lat, lon), source), or (None, "") when the city is unknown."""
        centre = self.cities.get((city_key(city), state))
        if not centre:
            return None, ""
        exit_point = self._exit(address, centre)
        if exit_point:
            station = self._station(name, exit_point, STATION_AT_EXIT_RADIUS)
            return (station, "exit+station") if station else (exit_point, "exit")
        station = self._station(name, centre, STATION_NEAR_CITY_RADIUS)
        return (station, "station") if station else (centre, "city")

    def _exit(self, address, centre):
        match = EXIT_PATTERN.search(address)
        if not match:
            return None
        number, suffix = match[1], (match[2] or "").upper()
        refs = [number + suffix] if suffix else [number]
        fallback = [number + letter for letter in ("", *"ABCDEW")]
        for group in (refs, fallback):
            found = [p for ref in group for p in self.exits.get(ref, ()) if miles_between(centre, p) <= EXIT_RADIUS]
            if found:
                return min(found, key=lambda p: miles_between(centre, p))
        return None

    def _station(self, name, around, radius):
        brand = brand_key(name)
        if len(brand) < 3:
            return None
        number = re.search(r"#\s*(\d+)", name)
        row, column = self._cell(around)
        found = [
            (point, ref)
            for i in range(row - 2, row + 3)
            for j in range(column - 2, column + 3)
            for point, brands, ref in self.grid.get((i, j), ())
            if miles_between(around, point) <= radius
            and any(len(b) >= 3 and (b.startswith(brand) or brand.startswith(b)) for b in brands)
        ]
        if not found:
            return None
        same_number = [f for f in found if number and f[1] == number[1].lstrip("0")]
        return min(same_number or found, key=lambda f: miles_between(around, f[0]))[0]
