from django.db import transaction
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_http_methods
from decimal import Decimal, InvalidOperation

from accounts.models import User
from config.api import read_json_object
from restaurants.models import (
    Membership,
    MenuCategory,
    MenuItem,
    Restaurant,
    RestaurantTable,
)


def _unauthorized():
    return JsonResponse({"detail": "Authentication required."}, status=401)


def _restaurant_for_member(user, restaurant_id):
    if not user.is_authenticated:
        return None
    return Restaurant.objects.for_user(user).filter(pk=restaurant_id).first()


def _admin_membership(user, restaurant_id):
    if not user.is_authenticated:
        return None
    return Membership.objects.filter(
        restaurant_id=restaurant_id,
        user=user,
        role=Membership.Role.ADMIN,
    ).select_related("restaurant").first()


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


@require_http_methods(["GET", "POST"])
def category_list_create(request, restaurant_id):
    if not request.user.is_authenticated:
        return _unauthorized()
    restaurant = _restaurant_for_member(request.user, restaurant_id)
    if restaurant is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)

    if request.method == "GET":
        categories = restaurant.menu_categories.all()
        return JsonResponse(
            {
                "categories": [
                    {
                        "id": category.pk,
                        "name": category.name,
                        "displayOrder": category.display_order,
                        "isActive": category.is_active,
                    }
                    for category in categories
                ]
            }
        )

    membership = _admin_membership(request.user, restaurant_id)
    if membership is None:
        return JsonResponse({"detail": "Restaurant admin role required."}, status=403)
    payload = read_json_object(request) or {}
    name = payload.get("name")
    display_order = payload.get("displayOrder", 0)
    is_active = payload.get("isActive", True)
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        return JsonResponse({"detail": "A category name of 1 to 100 characters is required."}, status=400)
    if isinstance(display_order, bool) or not isinstance(display_order, int) or display_order < 0:
        return JsonResponse({"detail": "displayOrder must be a non-negative integer."}, status=400)
    if not isinstance(is_active, bool):
        return JsonResponse({"detail": "isActive must be a boolean."}, status=400)
    try:
        with transaction.atomic():
            category = MenuCategory.objects.create(
                restaurant=restaurant,
                name=name.strip(),
                display_order=display_order,
                is_active=is_active,
            )
    except IntegrityError:
        return JsonResponse({"detail": "A category with this name already exists."}, status=409)
    return JsonResponse(
        {
            "id": category.pk,
            "name": category.name,
            "displayOrder": category.display_order,
            "isActive": category.is_active,
        },
        status=201,
    )


@require_http_methods(["GET", "PATCH", "PUT", "DELETE"])
def category_detail(request, restaurant_id, category_id):
    if not request.user.is_authenticated:
        return _unauthorized()
    restaurant = _restaurant_for_member(request.user, restaurant_id)
    if restaurant is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)
    category = get_object_or_404(MenuCategory, pk=category_id, restaurant=restaurant)
    if request.method == "GET":
        return JsonResponse(
            {
                "id": category.pk,
                "name": category.name,
                "displayOrder": category.display_order,
                "isActive": category.is_active,
            }
        )

    if _admin_membership(request.user, restaurant_id) is None:
        return JsonResponse({"detail": "Restaurant admin role required."}, status=403)
    if request.method == "DELETE":
        if category.items.exists():
            return JsonResponse(
                {"detail": "Category cannot be deleted while it contains menu items."},
                status=409,
            )
        category.delete()
        return JsonResponse({"detail": "Category deleted."})

    payload = read_json_object(request) or {}
    if "name" in payload:
        name = payload["name"]
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            return JsonResponse({"detail": "A category name of 1 to 100 characters is required."}, status=400)
        category.name = name.strip()
    if "displayOrder" in payload:
        display_order = payload["displayOrder"]
        if isinstance(display_order, bool) or not isinstance(display_order, int) or display_order < 0:
            return JsonResponse({"detail": "displayOrder must be a non-negative integer."}, status=400)
        category.display_order = display_order
    if "isActive" in payload:
        if not isinstance(payload["isActive"], bool):
            return JsonResponse({"detail": "isActive must be a boolean."}, status=400)
        category.is_active = payload["isActive"]
    try:
        with transaction.atomic():
            category.full_clean()
            category.save()
    except (ValidationError, IntegrityError):
        return JsonResponse({"detail": "Invalid category or duplicate name."}, status=400)
    return JsonResponse(
        {"id": category.pk, "name": category.name, "displayOrder": category.display_order, "isActive": category.is_active}
    )


