# Fuel Route API

A Django API that takes a start and finish in the USA and returns the driving route, the cheapest places to refuel, the total spent on fuel, and a map.

**Stack:** Python 3.12+, Django 6.1, PostgreSQL 18, OSRM for routing, Leaflet for the map. No API keys.

## Highlights

- **Lowest cost:** stop selection checked against a separate solver: within $1.58 counting the drive to stations (the default), exact without it.
- **At most two routing calls** per new trip (one without fuel stops), and none for a repeat.
- **Fast:** about 0.25–1.2 s for a new trip, mostly the routing service.
- **Plain Django:** one app, with the fuel planning in a file of its own.

![Chicago to Los Angeles: the route with 7 fuel stops](docs/map.png)

## Contents

- [Quick start](#quick-start)
- [API](#api)
- [Requirements and assumptions](#requirements-and-assumptions)
- [How it works](#how-it-works)
- [Architecture](#architecture)
- [Project structure](#project-structure)
- [Edge cases handled](#edge-cases-handled)
- [Testing](#testing)
- [Performance](#performance)
- [Limitations](#limitations)

## Quick start

You need Python 3.12 or newer, Docker with Compose, and the fuel price file. The script sets everything up and starts the server:

```bash
./run.sh path/to/fuel-prices-for-be-assessment.csv
```

Later runs need only `./run.sh`. To do the same by hand:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
docker compose up -d --wait
```

The price file is not part of this repository. Copy it to `data/fuel-prices-for-be-assessment.csv`, then:

```bash
.venv/bin/python manage.py migrate
.venv/bin/python manage.py load_stations
.venv/bin/python manage.py runserver
```

Open the [Chicago to Los Angeles map](http://127.0.0.1:8000/map?start=Chicago,%20IL&finish=Los%20Angeles,%20CA), or import [`docs/postman_collection.json`](docs/postman_collection.json) into Postman.

If port 5432 is taken, change `POSTGRES_PORT` in `.env`. Restart the server after reloading station data.

## API

`GET /api/route` returns JSON. `GET /map` takes the same parameters and draws the result.

| Parameter | Required | Description |
|---|---|---|
| `start`, `finish` | yes | `City, ST`, `City, State name` or `lat,lon`; a trailing `, USA` is allowed |
| `start_fuel` | no | Gallons already in the tank and not charged, `0`–`50`. Without it, the tank starts full and the fuel used from it is charged |
| `include_detour` | no | The drive to and from each station is counted by default; `false` ignores it |
| `min_gallons` | no | Smallest purchase worth stopping for, `0`–`25`. Default `0`, the lowest cost |

```bash
curl 'http://127.0.0.1:8000/api/route?start=Chicago,%20IL&finish=Los%20Angeles,%20CA'
```

Response, with lists shortened:

```json
{
  "start": {"lat": 41.85003, "lon": -87.65005},
  "finish": {"lat": 34.05223, "lon": -118.24368},
  "distance_miles": 2018.6,
  "duration_hours": 35.4,
  "distance_via_stops_miles": 2020.3,
  "total_gallons_purchased": 202.12,
  "total_fuel_cost_usd": 616.03,
  "map_url": "http://127.0.0.1:8000/map?start=Chicago%2C+IL&finish=Los+Angeles%2C+CA",
  "notes": [],
  "starting_fuel": {
    "name": "Gulf", "city": "Bensenville", "state": "IL",
    "mile_marker": 0.0, "price_per_gallon": 3.059,
    "gallons": 50.0, "cost_usd": 152.95, "detour_miles": 0.0
  },
  "fuel_stops": [
    {
      "name": "KUM & GO #0370", "city": "Gretna", "state": "NE",
      "mile_marker": 480.7, "price_per_gallon": 2.921,
      "gallons": 6.06, "cost_usd": 17.7, "detour_miles": 0.4,
      "pin": {"lat": 41.146071, "lon": -96.162007}
    }
  ],
  "route": {"type": "LineString", "coordinates": [[-87.65005, 41.85003]]}
}
```

`route` is GeoJSON and runs through the fuel stops (where all that is known is a point on the highway, such as an exit, it stays on the highway); `distance_via_stops_miles` is its length, or `null` when there is no second route. `distance_miles` is the direct route. The fuel for the drive to and from each station is charged, estimated from straight-line distance, so it can be less than the road miles. Each stop also has `station_id`, `address`, `lat`, `lon` and `pin` (where the map draws it: your side of the road when the position is on the highway). `starting_fuel` is the fuel used from the starting tank, included in the totals; it is `null` when `start_fuel` is given. `notes` explains any pricing assumption made for the trip.

### Rate limit

Each client IP may make 10 requests in any 60 seconds. `/api/route` and `/map` share the limit, and invalid requests count too. Beyond it the API returns 429 with a `Retry-After` header.

To run the whole Postman collection and open several maps, raise the limit in `.env` and restart the server:

```
RATE_LIMIT_PER_MINUTE=60
```

Counts are kept in each server process and reset on restart. Several processes or a proxy would need a shared cache and the real client IP.

## Requirements and assumptions

**From the assignment**

- The vehicle has a 500-mile range and does 10 miles per gallon, so the tank holds 50 gallons.
- Both ends of a trip are in the USA.
- Fuel prices come from the supplied file.
- Responses must be quick, with as few routing calls as possible.

**From the data**

- The price file has no coordinates, so station positions are estimated.
- It has no date or fuel type, so it can't be told which of several prices is current.
- It covers the contiguous states only, with gaps, mainly on the West Coast.

**Assumptions made**

- The vehicle starts with a full tank. The fuel used from it is priced at the cheapest station within 25 miles of the start, so a trip under 500 miles needs no stop.
- It arrives with no purchased fuel left over.
- Prices are US dollars per gallon.
- Where rows differ only in price, the lowest is used.
- The drive to and from each station is charged unless `include_detour=false`.
- Fuel stops are chosen along OSRM's fastest route.
- The goal is the lowest total cost, not the fewest stops.

## How it works

### Request flow

```mermaid
flowchart TD
    A[GET /api/route] --> B[City lookup<br/>local file]
    B --> C{Route cached?}
    C -- no --> D[OSRM<br/>direct route]
    C -- yes --> E
    D --> E[Stations within 10 miles<br/>grid search]
    S[(PostgreSQL<br/>read once into memory)] --> E
    E --> F[Choose fuel stops]
    F --> H[OSRM<br/>route through the stops]
    H --> G[JSON or map page]
```

### Choosing fuel stops

By default the drive to each station counts: the fuel to reach a station must already be in the tank, so a dynamic programme over (station, fuel level) chooses the stops. It works in whole miles, and tenths on a retry, so it can be slightly above the true minimum. The fill before setting off has no detour.

With `include_detour=false`, each stretch of road is fuelled from the cheapest station no more than 500 miles behind it. Fuel bought this way always fits in the tank, so no cheaper plan exists for the given stations.

The lowest-cost plan can include very small purchases. With `min_gallons`, the same dynamic programme only allows stops that buy at least that much. It works in whole miles and keeps 5 miles of the range spare for rounding, and the last purchase may leave some fuel in the tank.

By default the tank starts full, priced at the cheapest station within 25 miles of the start. If there is none that close, the nearest station sets the price, and `notes` says so.

With `start_fuel` given, the cheapest station within 25 miles of the start can be used at mile 0. If there is none and `start_fuel=0`, the first station on the route also covers the miles before it, and `notes` says so.

### Station coordinates

Matched once, offline, in this order:

1. a fuel station with a matching name near the highway exit in the address
2. the exit itself
3. a matching fuel station near the city
4. the city centre

`geocode_stations` then chooses between that position and Geoapify's for every station:

- **Ours is kept** when it is a station matched by name that fits the address: within 1 mile of the named exit and half a mile of the named highway.
- **Otherwise Geoapify's is used**, if it is a business with a matching name, near the town, on a highway named in the address and, where there is an exit number, at that exit.
- **If neither fits** and ours is away from the named exit, it moves to that exit on the named highway, within 30 miles of the town (152 stations; one found by name within 1.7 miles of the exit is left alone).
- **Otherwise** ours stays, even when it is only the city centre.

Geoapify's position is used for 495 stations (7%), and 21% are still only the city centre. The choices that differ from ours are in `data/checked_locations.csv`. Addresses that name no highway cannot be checked this way. These checks make a wrong position less likely; they do not prove one right.

`build_locations` regenerates the files; it is only needed if the price file changes, and downloads map data to `data/raw/`. To repeat the Geoapify step, set `GEOAPIFY_API_KEY`, run `geocode_stations`, then `build_locations` again. No key is needed to run the API.

## Architecture

One Django app, `route`. A request goes `api/urls.py` → `api/views.py` → `services/trip.py`, which finds both places (`geocoder.py`), gets the road (`osrm.py`), keeps the stations near it (`geo.py`) and chooses the stops (`planner.py`). `planner.py` has no Django or network code, so it is tested on its own.

### Design decisions

| Choice | Reason | Trade-off |
|---|---|---|
| OSRM public server | Free, no key, returns a full route in one call | Demo service with no uptime guarantee |
| Local city lookup | No geocoding calls | Only `City, ST` or coordinates, not street addresses |
| Offline station coordinates | No lookups during a request | Positions are estimates |
| Stations held in memory | A route has thousands of points, too many to query one by one | Restart after reloading data |
| Plain Django views and forms | One read-only endpoint doesn't need a REST framework | No browsable API |
| Route cache in process memory | A repeat trip makes no routing call | Not shared between processes, lost on restart |
| Fastest route only | One route to process | Another road might have cheaper fuel |

## Project structure

```
config/                  settings (base, local, production), urls, wsgi
route/
  api/                   urls, views, forms, ratelimit
  services/
    trip.py              plans a trip, start to finish
    planner.py           chooses the fuel stops
    geo.py               distances, stations near a route
    geocoder.py, osrm.py place lookup and routing
  station_data/          price_csv, station_locator, position_check
  models.py, entities.py database table; data classes, limits and errors
  templates/             map page
  management/commands/   load_stations, build_locations, geocode_stations
  tests/
data/                    station coordinates, city lookup, hand-checked cities
docs/                    Postman collection, map screenshot
docker-compose.yml       PostgreSQL
```

## Edge cases handled

| Case | Behaviour |
|---|---|
| Missing or invalid parameter, `start_fuel` outside 0–50, `min_gallons` outside 0–25 | 400 |
| More than 10 requests a minute from one IP | 429 with `Retry-After` |
| Unknown city, Alaska, Hawaii or outside the USA | 400 |
| Coordinates more than 5 miles from any road | 400 |
| No road between the two places | 422 |
| A stretch longer than the range with no station | 422 |
| Routing service down, slow or returning errors | 502 |
| Station data not loaded, or database unavailable | 503 |
| Start and finish the same | 200, no stops, no cost |
| Enough fuel already for the whole trip | 200, no stops, no cost |
| No station within 25 miles of the start | The nearest station prices the starting tank, explained in `notes` |
| The same, with `start_fuel=0` | The first station on the route sets the price, explained in `notes` |
| Short trip with no station near the route | Nearest station sets the price, explained in `notes` |
| Server closed an idle routing connection | Reconnects and retries |
| State names, any letter case, extra spaces, trailing `/` | Accepted |
| Station names containing HTML | Shown as text on the map |
| Rows differing only in price | Lowest price kept on load |

## Testing

```bash
.venv/bin/python manage.py test
```

PostgreSQL must be running. Tests do not call outside services.

The planner is checked against exhaustive search on 300 random cases. It was also audited on 100 start and finish pairs, each in four variations, against a separately written solver using the same station rules. Without detours, costs matched to within 29 cents (rounding in that solver); with detours, the API was at most $1.61 above the minimum. No returned plan ran dry or exceeded the tank. The full-tank default was checked the same way on 29 trips: exact without detours, within $1.58 with them. These scripts are not part of this repository.

## Performance

Measured on one machine with about 190 ms round trip to the public OSRM server.

| Request | Time |
|---|---|
| First trip after a server start | about 1.3 s; about 1.85 s before data was loaded at start |
| New trip | about 0.25–1.2 s, almost all of it the routing calls |
| Repeated trip | about 30–250 ms |

City and station data are loaded when the server starts. The routing calls use encoded polylines, gzip and reused connections. The public server is sometimes slow: calls of 5–7 s have been seen.

## Limitations

- Station positions are estimated, since the price file has no coordinates; about one in five is only the city centre.
- A route may pass through Canada, where no stops are chosen.
- A route may include a ferry, and its miles are charged as driving.
- Coordinates just across the border, near a US city, are accepted.
- With `start_fuel` above 0, the vehicle must really be able to reach the first station, so a trip that works with `start_fuel=0` can return 422.
- The price file's gaps make some trips impossible, such as San Diego to Seattle.

### Before production use

This is an assessment project. A production deployment would still need:

- an application server such as Gunicorn, a reverse proxy and HTTPS
- a private routing server
- authentication if the API is not public
- a shared cache for routes and rate limit counts, which are now per process
- the real client IP passed through the proxy, or every client shares one limit
- a health check, error monitoring and CI
- a strong database password, with secrets from a secret store

Production settings are in `config.settings.production` and require `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` and `POSTGRES_PASSWORD`. `OSRM_URL` points the app at another routing server.

## Data credits

Location data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL) and [GeoNames](https://www.geonames.org/) (CC BY 4.0). Routing by [OSRM](https://project-osrm.org/). Some station positions [powered by Geoapify](https://www.geoapify.com/).
