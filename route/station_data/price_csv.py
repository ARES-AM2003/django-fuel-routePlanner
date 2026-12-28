import csv
from decimal import Decimal

from route.station_data.station_locator import city_key


CANADA = {"AB", "BC", "MB", "NB", "NS", "ON", "QC", "SK", "YT"}
COLUMNS = {
    "opis_id": "OPIS Truckstop ID",
    "name": "Truckstop Name",
    "address": "Address",
    "city": "City",
    "state": "State",
    "rack_id": "Rack ID",
}
LOCATION_KEY = ("opis_id", "name", "address", "city", "state")


def clean_rows(rows):
    """US rows only, whitespace collapsed; rows differing only in price keep the minimum."""
    cheapest = {}
    for row in rows:
        fields = {field: " ".join(row[column].split()) for field, column in COLUMNS.items()}
        if fields["state"] in CANADA:
            continue
        key = tuple(fields.values())
        price = Decimal(row["Retail Price"]).quantize(Decimal("0.00000001"))
        if key not in cheapest or price < cheapest[key]["price"]:
            cheapest[key] = {**fields, "price": price}
    return list(cheapest.values())


def read_stations(path):
    with open(path, newline="", encoding="utf-8-sig") as file:
        return clean_rows(csv.DictReader(file))


def read_locations(path):
    """{LOCATION_KEY values: (lat, lon, source)} as written by build_locations."""
    with open(path, newline="", encoding="utf-8") as file:
        return {
            tuple(row[field] for field in LOCATION_KEY): (float(row["latitude"]), float(row["longitude"]), row["source"])
            for row in csv.DictReader(file)
        }


def read_overrides(path):
    """Hand-checked coordinates for cities the datasets don't know: {(city_key, state): (lat, lon)}."""
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as file:
        return {(city_key(r["city"]), r["state"]): (float(r["latitude"]), float(r["longitude"])) for r in csv.DictReader(file)}
