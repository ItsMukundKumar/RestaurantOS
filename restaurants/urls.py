from django.urls import path

from restaurants import order_views
from restaurants import views

urlpatterns = [
    path("qr/<uuid:public_token>/", order_views.table_qr_menu, name="table-qr-menu"),
    path("orders/quote/", order_views.quote_public_order, name="public-order-quote"),
    path("orders/", order_views.create_public_order, name="public-order-create"),
    path(
        "orders/<uuid:tracking_token>/",
        order_views.track_public_order,
        name="public-order-track",
    ),
    path(
        "orders/<uuid:tracking_token>/payment/",
        order_views.create_payment_order,
        name="payment-order-create",
    ),
    path("payments/verify/", order_views.verify_payment, name="payment-verify"),
    path("payments/razorpay/webhook/", order_views.razorpay_webhook, name="razorpay-webhook"),
    path("restaurants/", views.restaurant_list_create, name="restaurant-list"),
    path("restaurants/<int:restaurant_id>/", views.restaurant_detail, name="restaurant-detail"),
    path(
        "restaurants/<int:restaurant_id>/settings/",
        order_views.update_restaurant_settings,
        name="restaurant-settings",
    ),
    path(
        "restaurants/<int:restaurant_id>/members/",
        views.restaurant_members,
        name="restaurant-members",
    ),
    path(
        "restaurants/<int:restaurant_id>/menu/",
        order_views.manage_menu,
        name="restaurant-menu",
    ),
    path(
        "restaurants/<int:restaurant_id>/menu/items/<int:item_id>/",
        order_views.manage_menu_item,
        name="restaurant-menu-item",
    ),
    path(
        "restaurants/<int:restaurant_id>/tables/",
        order_views.manage_tables,
        name="restaurant-tables",
    ),
    path(
        "restaurants/<int:restaurant_id>/tables/<int:table_id>/",
        order_views.manage_table,
        name="restaurant-table",
    ),
    path(
        "restaurants/<int:restaurant_id>/orders/",
        order_views.list_restaurant_orders,
        name="restaurant-orders",
    ),
    path(
        "restaurants/<int:restaurant_id>/orders/<int:order_id>/status/",
        order_views.update_order_status,
        name="restaurant-order-status",
    ),
    path(
        "restaurants/<int:restaurant_id>/analytics/",
        order_views.restaurant_analytics,
        name="restaurant-analytics",
    ),
    path(
        "restaurants/<int:restaurant_id>/subscription/",
        order_views.restaurant_subscription,
        name="restaurant-subscription",
    ),
    path("platform/overview/", order_views.platform_overview, name="platform-overview"),
    path(
        "platform/restaurants/",
        order_views.platform_restaurants,
        name="platform-restaurants",
    ),
]
