from django.contrib import admin

from restaurants.models import Membership, Restaurant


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
