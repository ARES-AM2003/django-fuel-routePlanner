from django.urls import path, re_path

from route.api import views


urlpatterns = [
    re_path(r"^api/route/?$", views.trip_api, name="trip-api"),
    path("map", views.trip_map, name="trip-map"),
]