@require_http_methods(["GET", "POST"])
def item_list_create(request, restaurant_id):
    if not request.user.is_authenticated:
        return _unauthorized()
    restaurant = _restaurant_for_member(request.user, restaurant_id)
    if restaurant is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)
    if request.method == "GET":
        items = restaurant.menu_items.select_related("category").all()
        return JsonResponse(
            {
                "items": [
                    {
                        "id": item.pk,
                        "categoryId": item.category_id,
                        "name": item.name,
                        "description": item.description,
                        "price": str(item.price),
                        "isAvailable": item.is_available,
                    }
                    for item in items
                ]
            }
        )
    if _admin_membership(request.user, restaurant_id) is None:
        return JsonResponse({"detail": "Restaurant admin role required."}, status=403)
    payload = read_json_object(request) or {}
    name = payload.get("name")
    category_id = payload.get("categoryId")
    description = payload.get("description", "")
    price = payload.get("price")
    is_available = payload.get("isAvailable", True)
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 150:
        return JsonResponse({"detail": "An item name of 1 to 150 characters is required."}, status=400)
    if not isinstance(description, str) or len(description) > 5000:
        return JsonResponse({"detail": "description must be a string of at most 5000 characters."}, status=400)
    if not isinstance(category_id, int):
        return JsonResponse({"detail": "A valid categoryId is required."}, status=400)
    category = get_object_or_404(MenuCategory, pk=category_id, restaurant=restaurant)
    if isinstance(price, bool) or not isinstance(price, (int, float, str)):
        return JsonResponse({"detail": "A valid price is required."}, status=400)
    try:
        decimal_price = Decimal(str(price))
        if decimal_price < 0 or decimal_price.as_tuple().exponent < -2:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        return JsonResponse({"detail": "Price must be a non-negative amount with at most 2 decimal places."}, status=400)
    if not isinstance(is_available, bool):
        return JsonResponse({"detail": "isAvailable must be a boolean."}, status=400)
    try:
        with transaction.atomic():
            item = MenuItem(
                restaurant=restaurant,
                category=category,
                name=name.strip(),
                description=description,
                price=decimal_price,
                is_available=is_available,
            )
            item.full_clean()
            item.save()
    except (ValidationError, IntegrityError):
        return JsonResponse({"detail": "Invalid item or duplicate name in this category."}, status=400)
    return JsonResponse(
        {
            "id": item.pk,
            "categoryId": item.category_id,
            "name": item.name,
            "description": item.description,
            "price": str(item.price),
            "isAvailable": item.is_available,
        },
        status=201,
    )


@require_http_methods(["GET", "PATCH", "PUT", "DELETE"])
def item_detail(request, restaurant_id, item_id):
    if not request.user.is_authenticated:
        return _unauthorized()
    restaurant = _restaurant_for_member(request.user, restaurant_id)
    if restaurant is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)
    item = get_object_or_404(MenuItem.objects.select_related("category"), pk=item_id, restaurant=restaurant)
    if request.method == "GET":
        return JsonResponse(
            {
                "id": item.pk,
                "categoryId": item.category_id,
                "name": item.name,
                "description": item.description,
                "price": str(item.price),
                "isAvailable": item.is_available,
            }
        )
    if _admin_membership(request.user, restaurant_id) is None:
        return JsonResponse({"detail": "Restaurant admin role required."}, status=403)
    if request.method == "DELETE":
        item.delete()
        return JsonResponse({"detail": "Menu item deleted."})
    payload = read_json_object(request) or {}
    if "name" in payload:
        if not isinstance(payload["name"], str) or not payload["name"].strip() or len(payload["name"].strip()) > 150:
            return JsonResponse({"detail": "An item name of 1 to 150 characters is required."}, status=400)
        item.name = payload["name"].strip()
    if "categoryId" in payload:
        if not isinstance(payload["categoryId"], int):
            return JsonResponse({"detail": "A valid categoryId is required."}, status=400)
        item.category = get_object_or_404(MenuCategory, pk=payload["categoryId"], restaurant=restaurant)
    if "description" in payload:
        if not isinstance(payload["description"], str) or len(payload["description"]) > 5000:
            return JsonResponse({"detail": "description must be a string of at most 5000 characters."}, status=400)
        item.description = payload["description"]
    if "price" in payload:
        price = payload["price"]
        if isinstance(price, bool) or not isinstance(price, (int, float, str)):
            return JsonResponse({"detail": "A valid price is required."}, status=400)
        try:
            decimal_price = Decimal(str(price))
            if decimal_price < 0 or decimal_price.as_tuple().exponent < -2:
                raise InvalidOperation
            item.price = decimal_price
        except (InvalidOperation, ValueError):
            return JsonResponse({"detail": "Price must be a non-negative amount with at most 2 decimal places."}, status=400)
    if "isAvailable" in payload:
        if not isinstance(payload["isAvailable"], bool):
            return JsonResponse({"detail": "isAvailable must be a boolean."}, status=400)
        item.is_available = payload["isAvailable"]
    try:
        with transaction.atomic():
            item.full_clean()
            item.save()
    except (ValidationError, IntegrityError):
        return JsonResponse({"detail": "Invalid item or duplicate name in this category."}, status=400)
    return JsonResponse(
        {
            "id": item.pk,
            "categoryId": item.category_id,
            "name": item.name,
            "description": item.description,
            "price": str(item.price),
            "isAvailable": item.is_available,
        }
    )


