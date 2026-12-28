from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from route.models import Station
from route.station_data.price_csv import LOCATION_KEY, read_locations, read_stations


class Command(BaseCommand):
    help = "Replace the station table with the cleaned fuel price CSV."

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", default=settings.DATA_DIR / "fuel-prices-for-be-assessment.csv")

    @transaction.atomic
    def handle(self, *args, path, **options):
        locations = read_locations(settings.DATA_DIR / "station_locations.csv")
        stations = []
        for row in read_stations(path):
            lat, lon, source = locations.get(tuple(row[f] for f in LOCATION_KEY), (None, None, ""))
            stations.append(Station(**row, latitude=lat, longitude=lon, location_source=source))
        Station.objects.all().delete()
        Station.objects.bulk_create(stations, batch_size=1000)
        self.stdout.write(self.style.SUCCESS(f"Loaded {len(stations)} stations, {sum(s.latitude is None for s in stations)} without coordinates."))
