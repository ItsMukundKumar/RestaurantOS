from django.urls import path

from restaurants.consumers import RestaurantOrderConsumer

websocket_urlpatterns = [
    path(
        "ws/restaurants/<int:restaurant_id>/orders/",
        RestaurantOrderConsumer.as_asgi(),
        name="restaurant-order-stream",
    ),
]
