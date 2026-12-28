"""Vehicle limits, the data passed around and the errors. No Django."""
from dataclasses import dataclass


MAX_RANGE_MILES = 500
MILES_PER_GALLON = 10
TANK_GALLONS = MAX_RANGE_MILES / MILES_PER_GALLON


@dataclass(frozen=True)
class Location:
    lat: float
    lon: float


@dataclass(frozen=True)
class Station:
    id: int
    name: str
    address: str
    city: str
    state: str
    price: float  # USD per gallon
    location: Location


@dataclass(frozen=True)
class Route:
    distance_miles: float
    duration_seconds: float
    points: tuple[Location, ...]


@dataclass(frozen=True)
class FuelStop:
    station: Station
    mile: float
    gallons: float
    detour_miles: float = 0.0

    @property
    def cost(self) -> float:
        return self.gallons * self.station.price


class LocationError(ValueError):
    """The start or finish can't be understood or isn't covered."""


class RoutingError(RuntimeError):
    """The routing service failed or found no route."""


class NoDrivingRoute(RuntimeError):
    """The two places aren't connected by road."""


class NoStationInRange(RuntimeError):
    """A stretch of the trip has no fuel station within the vehicle's range."""


class StationDataMissing(RuntimeError):
    """The station table is empty."""
