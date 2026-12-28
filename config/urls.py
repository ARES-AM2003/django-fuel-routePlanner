from django.urls import include, path

urlpatterns = [path("", include("route.api.urls"))]
