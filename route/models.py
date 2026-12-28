from django.db import models


class Station(models.Model):
    """One truck stop and its fuel price, loaded from the price CSV."""

    opis_id = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=120)
    city = models.CharField(max_length=60)
    state = models.CharField(max_length=2)
    rack_id = models.PositiveIntegerField()
    price = models.DecimalField(max_digits=10, decimal_places=8)  # USD per gallon
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    # how the coordinates were found: exit+station, exit, station, city, manual or blank
    location_source = models.CharField(max_length=12, blank=True)

    class Meta:
        constraints = [
            # also serves lookups by opis_id (leading column)
            models.UniqueConstraint(
                fields=["opis_id", "name", "address", "city", "state", "rack_id"],
                name="station_unique_row",
            )
        ]
        indexes = [
            models.Index(fields=["state", "city"], name="station_state_city"),
            models.Index(fields=["latitude", "longitude"], name="station_lat_lon"),
        ]

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state})"
