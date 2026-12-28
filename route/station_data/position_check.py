"""Judge a station position by what its address says: the highway it names and its exit number."""
import collections
import re

from route.services.geo import miles_between
from route.station_data.station_locator import EXIT_PATTERN, brand_key


ROAD_PATTERN = re.compile(r"\b(I|US|SR|FM|CR)[ -]?(\d+)", re.I)
EXIT_MILES = 1


def named_roads(address):
    """[("I", "75"), ("SR", "44")] for "I-75, EXIT 329 & SR-44"."""
    return [(kind.upper(), number) for kind, number in ROAD_PATTERN.findall(address)]


def on_named_road(address, state, refs_nearby):
    """refs_nearby: highway refs close to the position, such as {"I 75", "FL 44"}."""
    refs = {(m[1], m[2]) for m in (re.match(r"\s*([A-Z]+)[ -]?(\d+)", ref) for ref in refs_nearby) if m}
    # state routes are tagged with the state code, county roads sometimes with CO
    aliases = {"SR": {"SR", state}, "CR": {"CR", "CO"}}
    return any((alias, number) in refs for kind, number in named_roads(address) for alias in aliases.get(kind, {kind}))


class Exits:
    def __init__(self, junction_rows):
        """junction_rows: (lat, lon, ref)."""
        self.by_number = collections.defaultdict(list)
        for lat, lon, refs in junction_rows:
            for ref in refs.upper().replace(" ", "").split(";"):
                if number := re.match(r"\d+", ref):
                    self.by_number[number[0]].append((float(lat), float(lon)))

    def around(self, address, centre, miles):
        """Positions of the address's exit number within `miles` of `centre`, nearest first."""
        match = EXIT_PATTERN.search(address)
        found = self.by_number.get(match[1], ()) if match else ()
        return sorted((p for p in found if miles_between(centre, p) <= miles), key=lambda p: miles_between(centre, p))

    def near(self, address, point):
        """Whether the address's exit is at `point`; None if the address has no exit number."""
        match = EXIT_PATTERN.search(address)
        if not match:
            return None
        return any(miles_between(point, exit_) <= EXIT_MILES for exit_ in self.by_number.get(match[1], ()))


def same_business(station_name, found_name):
    ours, theirs = brand_key(station_name), brand_key(found_name or "")
    return len(ours) >= 3 and len(theirs) >= 3 and (ours.startswith(theirs) or theirs.startswith(ours))
