from decimal import Decimal

from django.test import SimpleTestCase

from route.station_data.price_csv import clean_rows


def row(price, name="BP", state="MI"):
    return {
        "OPIS Truckstop ID": "65092", "Truckstop Name": name, "Address": "I-94,  EXIT 210",
        "City": "Dearborn  ", "State": state, "Rack ID": "325", "Retail Price": price,
    }


class CleanRowsTests(SimpleTestCase):
    def test_keeps_minimum_price_drops_canada_and_keeps_different_names(self):
        rows = clean_rows([row("3.579"), row("3.199"), row("4.099"), row("3.5", name="BP 2"), row("2", state="ON")])
        self.assertEqual([r["price"] for r in rows], [Decimal("3.199"), Decimal("3.5")])
        self.assertEqual((rows[0]["city"], rows[0]["address"]), ("Dearborn", "I-94, EXIT 210"))
