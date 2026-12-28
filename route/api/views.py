"""The two endpoints, and the JSON shape they return."""
import logging

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from route import entities as errors
from route.api.forms import TripParams
from route.api.ratelimit import rate_limit
from route.services.trip import get_plan_trip


logger = logging.getLogger(__name__)

STATUS = {
    errors.LocationError: 400,
    errors.NoDrivingRoute: 422,
    errors.NoStationInRange: 422,
    errors.RoutingError: 502,
    errors.StationDataMissing: 503,
}


def _trip(request):
    """(response data, None) or (None, error response)."""
    params = TripParams(request.GET)
    if not params.is_valid():
        return None, JsonResponse({"error": "Invalid parameters.", "details": params.errors}, status=400)
    try:
        plan = get_plan_trip().execute(**params.cleaned_data)
    except tuple(STATUS) as error:
        status = STATUS[type(error)]
        if status >= 500:
            logger.warning("Trip planning failed: %s", error, exc_info=True)
        return None, JsonResponse({"error": str(error)}, status=status)
    map_url = request.build_absolute_uri(f"{reverse('trip-map')}?{request.GET.urlencode()}")
    return present(plan, map_url), None


@require_GET
@rate_limit
def trip_api(request):
    data, error = _trip(request)
    return error or JsonResponse(data)


@require_GET
@rate_limit
def trip_map(request):
    data, error = _trip(request)
    return error or render(request, "route/map.html", {"trip": data})


def present(plan, map_url):
    lines = [_fuel(purchase) for purchase in plan.purchases]  # totals add up what is shown
    return {
        "start": {"lat": plan.start.lat, "lon": plan.start.lon},
        "finish": {"lat": plan.finish.lat, "lon": plan.finish.lon},
        "distance_miles": round(plan.route.distance_miles, 1),
        "duration_hours": round(plan.route.duration_seconds / 3600, 1),
        "distance_via_stops_miles": None if plan.via_stops_miles is None else round(plan.via_stops_miles, 1),
        "total_gallons_purchased": round(sum(line["gallons"] for line in lines), 2),
        "total_fuel_cost_usd": round(sum(line["cost_usd"] for line in lines), 2),
        "map_url": map_url,
        "notes": list(plan.notes),
        "starting_fuel": _fuel(plan.starting_fuel) if plan.starting_fuel else None,
        "fuel_stops": [
            {**_fuel(stop), "pin": {"lat": round(pin.lat, 6), "lon": round(pin.lon, 6)}}
            for stop, pin in zip(plan.stops, plan.pins)
        ],
        "route": {
            "type": "LineString",
            "coordinates": [[round(p.lon, 5), round(p.lat, 5)] for p in plan.path],
        },
    }


def _fuel(stop):
    return {
        "station_id": stop.station.id,
        "name": stop.station.name,
        "address": stop.station.address,
        "city": stop.station.city,
        "state": stop.station.state,
        "lat": stop.station.location.lat,
        "lon": stop.station.location.lon,
        "mile_marker": round(stop.mile, 1),
        "price_per_gallon": round(stop.station.price, 3),
        "gallons": round(stop.gallons, 2),
        "cost_usd": round(stop.cost, 2),
        "detour_miles": round(stop.detour_miles, 1),
    }
