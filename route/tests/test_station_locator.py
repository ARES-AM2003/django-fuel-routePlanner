from django.test import SimpleTestCase

from route.station_data.station_locator import Locator


class LocatorTests(SimpleTestCase):
    def setUp(self):
        self.locator = Locator(
            {("tomah", "WI"): (43.98, -90.50)},
            [("44.016", "-90.493", "143")],
            [("44.019", "-90.502", "Kwik Trip", "Kwik Trip", "")],
        )

    def source(self, name, address, city="Tomah"):
        return self.locator.locate(name, address, city, "WI")[1]

    def test_order_of_preference(self):
        self.assertEqual(self.source("KWIK TRIP #796", "I-94, EXIT 143 & US-12"), "exit+station")
        self.assertEqual(self.source("OTHER STOP", "I-94, EXIT 143"), "exit")
        self.assertEqual(self.source("KWIK TRIP #796", "US-12"), "station")
        self.assertEqual(self.source("OTHER STOP", "US-12"), "city")
        self.assertEqual(self.source("OTHER STOP", "US-12", city="Nowhere"), "")

    def test_exit_written_in_short_forms(self):
        for address in ("I-94 EX 143", "I-94, EXIT-143", "I-94, Ex. 143", "I-94 EXIT #143"):
            with self.subTest(address=address):
                self.assertEqual(self.source("OTHER STOP", address), "exit")
