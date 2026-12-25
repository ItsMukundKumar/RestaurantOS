import json

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from restaurants.models import Membership, Restaurant


class RestaurantIsolationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin@example.com", "Strong-password-72!")
        self.kitchen = User.objects.create_user("kitchen@example.com", "Strong-password-72!")
        self.waiter = User.objects.create_user("waiter@example.com", "Strong-password-72!")
        self.other_user = User.objects.create_user("other@example.com", "Strong-password-72!")
        self.restaurant = Restaurant.objects.create(name="North Cafe")
        self.other_restaurant = Restaurant.objects.create(name="South Cafe")
        Membership.objects.create(
            restaurant=self.restaurant,
            user=self.admin,
            role=Membership.Role.ADMIN,
        )
        Membership.objects.create(
            restaurant=self.restaurant,
            user=self.kitchen,
            role=Membership.Role.KITCHEN,
        )
        Membership.objects.create(
            restaurant=self.restaurant,
            user=self.waiter,
            role=Membership.Role.WAITER,
        )
        Membership.objects.create(
            restaurant=self.other_restaurant,
            user=self.other_user,
            role=Membership.Role.ADMIN,
        )

    def test_restaurant_list_and_detail_are_scoped_to_membership(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("restaurant-list"))
        self.assertEqual(
            response.json()["restaurants"],
            [{"id": self.restaurant.pk, "name": self.restaurant.name}],
        )
        self.assertEqual(
            self.client.get(
                reverse("restaurant-detail", args=[self.other_restaurant.pk])
            ).status_code,
            404,
        )

    def test_admin_can_assign_a_role_only_in_their_restaurant(self):
        self.client.force_login(self.admin)
        url = reverse("restaurant-members", args=[self.restaurant.pk])
        payload = json.dumps({"email": self.other_user.email, "role": Membership.Role.KITCHEN})

        response = self.client.post(url, data=payload, content_type="application/json")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            Membership.objects.get(restaurant=self.restaurant, user=self.other_user).role,
            Membership.Role.KITCHEN,
        )
        self.assertEqual(
            Membership.objects.get(restaurant=self.other_restaurant, user=self.other_user).role,
            Membership.Role.ADMIN,
        )

    def test_kitchen_and_waiter_cannot_manage_members(self):
        url = reverse("restaurant-members", args=[self.restaurant.pk])

        for user in (self.kitchen, self.waiter):
            with self.subTest(role=user.email):
                self.client.force_login(user)
                self.assertEqual(self.client.get(url).status_code, 404)
                response = self.client.post(
                    url,
                    data=json.dumps(
                        {"email": self.other_user.email, "role": Membership.Role.ADMIN}
                    ),
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 404)

    def test_admin_cannot_manage_members_of_another_restaurant(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("restaurant-members", args=[self.other_restaurant.pk]),
            data=json.dumps({"email": self.other_user.email, "role": Membership.Role.WAITER}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            Membership.objects.get(restaurant=self.other_restaurant, user=self.other_user).role,
            Membership.Role.ADMIN,
        )

    def test_restaurant_creation_grants_admin_membership_without_global_staff(self):
        self.client.force_login(self.other_user)

        response = self.client.post(
            reverse("restaurant-list"),
            data=json.dumps({"name": "New Cafe"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        restaurant = Restaurant.objects.get(pk=response.json()["id"])
        self.assertEqual(
            Membership.objects.get(restaurant=restaurant, user=self.other_user).role,
            Membership.Role.ADMIN,
        )
        self.other_user.refresh_from_db()
        self.assertFalse(self.other_user.is_staff)

    def test_anonymous_users_see_no_restaurants(self):
        self.assertFalse(Restaurant.objects.for_user(AnonymousUser()).exists())
