from django.conf import settings
from django.db import models
from django.urls import reverse
import io
import uuid

import qrcode
from qrcode.constants import ERROR_CORRECT_M


class RestaurantQuerySet(models.QuerySet):
    def for_user(self, user):
        if not user or not user.is_authenticated:
            return self.none()
        return self.filter(memberships__user=user)


class Restaurant(models.Model):
    name = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = RestaurantQuerySet.as_manager()

    def __str__(self):
        return self.name


class Membership(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        KITCHEN = "kitchen", "Kitchen"
        WAITER = "waiter", "Waiter"

    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.WAITER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("restaurant", "user"),
                name="unique_restaurant_membership",
            )
        ]
        ordering = ("user__email",)

    def __str__(self):
        return f"{self.user} - {self.restaurant} ({self.role})"


class MenuCategory(models.Model):
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="menu_categories",
    )
    name = models.CharField(max_length=100)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("display_order", "name")
        constraints = [
            models.UniqueConstraint(
                fields=("restaurant", "name"),
                name="unique_restaurant_menu_category",
            )
        ]

    def clean(self):
        super().clean()
        self.name = self.name.strip()

    def __str__(self):
        return f"{self.restaurant.name}: {self.name}"


class MenuItem(models.Model):
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="menu_items",
    )
    category = models.ForeignKey(
        MenuCategory,
        on_delete=models.PROTECT,
        related_name="items",
    )
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    is_available = models.BooleanField(default=True)

    class Meta:
        ordering = ("category__display_order", "category__name", "name")
        constraints = [
            models.UniqueConstraint(
                fields=("restaurant", "category", "name"),
                name="unique_restaurant_category_menu_item",
            )
        ]

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        if self.category_id and self.category.restaurant_id != self.restaurant_id:
            from django.core.exceptions import ValidationError

            raise ValidationError({"category": "The category must belong to this restaurant."})

    def __str__(self):
        return f"{self.restaurant.name}: {self.name}"


class RestaurantTable(models.Model):
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="tables",
    )
    name = models.CharField(max_length=100)
    identifier = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    class Meta:
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(
                fields=("restaurant", "name"),
                name="unique_restaurant_table_name",
            )
        ]

    def clean(self):
        super().clean()
        self.name = self.name.strip()

    @property
    def qr_path(self):
        return reverse(
            "public-table-menu",
            kwargs={"restaurant_id": self.restaurant_id, "identifier": str(self.identifier)},
        )

    def generate_qr(self, base_url=""):
        payload = f"{base_url.rstrip('/')}{self.qr_path}" if base_url else self.qr_path
        image = qrcode.QRCode(
            error_correction=ERROR_CORRECT_M,
            box_size=8,
            border=4,
        )
        image.add_data(payload)
        image.make(fit=True)
        qr_image = image.make_image(fill_color="black", back_color="white")
        output = io.BytesIO()
        qr_image.save(output, format="PNG")
        return output.getvalue(), payload

    def __str__(self):
        return f"{self.restaurant.name}: {self.name}"
