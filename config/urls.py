from django.contrib import admin
from django.urls import include, path

from config.views import health
from restaurants import order_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "order/<uuid:public_token>/",
        order_views.customer_order_panel,
        name="customer-order-panel",
    ),
    path(
        "track/<uuid:tracking_token>/",
        order_views.customer_order_tracking_page,
        name="customer-order-tracking-page",
    ),
    path("api/auth/", include("accounts.urls")),
    path("api/", include("restaurants.urls")),
    path("health/", health, name="health"),
]
