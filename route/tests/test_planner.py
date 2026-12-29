import random
from unittest import mock

from django.test import SimpleTestCase

from route.services import planner
from route.services.geo import Candidate, sample, simplify, stations_along, waypoint
from route.entities import Location, Station
from route.entities import NoStationInRange


def station(price, lat=40.0, lon=-90.0, name="S"):
    return Station(1, name, "", "", "IL", price, Location(lat, lon))


def candidates(*pairs, off=0.0):
    return [Candidate(station(price), mile, off) for mile, price in pairs]


def summary(stops):
    return [(round(s.mile), round(s.gallons, 2)) for s in stops]


class PlannerTests(SimpleTestCase):
    def test_short_trip_buys_only_what_it_needs(self):
        self.assertEqual(summary(planner.plan_stops(200, candidates((0, 3.0)))), [(0, 20)])

    def test_buys_just_enough_to_reach_a_cheaper_station(self):
        stops = planner.plan_stops(600, candidates((0, 4.0), (100, 3.0)))
        self.assertEqual(summary(stops), [(0, 10), (100, 50)])

    def test_fills_up_when_nothing_cheaper_is_in_range(self):
        stops = planner.plan_stops(1200, candidates((0, 3.0), (400, 3.5), (700, 3.6), (900, 3.2)))
        self.assertEqual(summary(stops), [(0, 50), (400, 40), (900, 30)])

    def test_start_fuel_is_not_paid_for(self):
        self.assertEqual(planner.plan_stops(400, candidates((0, 3.0)), start_fuel=50), [])
        stops = planner.plan_stops(800, candidates((100, 3.0), (450, 3.5)), start_fuel=50)
        self.assertAlmostEqual(sum(s.gallons for s in stops), 30)

    def test_gap_longer_than_range_is_an_error(self):
        for stations in [candidates((0, 3.0), (600, 3.0)), []]:
            with self.assertRaises(NoStationInRange):
                planner.plan_stops(1100, stations)

    def test_more_start_fuel_is_only_suggested_when_it_could_help(self):
        with self.assertRaisesMessage(NoStationInRange, "start_fuel"):
            planner.plan_stops(600, candidates((300, 3.0)), start_fuel=10)
        with self.assertRaises(NoStationInRange) as full_tank:
            planner.plan_stops(1100, [], start_fuel=50)
        self.assertNotIn("start_fuel", str(full_tank.exception))

    def test_detour_fuel_is_charged_and_not_worth_it_stops_are_dropped(self):
        near, far = Candidate(station(3.00), 0, 0.0), Candidate(station(2.99), 100, 9.0)
        self.assertEqual(len(planner.plan_stops(300, [near, far])), 2)
        with_detour = planner.plan_stops(300, [near, far], include_detour=True)
        self.assertEqual(summary(with_detour), [(0, 30)])

    def test_start_station_on_the_route_is_listed_once(self):
        first = station(3.0)
        stops = planner.plan_stops(800, [Candidate(first, 0.4, 0.1), *candidates((300, 3.5), (600, 3.6))], start=(first, 0.1))
        self.assertEqual([s.station.price for s in stops], [3.0, 3.5])

    def test_little_start_fuel_still_reaches_a_nearby_station(self):
        stops = planner.plan_stops(100, candidates((5, 3.0)), start_fuel=1, include_detour=True)
        self.assertAlmostEqual(sum(s.gallons for s in stops), 9)

    def test_a_drop_of_start_fuel_never_raises_the_bill(self):
        start, route = (station(3.0), 2.0), candidates((50, 4.0), (400, 3.5))
        empty = sum(s.cost for s in planner.plan_stops(700, route, start=start))
        drop = sum(s.cost for s in planner.plan_stops(700, route, start=start, start_fuel=0.001))
        self.assertLessEqual(drop, empty)

    def test_long_leg_still_works_with_detours_when_it_really_fits(self):
        route = [Candidate(station(3.0), 0, 1.0), Candidate(station(3.1), 495, 1.0)]
        self.assertEqual(len(planner.plan_stops(800, route, include_detour=True)), 2)
        with self.assertRaises(NoStationInRange):  # 495 along the road + 6 off it is more than a tank
            planner.plan_stops(800, [Candidate(station(3.0), 0, 0.0), Candidate(station(3.1), 495, 6.0)], include_detour=True)

    def test_distant_first_station_is_reported_where_it_is(self):
        stops = planner.plan_stops(600, candidates((288, 3.0), (500, 3.5)))
        self.assertEqual(summary(stops), [(288, 50), (500, 10)])

    def test_never_runs_dry_on_the_way_to_a_station(self):
        route = [Candidate(station(3.0), 0, 0.0), Candidate(station(2.0), 100, 5.0), Candidate(station(3.5), 400, 5.0)]
        stops = planner.plan_stops(700, route, include_detour=True)
        fuel, mile, off = 0.0, 0.0, 0.0
        for stop in stops:
            next_off = stop.detour_miles / 2
            fuel -= off + (stop.mile - mile) + next_off
            self.assertGreaterEqual(fuel, -1e-6)
            fuel += stop.gallons * 10
            self.assertLessEqual(fuel, 500 + 1e-6)
            mile, off = stop.mile, next_off
        self.assertAlmostEqual(fuel - off - (700 - mile), 0, places=6)

    def test_detour_leg_that_only_just_fits(self):
        route = [Candidate(station(3.0), 0, 0.0), Candidate(station(3.1), 498.4, 1.2)]
        self.assertEqual(len(planner.plan_stops(800, route, include_detour=True)), 2)

    def test_first_miles_use_the_cheaper_of_two_stations_at_the_same_spot(self):
        route = [Candidate(station(4.0), 100, 0.0), Candidate(station(3.0), 100, 0.0)]
        for detour in (False, True):
            stops = planner.plan_stops(300, route, include_detour=detour)
            self.assertEqual([s.station.price for s in stops], [3.0])

    def test_minimum_purchase_skips_tiny_top_ups(self):
        route = [Candidate(station(3.0), 0, 0.0), Candidate(station(2.9), 490, 0.0), Candidate(station(2.0), 500, 0.0)]
        self.assertLess(min(s.gallons for s in planner.plan_stops(800, route)), 5)
        stops = planner.plan_stops(800, route, min_gallons=10)
        fuel, mile = 0.0, 0.0
        for stop in stops:
            self.assertGreaterEqual(stop.gallons, 10)
            fuel -= stop.mile - mile
            self.assertGreaterEqual(fuel, -1e-6)
            fuel, mile = fuel + stop.gallons * 10, stop.mile
            self.assertLessEqual(fuel, 500)
        self.assertGreaterEqual(fuel, 800 - mile - 1e-6)

    def test_matches_brute_force(self):
        """Compare with exhaustive search over whole-mile fuel levels on a small tank."""
        rng, tank = random.Random(7), 5
        for _ in range(300):
            distance = rng.randint(1, 20)
            prices = {0: rng.randint(1, 9)} | {m: rng.randint(1, 9) for m in range(1, distance) if rng.random() < 0.4}
            costs = {0: 0}  # fuel in tank -> cheapest spend
            for mile in range(distance):
                if mile in prices and costs:
                    costs = {f: min(c + (f - g) * prices[mile] for g, c in costs.items() if g <= f) for f in range(tank + 1) if min(costs) <= f}
                costs = {f - 1: c for f, c in costs.items() if f >= 1}
            with mock.patch.object(planner, "MAX_RANGE_MILES", tank), mock.patch.object(planner, "MILES_PER_GALLON", 1):
                try:
                    got = sum(s.cost for s in planner.plan_stops(distance, candidates(*prices.items())))
                except NoStationInRange:
                    got = None
            self.assertEqual(got if got is None else round(got, 6), min(costs.values(), default=None), (distance, prices))


class CorridorTests(SimpleTestCase):
    def test_keeps_nearby_stations_in_route_order(self):
        points = [Location(40.0, -90.0 + i * 0.01) for i in range(201)]  # about 106 miles east
        stations = [
            station(3, 40.05, -88.5, "late"), station(3, 40.1, -89.8, "early"), station(3, 40.3, -89.0, "too far")
        ]
        found = stations_along(sample(points, 1), stations, 110)
        self.assertEqual([c.station.name for c in found], ["early", "late"])
        self.assertAlmostEqual(found[0].off_route, 6.9, delta=0.3)

    def test_drawn_line_keeps_bends_and_drops_straight_points(self):
        road = (Location(40.0, -90.0), Location(40.0, -89.9), Location(40.0, -89.8), Location(40.1, -89.8))
        self.assertEqual(simplify(road), (road[0], road[2], road[3]))

    def test_a_position_on_the_road_does_not_send_the_route_to_the_other_carriageway(self):
        westbound = (Location(40.001, -89.0), Location(40.001, -90.0))
        self.assertEqual(waypoint(Location(40.0, -89.5), westbound), Location(40.001, -89.5))
        station = Location(40.01, -89.5)  # well off the road: go there
        self.assertEqual(waypoint(station, westbound), station)
