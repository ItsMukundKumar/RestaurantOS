import json

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from restaurants.models import (
    Membership,
    MenuCategory,
    MenuItem,
    Restaurant,
    RestaurantTable,
)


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


class MenuAndTableManagementTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("owner@example.com", "Strong-password-72!")
        self.waiter = User.objects.create_user("waiter@example.com", "Strong-password-72!")
        self.other_admin = User.objects.create_user("other-owner@example.com", "Strong-password-72!")
        self.restaurant = Restaurant.objects.create(name="North Cafe")
        self.other_restaurant = Restaurant.objects.create(name="South Cafe")
        Membership.objects.create(
            restaurant=self.restaurant,
            user=self.admin,
            role=Membership.Role.ADMIN,
        )
        Membership.objects.create(
            restaurant=self.restaurant,
            user=self.waiter,
            role=Membership.Role.WAITER,
        )
        Membership.objects.create(
            restaurant=self.other_restaurant,
            user=self.other_admin,
            role=Membership.Role.ADMIN,
        )
        self.category = MenuCategory.objects.create(
            restaurant=self.restaurant,
            name="Starters",
            display_order=1,
        )
        self.item = MenuItem.objects.create(
            restaurant=self.restaurant,
            category=self.category,
            name="Soup",
            description="Daily soup",
            price="5.50",
        )
        self.table = RestaurantTable.objects.create(
            restaurant=self.restaurant,
            name="Table 1",
        )

    def test_menu_and_table_data_is_tenant_scoped(self):
        self.client.force_login(self.admin)

        self.assertEqual(
            self.client.get(reverse("category-list", args=[self.restaurant.pk])).json()["categories"][0]["name"],
            "Starters",
        )
        self.assertEqual(
            self.client.get(reverse("item-list", args=[self.restaurant.pk])).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("table-list", args=[self.restaurant.pk])).json()["tables"][0]["name"],
            "Table 1",
        )
        self.assertEqual(
            self.client.get(reverse("category-detail", args=[self.other_restaurant.pk, self.category.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("item-detail", args=[self.other_restaurant.pk, self.item.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("table-detail", args=[self.other_restaurant.pk, self.table.pk])).status_code,
            404,
        )

    def test_admin_crud_categories_items_and_tables(self):
        self.client.force_login(self.admin)

        category_response = self.client.post(
            reverse("category-list", args=[self.restaurant.pk]),
            data=json.dumps({"name": "Mains", "displayOrder": 2, "isActive": True}),
            content_type="application/json",
        )
        self.assertEqual(category_response.status_code, 201)
        mains_id = category_response.json()["id"]

        item_response = self.client.post(
            reverse("item-list", args=[self.restaurant.pk]),
            data=json.dumps(
                {
                    "categoryId": mains_id,
                    "name": "Pasta",
                    "description": "Fresh pasta",
                    "price": "12.50",
                    "isAvailable": True,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(item_response.status_code, 201)
        item_id = item_response.json()["id"]

        table_response = self.client.post(
            reverse("table-list", args=[self.restaurant.pk]),
            data=json.dumps({"name": "Patio 2"}),
            content_type="application/json",
        )
        self.assertEqual(table_response.status_code, 201)
        table_id = table_response.json()["id"]

        self.assertEqual(
            self.client.patch(
                reverse("item-detail", args=[self.restaurant.pk, item_id]),
                data=json.dumps({"price": "13.75"}),
                content_type="application/json",
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                reverse("table-detail", args=[self.restaurant.pk, table_id]),
                data=json.dumps({"name": "Patio 3"}),
                content_type="application/json",
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete(
                reverse("category-detail", args=[self.restaurant.pk, mains_id])
            ).status_code,
            409,
        )

    def test_waiter_cannot_mutate_menu_or_tables(self):
        self.client.force_login(self.waiter)

        self.assertEqual(
            self.client.post(
                reverse("category-list", args=[self.restaurant.pk]),
                data=json.dumps({"name": "Forbidden"}),
                content_type="application/json",
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("table-list", args=[self.restaurant.pk]),
                data=json.dumps({"name": "Forbidden table"}),
                content_type="application/json",
            ).status_code,
            403,
        )

    def test_validation_rejects_duplicate_names_prices_and_cross_tenant_categories(self):
        self.client.force_login(self.admin)

        duplicate_category = self.client.post(
            reverse("category-list", args=[self.restaurant.pk]),
            data=json.dumps({"name": "Starters"}),
            content_type="application/json",
        )
        self.assertEqual(duplicate_category.status_code, 409)

        invalid_item = self.client.post(
            reverse("item-list", args=[self.restaurant.pk]),
            data=json.dumps(
                {"categoryId": self.category.pk, "name": "Bad price", "price": "-1"}
            ),
            content_type="application/json",
        )
        self.assertEqual(invalid_item.status_code, 400)

        other_category = MenuCategory.objects.create(
            restaurant=self.other_restaurant,
            name="Other",
        )
        cross_tenant_item = self.client.post(
            reverse("item-list", args=[self.restaurant.pk]),
            data=json.dumps(
                {"categoryId": other_category.pk, "name": "Cross tenant", "price": "1"}
            ),
            content_type="application/json",
        )
        self.assertEqual(cross_tenant_item.status_code, 404)

    def test_qr_association_is_unique_stable_and_resolves_public_menu(self):
        second_table = RestaurantTable.objects.create(
            restaurant=self.restaurant,
            name="Table 2",
        )
        self.assertNotEqual(self.table.identifier, second_table.identifier)
        self.assertEqual(
            self.table.identifier,
            RestaurantTable.objects.get(pk=self.table.pk).identifier,
        )

        self.client.force_login(self.admin)
        qr_response = self.client.get(
            reverse("table-qr", args=[self.restaurant.pk, self.table.pk])
        )
        self.assertEqual(qr_response.status_code, 200)
        self.assertEqual(qr_response["Content-Type"], "image/png")
        self.assertTrue(qr_response.content.startswith(b"\x89PNG"))

        public_response = self.client.get(
            reverse(
                "public-table-menu",
                args=[self.restaurant.pk, str(self.table.identifier)],
            )
        )
        self.assertEqual(public_response.status_code, 200)
        public_json = public_response.json()
        self.assertEqual(public_json["table"]["identifier"], str(self.table.identifier))
        self.assertEqual(public_json["restaurant"]["id"], self.restaurant.pk)
        self.assertEqual(public_json["categories"][0]["items"][0]["name"], "Soup")
