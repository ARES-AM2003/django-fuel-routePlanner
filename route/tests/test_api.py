from unittest import mock

from django.core.cache import cache
from django.db import OperationalError
from django.test import SimpleTestCase, TestCase

from route.services.trip import PlanTrip
from route.entities import Location, Route, Station
from route.entities import LocationError, RoutingError, StationDataMissing
from route.models import Station as StationRecord
from route.services.trip import DbStationRepository

START, FINISH = Location(40.0, -90.0), Location(40.0, -88.0)


class ApiTests(SimpleTestCase):
    def setUp(self):
        cache.clear()  # rate limit counters
        self.geocoder = mock.Mock()
        self.geocoder.locate.side_effect = [START, FINISH] * 2
        self.routes = mock.Mock()
        self.routes.get_route.return_value = Route(106, 7200, (START, FINISH))
        stations = mock.Mock()
        stations.all.return_value = [Station(7, "</script><b>X", "I-1", "Town", "IL", 3.0, START)]
        use_case = PlanTrip(self.geocoder, self.routes, stations)
        patcher = mock.patch("route.api.views.get_plan_trip", return_value=use_case)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, query="start=a&finish=b", path="/api/route"):
        return self.client.get(f"{path}?{query}")

    def test_returns_stops_cost_and_map_link_with_one_routing_call(self):
        data = self.get().json()
        self.assertEqual((data["total_gallons_purchased"], data["total_fuel_cost_usd"]), (10.6, 31.8))
        self.assertEqual((data["starting_fuel"]["station_id"], data["starting_fuel"]["gallons"], data["fuel_stops"]), (7, 10.6, []))
        self.assertIn("/map?start=a&finish=b", data["map_url"])
        self.assertEqual(self.routes.get_route.call_count, 1)

    def test_map_page_escapes_station_names(self):
        page = self.get(path="/map").content.decode()
        self.assertIn("Total fuel cost", page)
        self.assertNotIn("</script><b>X", page)

    def test_long_trip_charges_the_starting_tank_and_the_stops(self):
        self.routes.get_route.return_value = Route(800, 7200, (START, Location(40.0, -89.0), FINISH))
        stations = mock.Mock(all=mock.Mock(return_value=[
            Station(1, "near", "I-1", "Town", "IL", 3.0, START),
            Station(2, "later", "I-1", "Town", "IL", 2.0, FINISH),  # on the route, at its end
            Station(3, "mid", "I-1", "Town", "IL", 4.0, Location(40.0, -89.0)),
        ]))
        with mock.patch("route.api.views.get_plan_trip") as use_case:
            use_case.return_value = PlanTrip(self.geocoder, self.routes, stations)
            data = self.get().json()
        self.assertEqual(data["starting_fuel"]["cost_usd"], 150.0)  # 50 gallons at the nearest price
        self.assertEqual(data["total_gallons_purchased"], 80.0)
        stops = sum(stop["cost_usd"] for stop in data["fuel_stops"])
        self.assertAlmostEqual(data["total_fuel_cost_usd"], 150.0 + stops, places=1)

    def test_a_trip_of_no_distance_uses_no_fuel(self):
        self.routes.get_route.return_value = Route(0, 0, (START, START))
        data = self.get().json()
        self.assertEqual((data["starting_fuel"], data["total_fuel_cost_usd"]), (None, 0))

    def test_second_call_draws_the_route_through_the_stops(self):
        station = Station(1, "mid", "I-1", "Town", "IL", 3.0, Location(40.0, -89.0))
        direct = Route(800, 7200, (START, station.location, FINISH))
        through = Route(812, 7300, (START, station.location, station.location, FINISH))
        use_case = PlanTrip(self.geocoder, self.routes, mock.Mock(all=mock.Mock(return_value=[station])))
        for second, expected in [(through, 812), (RoutingError("x"), None)]:
            self.routes.get_route.reset_mock()
            self.routes.get_route.side_effect = [direct, second]
            with self.subTest(expected), mock.patch("route.api.views.get_plan_trip", return_value=use_case):
                data = self.get().json()
                self.assertEqual((data["distance_miles"], data["distance_via_stops_miles"]), (800, expected))
                self.assertEqual(self.routes.get_route.call_args.args[1], station.location)
                self.assertEqual(any("through the fuel stops" in note for note in data["notes"]), expected is None)

    def test_driving_to_stations_counts_unless_switched_off(self):
        self.geocoder.locate.side_effect = [START, FINISH] * 3  # one pair per request
        self.routes.get_route.return_value = Route(800, 7200, (START, Location(40.0, -89.0), FINISH))
        for query, expected in [("", True), ("&include_detour=false", False), ("&include_detour=TRUE", True)]:
            with self.subTest(query), mock.patch("route.services.trip.plan_stops", return_value=[]) as plan:
                self.get("start=a&finish=b" + query)
                self.assertIs(plan.call_args.kwargs["include_detour"], expected)

    def test_starting_tank_uses_the_cheapest_station_near_the_start(self):
        stations = mock.Mock(all=mock.Mock(return_value=[
            Station(1, "closest", "I-1", "Town", "IL", 6.0, START),
            Station(2, "cheaper", "I-1", "Town", "IL", 3.0, Location(40.1, -90.0)),  # about 7 miles
            Station(3, "too far", "I-1", "Town", "IL", 1.0, Location(41.0, -90.0)),  # about 69 miles
        ]))
        with mock.patch("route.api.views.get_plan_trip") as use_case:
            use_case.return_value = PlanTrip(self.geocoder, self.routes, stations)
            data = self.get().json()
        self.assertEqual((data["starting_fuel"]["station_id"], data["total_fuel_cost_usd"]), (2, 31.8))

    def test_fuel_given_as_start_fuel_is_not_charged(self):
        data = self.get("start=a&finish=b&start_fuel=50").json()
        self.assertEqual((data["starting_fuel"], data["fuel_stops"], data["total_fuel_cost_usd"]), (None, [], 0))

    def test_bad_parameters_are_400(self):
        for query in ["", "start=a", "start=a&finish=b&start_fuel=51", "start=a&finish=b&start_fuel=nan",
                      "start=a&finish=b&include_detour=yes"]:
            with self.subTest(query=query):
                self.assertEqual(self.get(query).status_code, 400)
        self.routes.get_route.assert_not_called()

    def test_domain_errors_map_to_statuses(self):
        for error, status in [(LocationError("x"), 400), (RoutingError("x"), 502), (StationDataMissing("x"), 503)]:
            self.geocoder.locate.side_effect = error
            with self.subTest(status=status), mock.patch("route.api.views.logger"):
                self.assertEqual(self.get().status_code, status)

    def test_flags_ignore_case_and_trailing_slash_is_accepted(self):
        self.assertEqual(self.get("start=a&finish=b&include_detour=True", path="/api/route/").status_code, 200)

    def test_database_outage_is_reported_not_crashed(self):
        with mock.patch.object(StationRecord.objects, "exclude") as exclude:
            exclude.return_value.values_list.return_value.__iter__.side_effect = OperationalError
            with self.assertRaises(StationDataMissing):
                DbStationRepository().all()

    def test_short_trip_with_no_station_nearby_is_priced_at_the_nearest_one(self):
        far = Station(9, "Far", "I-1", "Town", "IL", 4.0, Location(45.0, -90.0))
        with mock.patch("route.api.views.get_plan_trip") as use_case:
            stations = mock.Mock(all=mock.Mock(return_value=[far]))
            use_case.return_value = PlanTrip(self.geocoder, self.routes, stations)
            data = self.get().json()
        self.assertEqual((data["total_fuel_cost_usd"], len(data["notes"])), (42.4, 1))

    def test_eleventh_request_in_a_minute_is_refused_per_ip(self):
        with mock.patch("time.monotonic", return_value=1000.0):
            statuses = [self.get("", path="/map" if i % 2 else "/api/route").status_code for i in range(11)]
            self.assertEqual(statuses, [400] * 10 + [429])
            self.assertEqual(self.get()["Retry-After"], "60")
            self.assertEqual(self.client.get("/api/route", REMOTE_ADDR="10.0.0.2").status_code, 400)
        with mock.patch("time.monotonic", return_value=1060.0):
            self.assertEqual(self.get("").status_code, 400)

    def test_post_is_not_allowed(self):
        self.assertEqual(self.client.post("/api/route").status_code, 405)


class RepositoryTests(TestCase):
    def test_reads_once_and_reports_an_empty_table(self):
        repository = DbStationRepository()
        with self.assertRaises(StationDataMissing):
            repository.all()
        StationRecord.objects.create(
            opis_id=1, name="A", address="x", city="y", state="IL", rack_id=1, price="3.5", latitude=40, longitude=-90
        )
        self.assertEqual(repository.all()[0].price, 3.5)
        with self.assertNumQueries(0):
            repository.all()
