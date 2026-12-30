"""Choose where to buy fuel for the lowest total cost.

Without detours: each stretch of road is fuelled from the cheapest station no more
than one tank of range behind it. Fuel bought that way always fits in the tank, so
no cheaper plan exists.

With detours, driving to a station and back also burns fuel, so the choice of
stops depends on how much is in the tank. A dynamic programme over (station, miles
of fuel) picks the stops, and they are then priced exactly."""
import heapq
import math
from dataclasses import replace

from route.entities import FuelStop, MAX_RANGE_MILES, MILES_PER_GALLON, NoStationInRange
from route.services.geo import Candidate, flat_miles


START_SEARCH_MILES = 25
EPSILON = 1e-9
ROUNDING_MARGIN_MILES = 5


def nearest_station(start, stations):
    """Closest station at any distance, as (station, 0): a price of last resort."""
    closest = min(stations, key=lambda s: flat_miles(start, s.location), default=None)
    return closest and (closest, 0.0)


def start_station(start, stations):
    """Cheapest station near the start, as (station, straight-line miles) or None."""
    near = ((s, flat_miles(start, s.location)) for s in stations)
    near = [(s, off) for s, off in near if off <= START_SEARCH_MILES]
    return min(near, key=lambda pair: (pair[0].price, pair[1]), default=None)


def plan_stops(distance, candidates, *, start=None, start_fuel=0.0, include_detour=False, min_gallons=0.0):
    """Fuel stops for a trip of `distance` miles.

    candidates: ordered by mile. start: (station, off_miles) near the origin, usable
    at mile 0. With an empty tank and no such station, the first candidate on the
    route serves the miles before it. The fill before setting off has no detour.
    min_gallons: smallest purchase worth stopping for.
    """
    initial = start_fuel * MILES_PER_GALLON
    if initial >= distance:
        return []

    candidates = list(candidates)
    moved = None  # first station on the route, when it stands in for the start
    if start:
        # it may also be in the corridor; don't list it twice
        candidates = [c for c in candidates if c.station != start[0] or c.mile > START_SEARCH_MILES]
        candidates.insert(0, Candidate(start[0], 0.0, start[1] if start_fuel else 0.0))
    elif not start_fuel and candidates:
        first = candidates[0].mile  # several stations can share it: take the cheapest
        moved = min((c for c in candidates if c.mile == first), key=lambda c: c.station.price)
        if first > MAX_RANGE_MILES:
            raise NoStationInRange("No fuel station within range of the start.")
        candidates.remove(moved)
        candidates.insert(0, Candidate(moved.station, 0.0, 0.0))

    if not include_detour:
        candidates = [replace(c, off_route=0.0) for c in candidates]
    if include_detour or min_gallons:
        minimum = min_gallons * MILES_PER_GALLON
        try:
            chosen = _choose_stops(distance, candidates, initial, 1, minimum)
        except NoStationInRange:  # a leg may only fit when measured more finely
            chosen = _choose_stops(distance, candidates, initial, 10, minimum)
        if minimum:
            stops = _buy(distance, chosen, initial, minimum)
        else:
            stops = _price(distance, [c for c, _ in chosen], initial)
    else:
        stops = _cheapest_cover(distance, candidates, initial)
    if moved and stops and stops[0].station is moved.station:
        stops[0] = replace(stops[0], mile=moved.mile)  # report where it really is
    return stops


def _cheapest_cover(distance, candidates, initial):
    cuts = {initial, distance}
    for c in candidates:
        cuts.update((c.mile, c.mile + MAX_RANGE_MILES))
    cuts = sorted(cut for cut in cuts if initial <= cut <= distance)

    heap, added, miles = [], 0, {}
    for begin, end in zip(cuts, cuts[1:]):
        if end - begin < 1e-6:  # rounding slivers would show up as empty stops
            continue
        while added < len(candidates) and candidates[added].mile <= begin + EPSILON:
            c = candidates[added]
            heapq.heappush(heap, (c.station.price, c.mile, added))
            added += 1
        # drop stations too far behind to fuel this stretch
        while heap and heap[0][1] + MAX_RANGE_MILES < end - EPSILON:
            heapq.heappop(heap)
        if not heap:
            hint = " A higher start_fuel may help." if begin < MAX_RANGE_MILES else ""  # not past one tank
            raise NoStationInRange(f"No fuel station within range around mile {begin:.0f}.{hint}")
        index = heap[0][2]
        miles[index] = miles.get(index, 0) + end - begin

    return [
        FuelStop(candidates[index].station, candidates[index].mile, covered / MILES_PER_GALLON)
        for index, covered in sorted(miles.items())
    ]


