from django.contrib import admin

from restaurants.models import (
    DiningTable,
    MenuCategory,
    MenuItem,
    Membership,
    Order,
    OrderItem,
    Payment,
    PaymentWebhookEvent,
    Restaurant,
    Subscription,
)


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    inlines = (MembershipInline,)
    list_display = ("name", "created_at")
    search_fields = ("name",)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "user", "role", "created_at")
    list_filter = ("role", "restaurant")
    search_fields = ("restaurant__name", "user__email")


@admin.register(DiningTable)
class DiningTableAdmin(admin.ModelAdmin):
    list_display = ("name", "restaurant", "is_active")
    list_filter = ("is_active", "restaurant")
    search_fields = ("name", "restaurant__name")
    readonly_fields = ("public_token",)


@admin.register(MenuCategory)
class MenuCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "restaurant", "position", "is_active")
    list_filter = ("is_active", "restaurant")
    search_fields = ("name", "restaurant__name")


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = ("name", "restaurant", "category", "price", "is_available")
    list_filter = ("is_available", "restaurant", "category")
    search_fields = ("name", "restaurant__name", "category__name")


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    readonly_fields = ("menu_item", "item_name", "quantity", "unit_price")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "restaurant",
        "table",
        "status",
        "payment_status",
        "total",
        "created_at",
    )
    list_filter = ("status", "payment_status", "restaurant")
    search_fields = ("idempotency_key", "customer_name", "customer_phone")
    readonly_fields = (
        "tracking_token",
        "idempotency_key",
        "customer_name",
        "customer_phone",
        "status",
        "payment_status",
        "subtotal",
        "tax",
        "total",
        "currency",
        "created_at",
        "updated_at",
    )
    inlines = (OrderItemInline,)


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("order", "provider_order_id", "amount", "currency", "status")
    list_filter = ("status", "currency")
    search_fields = ("provider_order_id", "provider_payment_id", "order__idempotency_key")
    readonly_fields = (
        "order",
        "provider_order_id",
        "provider_payment_id",
        "amount",
        "currency",
        "status",
        "signature",
        "created_at",
        "updated_at",
    )


@admin.register(PaymentWebhookEvent)
class PaymentWebhookEventAdmin(admin.ModelAdmin):
    list_display = ("event_id", "processed_at")
    search_fields = ("event_id", "payload_hash")
    readonly_fields = ("event_id", "payload_hash", "processed_at")


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "plan", "status", "updated_at")
    list_filter = ("plan", "status")
    search_fields = ("restaurant__name",)