@require_http_methods(["GET", "POST"])
def table_list_create(request, restaurant_id):
    if not request.user.is_authenticated:
        return _unauthorized()
    restaurant = _restaurant_for_member(request.user, restaurant_id)
    if restaurant is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)
    if request.method == "GET":
        return JsonResponse(
            {
                "tables": [
                    {"id": table.pk, "name": table.name, "identifier": str(table.identifier), "qrPath": table.qr_path}
                    for table in restaurant.tables.all()
                ]
            }
        )
    if _admin_membership(request.user, restaurant_id) is None:
        return JsonResponse({"detail": "Restaurant admin role required."}, status=403)
    payload = read_json_object(request) or {}
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        return JsonResponse({"detail": "A table name of 1 to 100 characters is required."}, status=400)
    try:
        with transaction.atomic():
            table = RestaurantTable(restaurant=restaurant, name=name.strip())
            table.full_clean()
            table.save()
    except (ValidationError, IntegrityError):
        return JsonResponse({"detail": "Invalid table or duplicate table name."}, status=400)
    return JsonResponse(
        {"id": table.pk, "name": table.name, "identifier": str(table.identifier), "qrPath": table.qr_path},
        status=201,
    )


@require_http_methods(["GET", "PATCH", "PUT", "DELETE"])
def table_detail(request, restaurant_id, table_id):
    if not request.user.is_authenticated:
        return _unauthorized()
    restaurant = _restaurant_for_member(request.user, restaurant_id)
    if restaurant is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)
    table = get_object_or_404(RestaurantTable, pk=table_id, restaurant=restaurant)
    if request.method == "GET":
        return JsonResponse(
            {"id": table.pk, "name": table.name, "identifier": str(table.identifier), "qrPath": table.qr_path}
        )
    if _admin_membership(request.user, restaurant_id) is None:
        return JsonResponse({"detail": "Restaurant admin role required."}, status=403)
    if request.method == "DELETE":
        table.delete()
        return JsonResponse({"detail": "Table deleted."})
    payload = read_json_object(request) or {}
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        return JsonResponse({"detail": "A table name of 1 to 100 characters is required."}, status=400)
    table.name = name.strip()
    try:
        with transaction.atomic():
            table.full_clean()
            table.save()
    except (ValidationError, IntegrityError):
        return JsonResponse({"detail": "Invalid table or duplicate table name."}, status=400)
    return JsonResponse(
        {"id": table.pk, "name": table.name, "identifier": str(table.identifier), "qrPath": table.qr_path}
    )


@require_GET
def table_qr(request, restaurant_id, table_id):
    if not request.user.is_authenticated:
        return _unauthorized()
    restaurant = _restaurant_for_member(request.user, restaurant_id)
    if restaurant is None:
        return JsonResponse({"detail": "Restaurant not found."}, status=404)
    if _admin_membership(request.user, restaurant_id) is None:
        return JsonResponse({"detail": "Restaurant admin role required."}, status=403)
    table = get_object_or_404(RestaurantTable, pk=table_id, restaurant=restaurant)
    png, payload = table.generate_qr(request.build_absolute_uri("/"))
    return HttpResponse(png, content_type="image/png", headers={"Content-Disposition": f'inline; filename="table-{table.pk}.png"'})


@require_GET
def public_table_menu(request, restaurant_id, identifier):
    restaurant = get_object_or_404(Restaurant, pk=restaurant_id)
    table = get_object_or_404(RestaurantTable, restaurant=restaurant, identifier=identifier)
    categories = []
    for category in restaurant.menu_categories.filter(is_active=True).order_by("display_order", "name"):
        items = [
            {
                "id": item.pk,
                "name": item.name,
                "description": item.description,
                "price": str(item.price),
            }
            for item in category.items.filter(is_available=True).order_by("name")
        ]
        if items:
            categories.append(
                {"id": category.pk, "name": category.name, "items": items}
            )
    return JsonResponse(
        {
            "restaurant": {"id": restaurant.pk, "name": restaurant.name},
            "table": {"id": table.pk, "name": table.name, "identifier": str(table.identifier)},
            "categories": categories,
        }
    )
