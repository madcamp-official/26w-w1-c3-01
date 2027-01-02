from django.urls import path
from . import views

urlpatterns = [
    path("", views.club_list),
    path("<int:pk>/", views.ClubDetail.as_view()),
]
