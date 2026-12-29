import http.client
import io
import json
from email.message import Message
from unittest import mock

from django.test import SimpleTestCase

from route.entities import Location
from route.entities import LocationError, NoDrivingRoute, RoutingError
from route.services.osrm import OsrmRouteProvider
from route.services.osrm import decode

ENCODED = "_p~iF~ps|U_ulLnnqC_mqNvxq`@"  # the format's published example
START, FINISH = Location(41.0, -87.0), Location(34.0, -118.0)


def response(status=200):
    payload = {"routes": [{"distance": 16093.44, "duration": 600, "geometry": ENCODED}]}
    result = io.BytesIO(json.dumps(payload).encode())
    result.status, result.headers = status, Message()
    return result


class OsrmTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch("http.client.HTTPSConnection")
        self.connect = patcher.start()
        self.addCleanup(patcher.stop)
        self.connection = self.connect.return_value
        self.provider = OsrmRouteProvider("https://osrm.test")

    def test_decodes_polyline(self):
        self.assertEqual(decode(ENCODED), [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)])

    def test_one_request_then_cached(self):
        self.connection.getresponse.return_value = response()
        route = self.provider.get_route(START, FINISH)
        self.assertIs(self.provider.get_route(START, FINISH), route)
        self.assertEqual(self.connection.request.call_count, 1)
        self.assertIn("/driving/-87.0,41.0;-118.0,34.0?", self.connection.request.call_args.args[1])
        self.assertEqual((route.distance_miles, len(route.points)), (10, 3))

    def test_waypoints_are_sent_in_order(self):
        self.connection.getresponse.return_value = response()
        self.provider.get_route(START, Location(38.0, -100.0), FINISH)
        self.assertIn("/driving/-87.0,41.0;-100.0,38.0;-118.0,34.0?", self.connection.request.call_args.args[1])

    def test_reuses_connection_and_reconnects_if_server_closed_it(self):
        self.connection.getresponse.side_effect = [response(), http.client.RemoteDisconnected(), response()]
        self.provider.get_route(START, FINISH)
        self.provider.get_route(FINISH, START)
        self.assertEqual(self.connect.call_count, 2)

    def test_no_road_and_far_from_road(self):
        for payload, error in [
            ({"code": "NoRoute"}, NoDrivingRoute),
            ({"code": "Ok", "waypoints": [{"distance": 30000}], "routes": []}, LocationError),
        ]:
            reply = io.BytesIO(json.dumps(payload).encode())
            reply.status, reply.headers = 200 if payload["code"] == "Ok" else 400, Message()
            self.connection.getresponse.return_value = reply
            with self.subTest(payload["code"]), self.assertRaises(error):
                self.provider.get_route(START, FINISH)

    def test_failures_become_routing_errors_and_are_not_cached(self):
        self.connection.getresponse.side_effect = [TimeoutError(), response(500), response()]
        for _ in range(2):
            with self.assertRaises(RoutingError):
                self.provider.get_route(START, FINISH)
        self.assertEqual(self.provider.get_route(START, FINISH).duration_seconds, 600)
