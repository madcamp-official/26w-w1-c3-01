from django.urls import include, path

urlpatterns = [
    path("api/clubs/", include("clubs.urls")),
]
