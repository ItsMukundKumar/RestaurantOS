from django.conf import settings
from django.db import models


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
