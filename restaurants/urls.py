from django.urls import path

from restaurants import views

urlpatterns = [
    path("restaurants/", views.restaurant_list_create, name="restaurant-list"),
    path("restaurants/<int:restaurant_id>/", views.restaurant_detail, name="restaurant-detail"),
    path(
        "restaurants/<int:restaurant_id>/members/",
        views.restaurant_members,
        name="restaurant-members",
    ),
]
