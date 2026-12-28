import csv
import json
import os
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from route.services.geo import miles_between
from route.station_data.position_check import Exits, named_roads, on_named_road, same_business
from route.station_data.price_csv import LOCATION_KEY
from route.station_data.station_locator import EXIT_PATTERN, city_key

GEOAPIFY = "https://api.geoapify.com/v1/geocode/search?"
OVERPASS = "https://overpass-api.de/api/interpreter"
AGENT = {"User-Agent": "fuel-route-api/1.0"}
TOWN_MILES = 10
EXIT_TOWN_MILES = 15
FAR_EXIT_MILES = 30
NAME_MATCH_SLACK_MILES = 1.7  # a station found by name this near its exit is left where it is
ROAD_METRES = 800
DAILY_LIMIT = 2900  # the free plan allows 3000 requests a day


def point_of(row):
    return float(row["latitude"]), float(row["longitude"])


class Command(BaseCommand):
    help = """Choose each station's position: ours or Geoapify's. Ours is kept when it is a matched
    station that fits the address (on a named highway, at the named exit). Otherwise Geoapify's is used
    if it passes the same checks and is a business of that name near the town. Failing both, a station
    that is not at its named exit is moved to that exit on the named highway, if the map has it. Writes
    data/checked_locations.csv, which build_locations applies. Needs GEOAPIFY_API_KEY and the files
    build_locations downloads. Answers are cached, so it is safe to run again."""

    def handle(self, *args, **options):
        key = os.environ.get("GEOAPIFY_API_KEY")
        if not key:
            raise CommandError("Set GEOAPIFY_API_KEY.")
        data, raw = settings.DATA_DIR, settings.DATA_DIR / "raw"
        lines = (raw / "junctions.tsv").read_text(encoding="utf-8").splitlines()
        exits = Exits(f for f in (line.split("\t") for line in lines) if len(f) == 3 and f[0])
        with open(data / "us_cities.csv", newline="", encoding="utf-8") as file:
            towns = {(r["city_key"], r["state"]): (float(r["latitude"]), float(r["longitude"])) for r in csv.DictReader(file)}
        with open(data / "station_locations.csv", newline="", encoding="utf-8") as file:
            rows = list(csv.DictReader(file))

        road_cache = raw / "road_cache.json"
        answers = self.look_up(rows, key, raw / "geoapify_cache.json")
        stations = [row for row in rows if row["source"] in ("exit+station", "station")]
        refs = self.roads_near([point_of(r) for r in stations if named_roads(r["address"])], road_cache)

        def ours_fits(row):
            if row["source"] not in ("exit+station", "station"):  # a town, a bare exit, or an earlier pick
                return False
            if exits.near(row["address"], point_of(row)) is False:
                return False
            return not named_roads(row["address"]) or on_named_road(row["address"], row["state"], refs[point_of(row)])

        every = rows
        total, rows = len(rows), [row for row in rows if not ours_fits(row)]
        self.stdout.write(f"{total - len(rows)} of {total} keep our station position; {len(rows)} to compare.")

        candidates = []
        for row in rows:
            found = answers.get(self.query(row))
            if not found or found.get("result_type") != "amenity" or not same_business(row["name"], found.get("name")):
                continue
            point = (found["lat"], found["lon"])
            town = towns.get((city_key(row["city"]), row["state"]))
            limit = EXIT_TOWN_MILES if EXIT_PATTERN.search(row["address"]) else TOWN_MILES
            if not town or miles_between(town, point) > limit or exits.near(row["address"], point) is False:
                continue
            if named_roads(row["address"]):
                candidates.append((row, point))

        self.stdout.write(f"{len(candidates)} candidates to check against the road in their address.")
        refs = self.roads_near([point for _, point in candidates], road_cache)
        accepted = [(row, point) for (row, point) in candidates if on_named_road(row["address"], row["state"], refs[point])]

        chosen = [(row, point, "geoapify") for row, point in accepted]
        moved = list(self.at_named_exit(every, {id(row) for row, _ in accepted}, exits, towns, road_cache))
        chosen += [(row, point, "named-exit") for row, point in moved]

        with open(data / "checked_locations.csv", "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow([*LOCATION_KEY, "latitude", "longitude", "source"])
            writer.writerows(
                [*(row[f] for f in LOCATION_KEY), f"{lat:.6f}", f"{lon:.6f}", source] for row, (lat, lon), source in chosen
            )
        self.stdout.write(
            f"Geoapify used for {len(accepted)}, moved to the named exit: {len(moved)}. Run build_locations to apply."
        )

    def at_named_exit(self, rows, taken, exits, towns, road_cache):
        """(row, point) for stations away from their address's exit: the exit of that number on a named
        highway nearest the town. It may be farther out than the matcher first looks."""
        wanted = []
        for row in rows:
            town = towns.get((city_key(row["city"]), row["state"]))
            if id(row) in taken or not town or not named_roads(row["address"]):
                continue
            if row["source"] == "named-exit" or exits.near(row["address"], point_of(row)) is False:
                named = row["source"] in ("station", "exit+station", "manual")
                if named and exits.around(row["address"], point_of(row), NAME_MATCH_SLACK_MILES):
                    continue
                if options := exits.around(row["address"], town, FAR_EXIT_MILES)[:4]:
                    wanted.append((row, options))
        refs = self.roads_near([point for _, options in wanted for point in options], road_cache)
        for row, options in wanted:
            if found := next((p for p in options if on_named_road(row["address"], row["state"], refs[p])), None):
                yield row, found

    @staticmethod
    def query(row):
        return f"{row['name'].split('#')[0].strip()}, {row['city']}, {row['state']}, USA"

    def look_up(self, rows, key, cache_file):
        """{query: first result or None}. Answers are cached; failed lookups are retried next run."""
        cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
        todo = sorted({self.query(row) for row in rows} - cache.keys())[:DAILY_LIMIT]
        self.stdout.write(f"{len(rows)} stations, {len(todo)} lookups to make.")

        def ask(text):
            params = {"text": text, "filter": "countrycode:us", "limit": 1, "format": "json", "apiKey": key}
            request = urllib.request.Request(GEOAPIFY + urllib.parse.urlencode(params), headers=AGENT)
            with urllib.request.urlopen(request, timeout=20) as response:
                results = json.load(response)["results"]
            time.sleep(0.8)  # with four workers this stays under 5 requests a second
            return results[0] if results else None

        failed = 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {pool.submit(ask, text): text for text in todo}
            for done, job in enumerate(as_completed(jobs), 1):
                try:
                    cache[jobs[job]] = job.result()
                except (OSError, ValueError, KeyError):  # not printed: the URL holds the key
                    failed += 1
                if done % 100 == 0 or done == len(todo):
                    cache_file.write_text(json.dumps(cache))
                    self.stdout.write(f"{done}/{len(todo)} looked up, {failed} failed")
                    self.stdout.flush()
        return cache

    def roads_near(self, points, cache_file):
        """{point: highway refs within ROAD_METRES}, from OpenStreetMap."""
        cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
        todo = sorted({p for p in points if f"{p[0]},{p[1]}" not in cache})
        for start in range(0, len(todo), 100):
            batch = todo[start : start + 100]
            query = "[out:json][timeout:180];" + "".join(
                f"make m i={i}; out; way(around:{ROAD_METRES},{lat},{lon})[highway][ref]; out tags;"
                for i, (lat, lon) in enumerate(batch)
            )
            found, current = [set() for _ in batch], 0
            for element in self.overpass(query):
                if element["type"] == "m":
                    current = int(element["tags"]["i"])
                else:
                    found[current].update(element["tags"]["ref"].split(";"))
            cache.update({f"{lat},{lon}": sorted(refs) for (lat, lon), refs in zip(batch, found)})
            cache_file.write_text(json.dumps(cache))
            self.stdout.write(f"{start + len(batch)}/{len(todo)} roads checked")
            self.stdout.flush()
        return {p: cache[f"{p[0]},{p[1]}"] for p in points}

    def overpass(self, query):
        request = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": query}).encode(), headers=AGENT)
        for attempt in range(5):
            try:
                with urllib.request.urlopen(request, timeout=240) as response:
                    return json.load(response)["elements"]
            except (OSError, ValueError):
                if attempt == 4:
                    raise
                time.sleep(30 * (attempt + 1))  # the public server asks busy clients to wait
