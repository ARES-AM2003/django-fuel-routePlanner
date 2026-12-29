from django.conf import settings
from django.test import SimpleTestCase

from route.entities import LocationError
from route.services.geocoder import CityGeocoder


class CityGeocoderTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.geocoder = CityGeocoder(settings.DATA_DIR / "us_cities.csv")

    def test_large_cities_and_spellings(self):
        for query, lat in [
            ("Chicago, IL", 41.9), ("new york, ny", 40.7), ("Los Angeles, CA", 34.1), ("Washington, DC", 38.9),
            ("Saint Louis, MO", 38.6), ("Chicago, Illinois", 41.9), ("Chicago, IL, USA", 41.9), ("new york, new york", 40.7), ("Fort Worth, TX", 32.7), ("41.8781,-87.6298", 41.9),
        ]:
            with self.subTest(query=query):
                self.assertAlmostEqual(self.geocoder.locate(query).lat, lat, delta=0.2)

    def test_rejects_bad_or_uncovered_input(self):
        for query in ["Chicago", "Toronto, ON", "Anchorage, AK", "51.5,-0.12", "Nowhereville, TX", ""]:
            with self.subTest(query=query), self.assertRaises(LocationError):
                self.geocoder.locate(query)
