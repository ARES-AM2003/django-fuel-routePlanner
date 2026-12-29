from django.test import SimpleTestCase

from route.station_data.position_check import Exits, on_named_road, same_business


class PositionCheckTests(SimpleTestCase):
    def test_road_named_in_the_address(self):
        self.assertTrue(on_named_road("I-75, EXIT 329 & SR-44", "FL", {"FL 44"}))
        self.assertTrue(on_named_road("I-2", "TX", {"I 2", "US 83"}))
        self.assertFalse(on_named_road("I-75, EXIT 20", "TN", {"I 40", "TN 20"}))

    def test_exit_named_in_the_address(self):
        exits = Exits([("35.15", "-84.95", "20A;20B")])
        self.assertTrue(exits.near("I-75, EXIT 20", (35.153, -84.953)))
        self.assertFalse(exits.near("I-75, EXIT 20", (36.03, -84.20)))
        self.assertIsNone(exits.near("US-11", (35.15, -84.95)))

    def test_exits_of_that_number_around_a_town(self):
        exits = Exits([("41.44", "-105.94", "290"), ("39.74", "-104.69", "290")])
        self.assertEqual(exits.around("I-80, EXIT 290", (41.31, -105.59), 30), [(41.44, -105.94)])
        self.assertEqual(exits.around("US-30", (41.31, -105.59), 30), [])

    def test_business_name(self):
        self.assertTrue(same_business("LOVES TRAVEL STOP #739", "Love's"))
        self.assertFalse(same_business("SPEEDWAY #2958", "Chevron"))
        self.assertFalse(same_business("SPEEDWAY #2958", None))
