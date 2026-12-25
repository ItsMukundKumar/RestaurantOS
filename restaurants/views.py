from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_http_methods

from accounts.models import User
from config.api import read_json_object
from restaurants.models import Membership, Restaurant, Subscription


def _unauthorized():
    return JsonResponse({"detail": "Authentication required."}, status=401)


@require_http_methods(["GET", "POST"])
def restaurant_list_create(request):
    if not request.user.is_authenticated:
        return _unauthorized()

    if request.method == "GET":
        restaurants = Restaurant.objects.for_user(request.user).order_by("name")
        return JsonResponse(
            {"restaurants": [{"id": item.pk, "name": item.name} for item in restaurants]}
        )

    payload = read_json_object(request)
    name = payload.get("name") if payload else None
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 150:
        return JsonResponse(
            {"detail": "A restaurant name of 1 to 150 characters is required."},
            status=400,
        )

    with transaction.atomic():
        restaurant = Restaurant.objects.create(name=name.strip())
        Membership.objects.create(
            restaurant=restaurant,
            user=request.user,
            role=Membership.Role.ADMIN,
        )
        Subscription.objects.create(restaurant=restaurant)

    return JsonResponse(
        {"id": restaurant.pk, "name": restaurant.name, "role": Membership.Role.ADMIN},
        status=201,
    )


@require_GET
def restaurant_detail(request, restaurant_id):
    if not request.user.is_authenticated:
        return _unauthorized()

    restaurant = get_object_or_404(
        Restaurant.objects.for_user(request.user),
        pk=restaurant_id,
    )
    return JsonResponse({"id": restaurant.pk, "name": restaurant.name})


@require_http_methods(["GET", "POST"])
def restaurant_members(request, restaurant_id):
    if not request.user.is_authenticated:
        return _unauthorized()

    admin_membership = Membership.objects.select_related("restaurant").filter(
        restaurant_id=restaurant_id,
        user=request.user,
        role=Membership.Role.ADMIN,
    ).first()
    if admin_membership is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)

    if request.method == "GET":
        members = admin_membership.restaurant.memberships.select_related("user")
        return JsonResponse(
            {
                "members": [
                    {
                        "userId": member.user_id,
                        "email": member.user.email,
                        "role": member.role,
                    }
                    for member in members
                ]
            }
        )

    payload = read_json_object(request)
    email = payload.get("email") if payload else None
    role = payload.get("role") if payload else None
    if not isinstance(email, str) or not email.strip() or role not in Membership.Role.values:
        return JsonResponse(
            {"detail": "A user email and valid restaurant role are required."},
            status=400,
        )

    user = get_object_or_404(User, email=email.strip().lower())
    membership, created = Membership.objects.update_or_create(
        restaurant=admin_membership.restaurant,
        user=user,
        defaults={"role": role},
    )
    return JsonResponse(
        {
            "userId": membership.user_id,
            "email": membership.user.email,
            "role": membership.role,
        },
        status=201 if created else 200,
    )
