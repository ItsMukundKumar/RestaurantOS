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
    path(
        "restaurants/<int:restaurant_id>/categories/",
        views.category_list_create,
        name="category-list",
    ),
    path(
        "restaurants/<int:restaurant_id>/categories/<int:category_id>/",
        views.category_detail,
        name="category-detail",
    ),
    path(
        "restaurants/<int:restaurant_id>/items/",
        views.item_list_create,
        name="item-list",
    ),
    path(
        "restaurants/<int:restaurant_id>/items/<int:item_id>/",
        views.item_detail,
        name="item-detail",
    ),
    path(
        "restaurants/<int:restaurant_id>/tables/",
        views.table_list_create,
        name="table-list",
    ),
    path(
        "restaurants/<int:restaurant_id>/tables/<int:table_id>/",
        views.table_detail,
        name="table-detail",
    ),
    path(
        "restaurants/<int:restaurant_id>/tables/<int:table_id>/qr/",
        views.table_qr,
        name="table-qr",
    ),
    path(
        "menu/<int:restaurant_id>/tables/<uuid:identifier>/",
        views.public_table_menu,
        name="public-table-menu",
    ),
]
