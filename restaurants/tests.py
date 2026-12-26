import json
import hashlib
import hmac
import os
from unittest import mock
from decimal import Decimal

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import AnonymousUser
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import User
from restaurants.models import (
    DiningTable,
    MenuCategory,
    MenuItem,
    Membership,
    Order,
    Payment,
    PaymentWebhookEvent,
    Restaurant,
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


class OrderingAndPaymentsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("owner@example.com", "Strong-password-72!")
        self.kitchen = User.objects.create_user("cook@example.com", "Strong-password-72!")
        self.waiter = User.objects.create_user("server@example.com", "Strong-password-72!")
        self.other_admin = User.objects.create_user("other-owner@example.com", "Strong-password-72!")
        self.restaurant = Restaurant.objects.create(name="North Cafe", tax_rate=Decimal("10.00"))
        self.other_restaurant = Restaurant.objects.create(name="South Cafe")
        for user, restaurant, role in (
            (self.admin, self.restaurant, Membership.Role.ADMIN),
            (self.kitchen, self.restaurant, Membership.Role.KITCHEN),
            (self.waiter, self.restaurant, Membership.Role.WAITER),
            (self.other_admin, self.other_restaurant, Membership.Role.ADMIN),
        ):
            Membership.objects.create(user=user, restaurant=restaurant, role=role)
        self.table = DiningTable.objects.create(restaurant=self.restaurant, name="Table 1")
        self.other_table = DiningTable.objects.create(
            restaurant=self.other_restaurant,
            name="Table 2",
        )
        self.second_table = DiningTable.objects.create(
            restaurant=self.restaurant,
            name="Table 3",
        )
        self.category = MenuCategory.objects.create(
            restaurant=self.restaurant,
            name="Mains",
        )
        self.item = MenuItem.objects.create(
            restaurant=self.restaurant,
            category=self.category,
            name="Dal",
            price=Decimal("100.00"),
        )
        self.other_category = MenuCategory.objects.create(
            restaurant=self.other_restaurant,
            name="Other mains",
        )
        self.other_item = MenuItem.objects.create(
            restaurant=self.other_restaurant,
            category=self.other_category,
            name="Other dish",
            price=Decimal("900.00"),
        )

    def _create_order(self, key="order-1"):
        return self.client.post(
            reverse("public-order-create"),
            data=json.dumps(
                {
                    "tableToken": str(self.table.public_token),
                    "items": [{"itemId": self.item.pk, "quantity": 2}],
                    "customerName": "Guest",
                }
            ),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    def test_public_qr_menu_and_order_price_snapshot_are_table_and_tenant_scoped(self):
        qr_response = self.client.get(
            reverse("table-qr-menu", args=[self.table.public_token])
        )
        self.assertEqual(qr_response.status_code, 200)
        self.assertEqual(qr_response.json()["table"]["name"], "Table 1")
        self.assertEqual(
            [item["name"] for item in qr_response.json()["categories"][0]["items"]],
            ["Dal"],
        )

        response = self._create_order()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["subtotal"], "200.00")
        self.assertEqual(response.json()["tax"], "20.00")
        self.assertEqual(response.json()["total"], "220.00")
        order = Order.objects.get()
        self.item.price = Decimal("500.00")
        self.item.save()
        order.refresh_from_db()
        self.assertEqual(order.items.get().unit_price, Decimal("100.00"))

        replay = self._create_order()
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["trackingToken"], response.json()["trackingToken"])
        self.assertEqual(Order.objects.count(), 1)

    def test_customer_panel_is_table_qr_destination_and_quotes_server_totals(self):
        panel_url = reverse("customer-order-panel", args=[self.table.public_token])
        panel_response = self.client.get(panel_url)
        self.assertEqual(panel_response.status_code, 200)
        self.assertContains(panel_response, "What sounds good?")

        self.client.force_login(self.admin)
        tables = self.client.get(
            reverse("restaurant-tables", args=[self.restaurant.pk])
        ).json()["tables"]
        self.assertEqual(
            tables[0]["qrUrl"],
            f"http://testserver{panel_url}",
        )

        self.client.logout()
        quote = self.client.post(
            reverse("public-order-quote"),
            data=json.dumps(
                {
                    "tableToken": str(self.table.public_token),
                    "items": [{"itemId": self.item.pk, "quantity": 2}],
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(quote.status_code, 200)
        self.assertEqual(quote.json()["subtotal"], "200.00")
        self.assertEqual(quote.json()["tax"], "20.00")
        self.assertEqual(quote.json()["total"], "220.00")
        self.assertEqual(Order.objects.count(), 0)

    def test_customer_panel_posts_quote_with_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        page = client.get(reverse("customer-order-panel", args=[self.table.public_token]))
        csrf_token = page.content.decode().split(
            'name="csrf-token" content="', 1
        )[1].split('"', 1)[0]
        response = client.post(
            reverse("public-order-quote"),
            data=json.dumps(
                {
                    "tableToken": str(self.table.public_token),
                    "items": [{"itemId": self.item.pk, "quantity": 1}],
                }
            ),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(response.status_code, 200)

    def test_public_order_rejects_cross_tenant_item_and_wrong_table_key_replay(self):
        cross_tenant = self.client.post(
            reverse("public-order-create"),
            data=json.dumps(
                {
                    "tableToken": str(self.table.public_token),
                    "items": [{"itemId": self.other_item.pk, "quantity": 1}],
                }
            ),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="order-2",
        )
        self.assertEqual(cross_tenant.status_code, 400)
        self._create_order("same-key")
        replay = self.client.post(
            reverse("public-order-create"),
            data=json.dumps(
                {
                    "tableToken": str(self.second_table.public_token),
                    "items": [{"itemId": self.item.pk, "quantity": 1}],
                }
            ),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="same-key",
        )
        self.assertEqual(replay.status_code, 409)
        self.assertEqual(Order.objects.count(), 1)

    def test_guest_tracking_and_staff_order_access_are_tenant_scoped(self):
        response = self._create_order()
        token = response.json()["trackingToken"]
        self.assertEqual(
            self.client.get(reverse("public-order-track", args=[token])).status_code,
            200,
        )
        self.assertContains(
            self.client.get(reverse("customer-order-tracking-page", args=[token])),
            "You're all set.",
        )
        self.client.force_login(self.other_admin)
        self.assertEqual(
            self.client.get(
                reverse("restaurant-orders", args=[self.restaurant.pk])
            ).status_code,
            404,
        )

    def test_menu_mutations_and_platform_controls_require_the_correct_role(self):
        menu_url = reverse("restaurant-menu", args=[self.restaurant.pk])
        self.client.force_login(self.kitchen)
        self.assertEqual(
            self.client.post(
                menu_url,
                data=json.dumps({"type": "category", "name": "Dessert"}),
                content_type="application/json",
            ).status_code,
            404,
        )
        self.client.force_login(self.other_admin)
        self.assertEqual(self.client.get(menu_url).status_code, 404)

        platform_url = reverse("platform-overview")
        self.assertEqual(self.client.get(platform_url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(platform_url).status_code, 403)
        superuser = User.objects.create_superuser(
            "platform@example.com",
            "Strong-password-72!",
        )
        self.client.force_login(superuser)
        self.assertEqual(self.client.get(platform_url).status_code, 200)

        update = self.client.patch(
            reverse("platform-restaurants"),
            data=json.dumps(
                {
                    "restaurantId": self.restaurant.pk,
                    "plan": "pro",
                    "status": "active",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.json()["plan"], "pro")

    def test_menu_admin_can_disable_item_and_public_menu_hides_it(self):
        self.client.force_login(self.admin)
        response = self.client.patch(
            reverse(
                "restaurant-menu-item",
                args=[self.restaurant.pk, self.item.pk],
            ),
            data=json.dumps({"available": False}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        public = self.client.get(
            reverse("table-qr-menu", args=[self.table.public_token])
        )
        self.assertEqual(public.json()["categories"][0]["items"], [])
        self.client.force_login(self.kitchen)
        staff_menu = self.client.get(
            reverse("restaurant-menu", args=[self.restaurant.pk])
        )
        self.assertFalse(staff_menu.json()["categories"][0]["items"][0]["available"])

    def test_staff_order_lifecycle_enforces_roles_and_transition_order(self):
        order_response = self._create_order()
        order_id = order_response.json()["id"]
        url = reverse(
            "restaurant-order-status",
            args=[self.restaurant.pk, order_id],
        )
        self.client.force_login(self.waiter)
        self.assertEqual(
            self.client.post(
                url,
                data=json.dumps({"status": Order.Status.ACCEPTED}),
                content_type="application/json",
            ).status_code,
            403,
        )
        self.client.force_login(self.kitchen)
        for status in (
            Order.Status.ACCEPTED,
            Order.Status.PREPARING,
            Order.Status.READY,
        ):
            response = self.client.post(
                url,
                data=json.dumps({"status": status}),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 200)
        self.client.force_login(self.waiter)
        served = self.client.post(
            url,
            data=json.dumps({"status": Order.Status.SERVED}),
            content_type="application/json",
        )
        self.assertEqual(served.status_code, 200)
        self.client.force_login(self.other_admin)
        self.assertEqual(self.client.post(url, data=json.dumps({"status": "cancelled"}), content_type="application/json").status_code, 404)

    @mock.patch.dict(
        os.environ,
        {
            "RAZORPAY_MODE": "test",
            "RAZORPAY_KEY_ID": "rzp_test_fixture",
            "RAZORPAY_KEY_SECRET": "checkout-secret",
        },
    )
    @mock.patch("restaurants.order_views.payment_gateway.fetch_payment")
    @mock.patch("restaurants.order_views.payment_gateway.verify_checkout_signature")
    @mock.patch("restaurants.order_views.payment_gateway.get_public_key_id", return_value="rzp_test_fixture")
    @mock.patch("restaurants.order_views.payment_gateway.create_order")
    def test_payment_retries_are_idempotent_and_only_captured_payment_is_paid(
        self,
        create_provider_order,
        get_key_id,
        verify_signature,
        fetch_payment,
    ):
        create_provider_order.return_value = {
            "id": "order_provider_1",
            "amount": 22000,
            "currency": "INR",
        }
        order = self._create_order().json()
        payment_url = reverse("payment-order-create", args=[order["trackingToken"]])
        first = self.client.post(payment_url)
        retry = self.client.post(payment_url)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(first.json(), retry.json())
        create_provider_order.assert_called_once()

        verify_signature.return_value = True
        fetch_payment.return_value = {
            "id": "pay_fixture",
            "order_id": "order_provider_1",
            "amount": 22000,
            "currency": "INR",
            "status": "authorized",
        }
        payload = {
            "trackingToken": order["trackingToken"],
            "paymentId": "pay_fixture",
            "signature": "valid-signature",
        }
        verify_url = reverse("payment-verify")
        not_captured = self.client.post(
            verify_url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(not_captured.status_code, 409)
        order_record = Order.objects.get(pk=order["id"])
        order_record.refresh_from_db()
        self.assertEqual(order_record.payment_status, Order.PaymentStatus.PENDING)

        fetch_payment.return_value["status"] = "captured"
        verified = self.client.post(
            verify_url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(verified.json()["paymentStatus"], Order.PaymentStatus.PAID)
        duplicate = self.client.post(
            verify_url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(duplicate.status_code, 200)
        order_record.refresh_from_db()
        self.assertEqual(order_record.payment_status, Order.PaymentStatus.PAID)
        get_key_id.assert_called()

    @mock.patch.dict(
        os.environ,
        {
            "RAZORPAY_MODE": "test",
            "RAZORPAY_KEY_ID": "",
            "RAZORPAY_KEY_SECRET": "",
        },
    )
    def test_missing_payment_credentials_fail_closed(self):
        order = self._create_order().json()
        response = self.client.post(
            reverse("payment-order-create", args=[order["trackingToken"]])
        )
        self.assertEqual(response.status_code, 503)
        self.assertFalse(Payment.objects.filter(order_id=order["id"]).exists())
        self.assertEqual(
            Order.objects.get(pk=order["id"]).payment_status,
            Order.PaymentStatus.UNPAID,
        )

    @mock.patch.dict(
        os.environ,
        {
            "RAZORPAY_MODE": "test",
            "RAZORPAY_KEY_ID": "rzp_test_fixture",
            "RAZORPAY_KEY_SECRET": "checkout-secret",
            "RAZORPAY_WEBHOOK_SECRET": "webhook-secret",
        },
    )
    def test_webhook_signature_and_event_idempotency_guard_payment_capture(self):
        order_response = self._create_order()
        order = Order.objects.get(pk=order_response.json()["id"])
        Payment.objects.create(
            order=order,
            provider_order_id="order_provider_webhook",
            amount=22000,
            status=Payment.Status.PENDING,
        )
        raw_body = json.dumps(
            {
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_webhook",
                            "order_id": "order_provider_webhook",
                            "amount": 22000,
                            "currency": "INR",
                            "status": "captured",
                        }
                    }
                },
            },
            separators=(",", ":"),
        ).encode()
        signature = hmac.new(
            b"webhook-secret",
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        url = reverse("razorpay-webhook")
        headers = {
            "HTTP_X_RAZORPAY_SIGNATURE": signature,
            "HTTP_X_RAZORPAY_EVENT_ID": "evt_fixture_1",
        }
        invalid = self.client.post(
            url,
            data=raw_body,
            content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE="invalid",
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(PaymentWebhookEvent.objects.count(), 0)
        first = self.client.post(
            url,
            data=raw_body,
            content_type="application/json",
            **headers,
        )
        duplicate = self.client.post(
            url,
            data=raw_body,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(duplicate.json()["duplicate"], True)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(PaymentWebhookEvent.objects.count(), 1)


class LiveOrderStreamTests(TransactionTestCase):
    def test_staff_session_receives_order_event_and_other_tenant_is_rejected(self):
        from config.asgi import application

        kitchen = User.objects.create_user("stream-kitchen@example.com", "Strong-password-72!")
        restaurant = Restaurant.objects.create(name="Stream Cafe")
        Membership.objects.create(
            user=kitchen,
            restaurant=restaurant,
            role=Membership.Role.KITCHEN,
        )
        table = DiningTable.objects.create(restaurant=restaurant, name="A1")
        category = MenuCategory.objects.create(restaurant=restaurant, name="Lunch")
        item = MenuItem.objects.create(
            restaurant=restaurant,
            category=category,
            name="Soup",
            price=Decimal("10.00"),
        )
        self.client.force_login(kitchen)
        cookie = self.client.cookies["sessionid"].value
        communicator = WebsocketCommunicator(
            application,
            f"/ws/restaurants/{restaurant.pk}/orders/",
            headers=[(b"cookie", f"sessionid={cookie}".encode())],
        )

        async def exercise_connections():
            connected, _ = await communicator.connect()
            if not connected:
                return connected, None, None
            response = await database_sync_to_async(self.client.post)(
                reverse("public-order-create"),
                data=json.dumps(
                    {
                        "tableToken": str(table.public_token),
                        "items": [{"itemId": item.pk, "quantity": 1}],
                    }
                ),
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY="stream-order",
            )
            event = await communicator.receive_json_from(timeout=1)
            await communicator.disconnect()
            return connected, response, event

        connected, response, event = async_to_sync(
            exercise_connections
        )()
        self.assertTrue(connected)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(event["event"], "created")
        self.assertEqual(event["order"]["id"], response.json()["id"])

        nonmember = User.objects.create_user(
            "not-a-member@example.com",
            "Strong-password-72!",
        )
        self.client.force_login(nonmember)
        other_cookie = self.client.cookies["sessionid"].value
        rejected = WebsocketCommunicator(
            application,
            f"/ws/restaurants/{restaurant.pk}/orders/",
            headers=[(b"cookie", f"sessionid={other_cookie}".encode())],
        )
        accepted, close_code = async_to_sync(rejected.connect)()
        self.assertFalse(accepted)
        self.assertEqual(close_code, 4403)
