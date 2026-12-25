import json

from django.test import Client, TestCase
from django.urls import reverse

from accounts.forms import AdminUserCreationForm
from accounts.models import User
from restaurants.models import Membership, Restaurant


class SessionAuthenticationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("owner@example.com", "Strong-password-72!")
        self.restaurant = Restaurant.objects.create(name="North Cafe")
        Membership.objects.create(
            user=self.user,
            restaurant=self.restaurant,
            role=Membership.Role.ADMIN,
        )

    def test_login_uses_normalized_email_and_me_lists_only_memberships(self):
        response = self.client.post(
            reverse("login"),
            data=json.dumps({"email": "OWNER@EXAMPLE.COM", "password": "Strong-password-72!"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["email"], self.user.email)

        response = self.client.get(reverse("me"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["restaurants"],
            [{"id": self.restaurant.pk, "name": self.restaurant.name, "role": "admin"}],
        )

    def test_invalid_credentials_and_unauthenticated_me_are_rejected(self):
        response = self.client.post(
            reverse("login"),
            data=json.dumps({"email": self.user.email, "password": "incorrect"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": "Invalid email or password."})
        self.assertEqual(self.client.get(reverse("me")).status_code, 401)

    def test_logout_ends_the_authenticated_session(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse("logout"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(reverse("me")).status_code, 401)

    def test_login_requires_a_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        credentials = json.dumps(
            {"email": self.user.email, "password": "Strong-password-72!"}
        )

        rejected = client.post(
            reverse("login"),
            data=credentials,
            content_type="application/json",
        )
        self.assertEqual(rejected.status_code, 403)

        csrf = client.get(reverse("csrf-token")).json()["csrfToken"]
        accepted = client.post(
            reverse("login"),
            data=credentials,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(accepted.status_code, 200)


class UserManagerTests(TestCase):
    def test_user_emails_are_normalized(self):
        user = User.objects.create_user("  STAFF@Example.COM  ", "Strong-password-72!")

        self.assertEqual(user.email, "staff@example.com")
        self.assertTrue(user.check_password("Strong-password-72!"))
        self.assertFalse(user.is_staff)

    def test_admin_creation_form_provisions_normalized_user(self):
        form = AdminUserCreationForm(
            data={
                "email": "NEWSTAFF@EXAMPLE.COM",
                "password1": "Strong-password-72!",
                "password2": "Strong-password-72!",
            }
        )

        self.assertTrue(form.is_valid(), form.errors)
        user = form.save()
        self.assertEqual(user.email, "newstaff@example.com")
        self.assertFalse(user.is_staff)
