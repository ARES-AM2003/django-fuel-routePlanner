"""The routing service: one HTTP call per new route."""
import functools
import gzip
import http.client
import json
import urllib.parse

from route.entities import Location, LocationError, NoDrivingRoute, Route, RoutingError


def decode(encoded):
    """Google/OSRM encoded polyline (precision 5) to a list of (lat, lon)."""
    points, totals = [], [0, 0]
    axis = shift = chunk = 0
    for byte in encoded.encode("ascii"):
        byte -= 63
        chunk |= (byte & 0x1F) << shift
        shift += 5
        if byte < 0x20:  # last 5-bit group of this number
            totals[axis] += ~(chunk >> 1) if chunk & 1 else chunk >> 1
            if axis:
                points.append((totals[0] / 1e5, totals[1] / 1e5))
            axis ^= 1
            shift = chunk = 0
    return points


METERS_PER_MILE = 1609.344
MAX_SNAP_METERS = 5 * METERS_PER_MILE  # farther than this from a road means water or wilderness
HEADERS = {"User-Agent": "fuel-route-api/1.0", "Accept-Encoding": "gzip"}


class OsrmRouteProvider:
    """Routes from an OSRM server.

    One request per new list of places; repeats come from memory. Connections are kept
    open and reused, so share one instance across requests.
    """

    def __init__(self, base_url, timeout=15, cache_size=32):
        url = urllib.parse.urlsplit(base_url)
        self._connection_class = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        self._host, self._prefix, self._timeout = url.netloc, url.path.rstrip("/"), timeout
        self._idle = []  # open connections not in use; list pop/append are thread-safe
        # per-process memory cache (a long route is a few MB); shared cache if run with many workers
        self.get_route = functools.lru_cache(maxsize=cache_size)(self._fetch)

    def _fetch(self, *places: Location) -> Route:
        coordinates = ";".join(f"{place.lon},{place.lat}" for place in places)
        path = f"{self._prefix}/route/v1/driving/{coordinates}?overview=full&geometries=polyline"
        try:
            data = json.loads(self._get(path))
            if data.get("code") in ("NoRoute", "NoSegment"):
                raise NoDrivingRoute("There is no road route between these places.")
            if any(point["distance"] > MAX_SNAP_METERS for point in data.get("waypoints", ())):
                raise LocationError("A place on the route is more than 5 miles from any road.")
            route = data["routes"][0]
            points = tuple(Location(lat, lon) for lat, lon in decode(route["geometry"]))
        except LocationError:  # a ValueError, but not a service failure
            raise
        except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError) as error:
            raise RoutingError("Routing service is unavailable.") from error
        return Route(route["distance"] / METERS_PER_MILE, route["duration"], points)

    def _get(self, path):
        while True:
            try:
                connection, reused = self._idle.pop(), True
            except IndexError:
                connection, reused = self._connection_class(self._host, timeout=self._timeout), False
            try:
                connection.request("GET", path, headers=HEADERS)
                response = connection.getresponse()
                body = response.read()
            except ConnectionError:  # includes RemoteDisconnected
                connection.close()
                if reused:  # the server closed an idle connection; try again
                    continue
                raise
            except BaseException:
                connection.close()
                raise
            self._idle.append(connection)
            if response.status not in (200, 400):  # 400 carries a reason code, e.g. NoRoute
                raise RoutingError(f"Routing service returned HTTP {response.status}.")
            return gzip.decompress(body) if response.headers.get("Content-Encoding") == "gzip" else body
