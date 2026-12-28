"""Distances, and where stations sit relative to a route."""
import functools
import math
from collections import defaultdict
from dataclasses import dataclass

from route.entities import Location, Station


EARTH_DIAMETER_MILES = 7917.6


def miles_between(a, b):
    """Great-circle distance between two (lat, lon) pairs."""
    lat_a, lat_b = math.radians(a[0]), math.radians(b[0])
    h = (
        math.sin((lat_b - lat_a) / 2) ** 2
        + math.cos(lat_a) * math.cos(lat_b) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    )
    return EARTH_DIAMETER_MILES * math.asin(math.sqrt(h))


CORRIDOR_MILES = 10
ON_ROAD_MILES = 0.1
DRAW_TOLERANCE_MILES = 0.005  # about 8 metres: the drawn line stays on the road
CELL_DEGREES = 0.2
MILES_PER_DEGREE = 69.0


@dataclass(frozen=True)
class Candidate:
    station: Station
    mile: float  # distance along the route
    off_route: float  # straight-line miles from the route


def sample(points, spacing):
    """[(mile, Location)] about every `spacing` miles, always keeping both ends."""
    mile, kept = 0.0, [(0.0, points[0])]
    for previous, point in zip(points, points[1:]):
        mile += miles_between((previous.lat, previous.lon), (point.lat, point.lon))
        if mile - kept[-1][0] >= spacing:
            kept.append((mile, point))
    if kept[-1][1] != points[-1]:
        kept.append((mile, points[-1]))
    return kept


@functools.lru_cache(maxsize=32)  # a repeat trip has the same points
def simplify(points, tolerance=DRAW_TOLERANCE_MILES):
    """Drop points without moving the line more than `tolerance` (Ramer-Douglas-Peucker)."""
    if len(points) < 3:
        return tuple(points)
    squeeze = math.cos(math.radians(points[0].lat))
    xy = [(p.lon * squeeze * MILES_PER_DEGREE, p.lat * MILES_PER_DEGREE) for p in points]
    keep, spans = {0, len(points) - 1}, [(0, len(points) - 1)]
    while spans:
        first, last = spans.pop()
        (ax, ay), (bx, by) = xy[first], xy[last]
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        farthest, distance = None, tolerance
        for i in range(first + 1, last):
            x, y = xy[i]
            along = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length)) if length else 0.0
            off = math.hypot(x - ax - along * dx, y - ay - along * dy)
            if off > distance:
                farthest, distance = i, off
        if farthest is not None:
            keep.add(farthest)
            spans += (first, farthest), (farthest, last)
    return tuple(points[i] for i in sorted(keep))


def flat_miles(a: Location, b: Location):
    """Fast flat-earth distance, accurate enough over a few tens of miles."""
    x = (a.lon - b.lon) * math.cos(math.radians((a.lat + b.lat) / 2))
    return math.hypot(x, a.lat - b.lat) * MILES_PER_DEGREE


def waypoint(location, points):
    """Where to send the router for a station at `location`, on a trip along `points`.

    A position on the road itself (a highway exit) can be on the opposite carriageway,
    and routing to it would loop to the next interchange and back. Use the trip's own
    side of the road for those; leave the road only for places that are clearly off it.
    """
    squeeze = math.cos(math.radians(location.lat))
    best, nearest = math.inf, location
    for a, b in zip(points, points[1:]):
        if abs(a.lat - location.lat) > 0.5 and abs(b.lat - location.lat) > 0.5:
            continue
        dx, dy = (b.lon - a.lon) * squeeze, b.lat - a.lat
        px, py = (location.lon - a.lon) * squeeze, location.lat - a.lat
        length = dx * dx + dy * dy
        along = max(0.0, min(1.0, (px * dx + py * dy) / length)) if length else 0.0
        off = math.hypot(px - along * dx, py - along * dy) * MILES_PER_DEGREE
        if off < best:
            best, nearest = off, Location(a.lat + along * (b.lat - a.lat), a.lon + along * (b.lon - a.lon))
    return nearest if best <= ON_ROAD_MILES else location


def _cell(location):
    return math.floor(location.lat / CELL_DEGREES), math.floor(location.lon / CELL_DEGREES)


def stations_along(samples, stations, route_miles, radius=CORRIDOR_MILES):
    """Candidates within `radius` of the sampled route, ordered by mile."""
    grid = defaultdict(list)
    for mile, point in samples:
        grid[_cell(point)].append((mile, point))
    # map sampled length onto the routing service's distance
    scale = route_miles / samples[-1][0] if samples[-1][0] else 0
    found = []
    for station in stations:
        row, column = _cell(station.location)
        best = None
        # a longitude cell is under 10 miles wide in the north, hence two either side
        for i in (row - 1, row, row + 1):
            for j in range(column - 2, column + 3):
                for mile, point in grid.get((i, j), ()):
                    off = flat_miles(station.location, point)
                    if off <= radius and (best is None or off < best[0]):
                        best = (off, mile)
        if best:
            found.append(Candidate(station, best[1] * scale, best[0]))
    return sorted(found, key=lambda c: c.mile)
