"""Plans a trip: find both places, get the route, choose the fuel stops."""
import logging
from dataclasses import dataclass
from functools import cached_property, lru_cache

from django.conf import settings
from django.db import DatabaseError

from route.entities import (
    FuelStop,
    Location,
    LocationError,
    MAX_RANGE_MILES,
    MILES_PER_GALLON,
    NoDrivingRoute,
    Route,
    RoutingError,
    Station,
    StationDataMissing,
    TANK_GALLONS,
)
from route.services.geo import flat_miles, sample, simplify, stations_along, waypoint
from route.services.geocoder import CityGeocoder
from route.models import Station as StationRecord
from route.services.osrm import OsrmRouteProvider
from route.services.planner import START_SEARCH_MILES, nearest_station, plan_stops, start_station


class DbStationRepository:
    """Reads the station table once and serves it from memory.

    Restart the server after reloading the data.
    """

    @cached_property
    def _stations(self):
        rows = StationRecord.objects.exclude(latitude=None).values_list(
            "opis_id", "name", "address", "city", "state", "price", "latitude", "longitude"
        )
        try:
            stations = tuple(
                Station(opis_id, name, address, city, state, float(price), Location(lat, lon))
                for opis_id, name, address, city, state, price, lat, lon in rows
            )
        except DatabaseError as error:
            raise StationDataMissing("The station database is unavailable.") from error
        if not stations:  # raising keeps the empty result from being cached
            raise StationDataMissing("No stations loaded. Run: python manage.py load_stations")
        return stations

    def all(self):
        return self._stations


SAMPLE_MILES = 0.5


@dataclass(frozen=True)
class TripPlan:
    start: Location
    finish: Location
    route: Route
    path: tuple[Location, ...]  # the road through the stops, thinned for display
    stops: tuple[FuelStop, ...]
    notes: tuple[str, ...] = ()
    starting_fuel: FuelStop | None = None  # fuel used from the tank we set off with, if charged
    via_stops_miles: float | None = None  # length of `path` when it goes through the stops
    pins: tuple[Location, ...] = ()  # where to draw each stop: on our side of the road if it is on one

    @property
    def purchases(self):
        return (*self.stops, self.starting_fuel) if self.starting_fuel else self.stops


class PlanTrip:
    def __init__(self, geocoder, routes, stations):
        self.geocoder, self.routes, self.stations = geocoder, routes, stations

    def execute(
        self,
        start: str,
        finish: str,
        start_fuel: float | None = None,
        include_detour: bool = True,
        min_gallons: float = 0.0,
    ) -> TripPlan:
        """start_fuel None: set off full and charge the fuel used at the price of the cheapest station
        within 25 miles of the start, or of the nearest one if there is none that close.
        A number: that many gallons are already in the tank and cost nothing.
        """
        # 1. Find the two places and get the road between them.
        origin, destination = self.geocoder.locate(start), self.geocoder.locate(finish)
        route = self.routes.get_route(origin, destination)
        # 2. Keep only the stations near that road.
        stations = self.stations.all()
        samples = sample(route.points, SAMPLE_MILES)
        candidates = stations_along(samples, stations, route.distance_miles)
        # 3. Decide what fuel we set off with, and its price.
        start_at, notes, starting_fuel = start_station(origin, stations), [], None
        if start_fuel is None:
            station = (start_at or nearest_station(origin, stations))[0]
            used = min(route.distance_miles, MAX_RANGE_MILES) / MILES_PER_GALLON
            starting_fuel = FuelStop(station, 0.0, used) if used else None
            start_fuel, start_at = TANK_GALLONS, None  # a full tank has no room to buy at the start
            if used and (away := flat_miles(origin, station.location)) > START_SEARCH_MILES:
                notes.append(
                    f"No station within {START_SEARCH_MILES} miles of the start. The starting tank is priced at the nearest one, {away:.0f} miles away."
                )
        elif not (start_at or candidates or start_fuel) and route.distance_miles <= MAX_RANGE_MILES:
            start_at = nearest_station(origin, stations)
            notes.append("No station near this route. Fuel is priced at the station nearest to the start.")
        # 4. Choose where to stop and how much to buy.
        stops = plan_stops(
            route.distance_miles,
            candidates,
            start=start_at,
            start_fuel=start_fuel,
            include_detour=include_detour,
            min_gallons=min_gallons,
        )
        if not start_fuel and stops and stops[0].mile > START_SEARCH_MILES:
            notes.append(
                f"No station within {START_SEARCH_MILES} miles of the start. Fuel for the first "
                f"{stops[0].mile:.0f} miles is priced at the first station on the route."
            )
        # 5. Draw the route through the chosen stops, for the map.
        drawn, via_miles = route.points, None
        road = simplify(route.points)  # within metres of the full line, and much quicker to search
        pins = tuple(waypoint(stop.station.location, road) for stop in stops)
        if stops:  # a second routing call, so the line on the map goes through each station
            try:
                via = self.routes.get_route(origin, *pins, destination)
                drawn, via_miles = via.points, via.distance_miles
            except (LocationError, NoDrivingRoute, RoutingError):  # the plan is still good without it
                notes.append("The route through the fuel stops is unavailable, so the direct route is shown.")
        return TripPlan(origin, destination, route, simplify(drawn), tuple(stops), tuple(notes), starting_fuel, via_miles, pins)


@lru_cache(maxsize=1)
def get_plan_trip() -> PlanTrip:
    return PlanTrip(
        CityGeocoder(settings.DATA_DIR / "us_cities.csv"),
        OsrmRouteProvider(settings.OSRM_URL),
        DbStationRepository(),
    )


def warm_up():
    """Load the city and station data at server start, so the first request does not wait for it."""
    try:
        get_plan_trip().stations.all()
    except StationDataMissing as error:  # start anyway; requests will answer 503
        logging.getLogger(__name__).warning("Data not loaded at start: %s", error)
