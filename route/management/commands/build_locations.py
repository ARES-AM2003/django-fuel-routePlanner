import collections
import csv
import urllib.parse
import urllib.request

from django.conf import settings
from django.core.management.base import BaseCommand

from route.station_data.price_csv import LOCATION_KEY, read_locations, read_overrides, read_stations
from route.station_data.station_locator import Locator, city_key, read_cities

OVERPASS = "https://overpass-api.de/api/interpreter"
US_BBOX = "(24,-125,49.5,-66.5)"  # contiguous states
SOURCES = {
    "US.zip": ("https://download.geonames.org/export/dump/US.zip", None),
    "junctions.tsv": (OVERPASS, f"[out:csv(::lat,::lon,ref;false)][timeout:550];node[highway=motorway_junction]{US_BBOX};out;"),
    "fuel.tsv": (OVERPASS, f"[out:csv(::lat,::lon,name,brand,ref;false)][timeout:550];nwr[amenity=fuel]{US_BBOX};out center;"),
}


class Command(BaseCommand):
    help = "Rebuild data/station_locations.csv and data/us_cities.csv."

    def handle(self, *args, **options):
        raw = settings.DATA_DIR / "raw"
        raw.mkdir(exist_ok=True)
        for filename, (url, query) in SOURCES.items():
            if not (raw / filename).exists():
                self.stdout.write(f"Downloading {filename}...")
                body = urllib.parse.urlencode({"data": query}).encode() if query else None
                request = urllib.request.Request(url, data=body, headers={"User-Agent": "fuel-route-api/1.0"})
                with urllib.request.urlopen(request, timeout=600) as response:
                    (raw / filename).write_bytes(response.read())

        def tsv(filename, width):
            lines = (line.split("\t") for line in (raw / filename).read_text(encoding="utf-8").splitlines())
            return [f for f in lines if len(f) == width and f[0]]

        cities = read_cities(raw / "US.zip")
        overrides = read_overrides(settings.DATA_DIR / "location_overrides.csv")
        self.write_cities({**overrides, **cities})
        locator = Locator(cities, tsv("junctions.tsv", 3), tsv("fuel.tsv", 5))
        checked = settings.DATA_DIR / "checked_locations.csv"  # written by geocode_stations
        checked = read_locations(checked) if checked.exists() else {}
        counts, missing, rows = collections.Counter(), set(), {}
        for station in read_stations(settings.DATA_DIR / "fuel-prices-for-be-assessment.csv"):
            key = tuple(station[field] for field in LOCATION_KEY)
            point, source = locator.locate(station["name"], station["address"], station["city"], station["state"])
            if not point:
                point = overrides.get((city_key(station["city"]), station["state"]))
                source = "manual" if point else ""
            if key in checked:
                *point, source = checked[key]
            counts[source or "none"] += 1
            if point:
                rows[key] = [*key, f"{point[0]:.6f}", f"{point[1]:.6f}", source]
            else:
                missing.add((station["city"], station["state"]))

        with open(settings.DATA_DIR / "station_locations.csv", "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow([*LOCATION_KEY, "latitude", "longitude", "source"])
            writer.writerows(rows.values())
        self.stdout.write(f"Sources: {dict(counts)}")
        self.stdout.write(f"Unlocated cities: {sorted(missing)}")

    def write_cities(self, cities):
        """City lookup for start and finish; contiguous states only."""
        with open(settings.DATA_DIR / "us_cities.csv", "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["city_key", "state", "latitude", "longitude"])
            writer.writerows(
                [key, state, f"{lat:.5f}", f"{lon:.5f}"]
                for (key, state), (lat, lon) in sorted(cities.items())
                if key and state not in ("AK", "HI")
            )
