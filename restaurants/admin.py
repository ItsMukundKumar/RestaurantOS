from django.contrib import admin

from restaurants.models import (
    Membership,
    MenuCategory,
    MenuItem,
    Restaurant,
    RestaurantTable,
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


@admin.register(MenuCategory)
class MenuCategoryAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "name", "display_order", "is_active")
    list_filter = ("restaurant", "is_active")
    search_fields = ("name", "restaurant__name")


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "category", "name", "price", "is_available")
    list_filter = ("restaurant", "category", "is_available")
    search_fields = ("name", "description", "restaurant__name")


@admin.register(RestaurantTable)
class RestaurantTableAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "name", "identifier")
    list_filter = ("restaurant",)
    search_fields = ("name", "restaurant__name")