def _choose_stops(distance, candidates, initial, units, minimum):
    """(candidate, miles of fuel on leaving it) per stop, with fuel counted in 1/units of a mile."""
    # spare room for rounding: one unit, and more when a minimum purchase can't be trimmed to fit
    spare = 1 + (ROUNDING_MARGIN_MILES * units if minimum else 0)
    tank, end = int(MAX_RANGE_MILES * units) - spare, math.ceil(distance * units)
    least = math.ceil(minimum * units)
    unreachable = math.inf

    def drive(costs, miles):
        return costs[miles:] + [unreachable] * min(miles, tank + 1)

    # Go station by station, keeping the cheapest cost for each fuel level.
    cost = [unreachable] * (tank + 1)  # cost[f]: cheapest way to be here with f miles of fuel
    cost[min(int(initial * units), tank)] = 0.0
    position, history = 0, []
    for c in candidates:
        mile, off = min(round(c.mile * units), end), math.ceil(c.off_route * units)
        cost, position, step = drive(cost, mile - position), mile, mile - position
        per_unit = c.station.price / MILES_PER_GALLON / units
        new, came_from = cost[:], {}
        best, best_fuel = unreachable, None
        # Try every fuel level we could drive away with: buy here, or drive past.
        for leaving in range(tank + 1):  # fuel when leaving the pump
            # fuel on the route that gets us there needing the smallest purchase to leave with `leaving`
            arriving = leaving - least + off
            if off <= arriving <= tank and cost[arriving] - (leaving - least) * per_unit < best:
                best, best_fuel = cost[arriving] - (leaving - least) * per_unit, arriving
            after = leaving - off  # fuel back on the route
            if after >= 0 and best + leaving * per_unit < new[after]:
                new[after], came_from[after] = best + leaving * per_unit, best_fuel
        cost = new
        history.append((c, step, off, came_from))

    # Drive on to the finish and pick the cheapest way to arrive.
    cost = drive(cost, end - position)
    fuel = min(range(len(cost)), key=cost.__getitem__, default=None)
    if fuel is None or cost[fuel] == unreachable:
        raise NoStationInRange("No plan fits the range with these detour and minimum purchase settings.")

    fuel += end - position
    # Walk backwards to find which stations that cheapest way used.
    chosen = []
    for c, step, off, came_from in reversed(history):
        if fuel in came_from:
            chosen.append((c, (fuel + off) / units))
            fuel = came_from[fuel]
        fuel += step
    return chosen[::-1]


def _legs(distance, chosen):
    """Miles driven from each pump to the next one, or to the finish, detours included."""
    legs = [a.off_route + b.mile - a.mile + b.off_route for a, b in zip(chosen, chosen[1:])]
    return legs + [chosen[-1].off_route + distance - chosen[-1].mile]


def _buy(distance, chosen, initial, minimum):
    """Purchases that follow the chosen fuel levels, using exact distances."""
    if not chosen:
        return []
    legs = _legs(distance, [c for c, _ in chosen])
    fuel = initial - chosen[0][0].mile - chosen[0][0].off_route
    stops = []
    for i, ((c, level), leg) in enumerate(zip(chosen, legs)):
        needed = leg if i == len(chosen) - 1 else max(level, leg)  # no spare fuel at the finish
        buy = max(minimum, needed - fuel)
        stops.append(FuelStop(c.station, c.mile, buy / MILES_PER_GALLON, 2 * c.off_route))
        fuel += buy - leg
    return stops


def _price(distance, chosen, initial):
    """Exact cheapest purchases for a fixed sequence of stops, including their detours."""
    while chosen:
        legs = _legs(distance, chosen)
        fuel = initial - chosen[0].mile - chosen[0].off_route
        bought = []
        # At each stop: if a cheaper station is within range, buy just enough to reach it.
        # Otherwise fill the tank. Near the finish, buy only what is needed.
        for i, stop in enumerate(chosen):
            ahead, target = 0.0, MAX_RANGE_MILES
            for j in range(i, len(chosen)):
                ahead += legs[j]
                if ahead > MAX_RANGE_MILES:
                    break
                if j + 1 == len(chosen) or chosen[j + 1].station.price < stop.station.price:
                    target = ahead  # just enough to reach something cheaper, or the finish
                    break
            buy = max(0.0, target - fuel)
            bought.append(buy)
            fuel += buy - legs[i]
        unused = next((i for i, buy in enumerate(bought) if buy < 1e-6), None)
        if unused is None:
            break
        chosen = chosen[:unused] + chosen[unused + 1 :]  # no purchase, so no reason to leave the road
    return [
        FuelStop(c.station, c.mile, buy / MILES_PER_GALLON, 2 * c.off_route) for c, buy in zip(chosen, bought)
    ]
