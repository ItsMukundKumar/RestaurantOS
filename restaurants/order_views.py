import hashlib
import json
import logging
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from config.api import read_json_object
from restaurants.models import (
    DiningTable,
    MenuCategory,
    MenuItem,
    Membership,
    Order,
    OrderItem,
    Payment,
    PaymentWebhookEvent,
    Restaurant,
    Subscription,
)
from restaurants import payment_gateway

logger = logging.getLogger(__name__)
CENT = Decimal("0.01")


def _error(detail, status):
    return JsonResponse({"detail": detail}, status=status)


class WebhookRejected(Exception):
    def __init__(self, response):
        self.response = response


def superuser_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _error("Authentication required.", 401)
        if not request.user.is_superuser:
            return _error("Platform administrator access required.", 403)
        return view(request, *args, **kwargs)

    return wrapped


def _membership(request, restaurant_id, roles=None):
    if not request.user.is_authenticated:
        return None
    memberships = Membership.objects.filter(
        restaurant_id=restaurant_id,
        user=request.user,
    )
    if roles:
        memberships = memberships.filter(role__in=roles)
    return memberships.select_related("restaurant").first()


def _notify_order(order, event_type):
    try:
        async_to_sync(get_channel_layer().group_send)(
            f"restaurant_orders_{order.restaurant_id}",
            {
                "type": "order.update",
                "event": event_type,
                "order": {
                    "id": order.pk,
                    "status": order.status,
                    "paymentStatus": order.payment_status,
                    "table": order.table.name,
                    "updatedAt": order.updated_at.isoformat(),
                },
            },
        )
    except Exception:
        logger.exception("Could not publish order %s update to the channel layer.", order.pk)


def _order_json(order, include_customer=False):
    result = {
        "id": order.pk,
        "trackingToken": str(order.tracking_token),
        "table": {"id": order.table_id, "name": order.table.name},
        "status": order.status,
        "paymentStatus": order.payment_status,
        "subtotal": str(order.subtotal),
        "tax": str(order.tax),
        "total": str(order.total),
        "currency": order.currency,
        "items": [
            {
                "name": item.item_name,
                "quantity": item.quantity,
                "unitPrice": str(item.unit_price),
                "lineTotal": str(item.unit_price * item.quantity),
            }
            for item in order.items.all()
        ],
        "createdAt": order.created_at.isoformat(),
        "updatedAt": order.updated_at.isoformat(),
    }
    if include_customer:
        result["customerName"] = order.customer_name
        result["customerPhone"] = order.customer_phone
    return result


def _menu_json(restaurant, include_unavailable=False):
    categories = MenuCategory.objects.filter(
        restaurant=restaurant,
        is_active=True,
    ).prefetch_related("items")
    return {
        "restaurant": {"id": restaurant.pk, "name": restaurant.name},
        "taxRate": str(restaurant.tax_rate),
        "categories": [
            {
                "id": category.pk,
                "name": category.name,
                "items": [
                    {
                        "id": item.pk,
                        "name": item.name,
                        "description": item.description,
                        "price": str(item.price),
                        "available": item.is_available,
                    }
                    for item in (
                        category.items.all()
                        if include_unavailable
                        else category.items.filter(is_available=True)
                    )
                ],
            }
            for category in categories
        ],
    }


@require_GET
def table_qr_menu(request, public_token):
    table = get_object_or_404(
        DiningTable.objects.select_related("restaurant"),
        public_token=public_token,
        is_active=True,
    )
    response = _menu_json(table.restaurant)
    response["table"] = {"name": table.name, "token": str(table.public_token)}
    return JsonResponse(response)


@require_GET
def customer_order_panel(request, public_token):
    table = get_object_or_404(
        DiningTable.objects.filter(
            public_token=public_token,
            is_active=True,
            restaurant__memberships__isnull=False,
        ).distinct(),
    )
    return render(
        request,
        "restaurants/customer_order_panel.html",
        {"table_token": str(table.public_token), "tracking_token": ""},
    )


@require_GET
def customer_order_tracking_page(request, tracking_token):
    order = get_object_or_404(
        Order.objects.select_related("table"),
        tracking_token=tracking_token,
    )
    return render(
        request,
        "restaurants/customer_order_panel.html",
        {
            "table_token": str(order.table.public_token),
            "tracking_token": str(order.tracking_token),
        },
    )


@require_http_methods(["GET", "POST"])
def manage_menu(request, restaurant_id):
    membership = _membership(request, restaurant_id)
    if membership is None:
        return _error("Restaurant not found.", 404)

    if request.method == "GET":
        return JsonResponse(_menu_json(membership.restaurant, include_unavailable=True))

    if membership.role != Membership.Role.ADMIN and not request.user.is_superuser:
        return _error("Restaurant not found.", 404)
    payload = read_json_object(request)
    if not payload:
        return _error("A JSON menu object is required.", 400)
    kind = payload.get("type")
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        return _error("A non-empty name is required.", 400)

    if kind == "category":
        if MenuCategory.objects.filter(
            restaurant=membership.restaurant,
            name=name.strip()[:100],
        ).exists():
            return _error("A category with this name already exists.", 409)
        category = MenuCategory.objects.create(
            restaurant=membership.restaurant,
            name=name.strip()[:100],
        )
        return JsonResponse(
            {"id": category.pk, "name": category.name, "type": "category"},
            status=201,
        )
    if kind != "item":
        return _error("Menu type must be category or item.", 400)

    category_id = payload.get("categoryId")
    try:
        category_id = int(category_id)
        price = Decimal(str(payload.get("price"))).quantize(CENT)
    except (TypeError, ValueError, InvalidOperation):
        return _error("A valid categoryId and non-negative price are required.", 400)
    if not price.is_finite() or price < 0 or price > Decimal("99999999.99"):
        return _error("A valid categoryId and non-negative price are required.", 400)
    category = get_object_or_404(
        MenuCategory,
        pk=category_id,
        restaurant=membership.restaurant,
        is_active=True,
    )
    description = payload.get("description", "")
    if not isinstance(description, str):
        return _error("Description must be text.", 400)
    item = MenuItem.objects.create(
        restaurant=membership.restaurant,
        category=category,
        name=name.strip()[:150],
        description=description[:500],
        price=price,
    )
    return JsonResponse(
        {
            "id": item.pk,
            "categoryId": category.pk,
            "name": item.name,
            "description": item.description,
            "price": str(item.price),
            "available": item.is_available,
        },
        status=201,
    )


@require_http_methods(["PATCH"])
def manage_menu_item(request, restaurant_id, item_id):
    membership = _membership(request, restaurant_id, roles=[Membership.Role.ADMIN])
    if membership is None and not request.user.is_superuser:
        return _error("Restaurant not found.", 404)
    restaurant = membership.restaurant if membership else get_object_or_404(Restaurant, pk=restaurant_id)
    item = get_object_or_404(MenuItem, pk=item_id, restaurant=restaurant)
    payload = read_json_object(request)
    if not payload:
        return _error("A JSON menu item object is required.", 400)
    if "name" in payload:
        if not isinstance(payload["name"], str) or not payload["name"].strip():
            return _error("Name must be non-empty text.", 400)
        item.name = payload["name"].strip()[:150]
    if "description" in payload:
        if not isinstance(payload["description"], str):
            return _error("Description must be text.", 400)
        item.description = payload["description"][:500]
    if "available" in payload:
        if not isinstance(payload["available"], bool):
            return _error("Available must be a boolean.", 400)
        item.is_available = payload["available"]
    if "price" in payload:
        try:
            item.price = Decimal(str(payload["price"])).quantize(CENT)
        except (ValueError, InvalidOperation):
            return _error("Price must be a non-negative number.", 400)
        if (
            not item.price.is_finite()
            or item.price < 0
            or item.price > Decimal("99999999.99")
        ):
            return _error("Price must be a non-negative number.", 400)
    item.save()
    return JsonResponse(
        {
            "id": item.pk,
            "categoryId": item.category_id,
            "name": item.name,
            "description": item.description,
            "price": str(item.price),
            "available": item.is_available,
        }
    )


@require_http_methods(["GET", "POST"])
def manage_tables(request, restaurant_id):
    membership = _membership(request, restaurant_id)
    if membership is None:
        return _error("Restaurant not found.", 404)
    if request.method == "GET":
        tables = DiningTable.objects.filter(restaurant=membership.restaurant)
        return JsonResponse(
            {
                "tables": [
                    {
                        "id": table.pk,
                        "name": table.name,
                        "active": table.is_active,
                        "qrUrl": request.build_absolute_uri(
                            reverse("customer-order-panel", args=[table.public_token])
                        ),
                    }
                    for table in tables
                ]
            }
        )
    if membership.role != Membership.Role.ADMIN and not request.user.is_superuser:
        return _error("Restaurant not found.", 404)
    payload = read_json_object(request)
    name = payload.get("name") if payload else None
    if not isinstance(name, str) or not name.strip():
        return _error("A table name is required.", 400)
    if DiningTable.objects.filter(
        restaurant=membership.restaurant,
        name=name.strip()[:80],
    ).exists():
        return _error("A table with this name already exists.", 409)
    table = DiningTable.objects.create(
        restaurant=membership.restaurant,
        name=name.strip()[:80],
    )
    return JsonResponse(
        {
            "id": table.pk,
            "name": table.name,
            "active": table.is_active,
            "qrUrl": request.build_absolute_uri(
                reverse("customer-order-panel", args=[table.public_token])
            ),
        },
        status=201,
    )


@require_http_methods(["PATCH"])
def manage_table(request, restaurant_id, table_id):
    membership = _membership(request, restaurant_id, roles=[Membership.Role.ADMIN])
    if membership is None and not request.user.is_superuser:
        return _error("Restaurant not found.", 404)
    restaurant = membership.restaurant if membership else get_object_or_404(Restaurant, pk=restaurant_id)
    table = get_object_or_404(DiningTable, pk=table_id, restaurant=restaurant)
    payload = read_json_object(request)
    if not payload:
        return _error("A JSON table object is required.", 400)
    if "name" in payload:
        if not isinstance(payload["name"], str) or not payload["name"].strip():
            return _error("Name must be non-empty text.", 400)
        if DiningTable.objects.filter(
            restaurant=restaurant,
            name=payload["name"].strip()[:80],
        ).exclude(pk=table.pk).exists():
            return _error("A table with this name already exists.", 409)
        table.name = payload["name"].strip()[:80]
    if "active" in payload:
        if not isinstance(payload["active"], bool):
            return _error("Active must be a boolean.", 400)
        table.is_active = payload["active"]
    table.save()
    return JsonResponse({"id": table.pk, "name": table.name, "active": table.is_active})


@require_http_methods(["PATCH"])
def update_restaurant_settings(request, restaurant_id):
    membership = _membership(request, restaurant_id, roles=[Membership.Role.ADMIN])
    if membership is None and not request.user.is_superuser:
        return _error("Restaurant not found.", 404)
    restaurant = membership.restaurant if membership else get_object_or_404(Restaurant, pk=restaurant_id)
    payload = read_json_object(request)
    if not payload or "taxRate" not in payload:
        return _error("A taxRate percentage is required.", 400)
    try:
        tax_rate = Decimal(str(payload["taxRate"])).quantize(CENT)
    except (ValueError, InvalidOperation):
        return _error("Tax rate must be between 0 and 100.", 400)
    if not tax_rate.is_finite() or tax_rate < 0 or tax_rate > 100:
        return _error("Tax rate must be between 0 and 100.", 400)
    restaurant.tax_rate = tax_rate
    restaurant.save(update_fields=("tax_rate",))
    return JsonResponse({"taxRate": str(restaurant.tax_rate)})


def _prepare_order(table, payload):
    items = payload.get("items")
    if not isinstance(items, list) or not items or len(items) > 30:
        return None, _error("Provide between 1 and 30 order items.", 400)
    quantities = {}
    for line in items:
        if not isinstance(line, dict):
            return None, _error("Each order item must contain itemId and quantity.", 400)
        item_id, quantity = line.get("itemId"), line.get("quantity")
        if (
            isinstance(item_id, bool)
            or not isinstance(item_id, int)
            or isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or not 1 <= quantity <= 50
        ):
            return None, _error("Each item needs a valid itemId and quantity from 1 to 50.", 400)
        quantities[item_id] = quantities.get(item_id, 0) + quantity
        if quantities[item_id] > 50:
            return None, _error("An item quantity cannot exceed 50.", 400)

    menu_items = list(
        MenuItem.objects.filter(
            restaurant=table.restaurant,
            category__is_active=True,
            is_available=True,
            pk__in=quantities,
        ).select_related("category")
    )
    if len(menu_items) != len(quantities):
        return None, _error("One or more menu items are unavailable.", 400)
    customer_name = payload.get("customerName", "")
    customer_phone = payload.get("customerPhone", "")
    if not isinstance(customer_name, str) or not isinstance(customer_phone, str):
        return None, _error("Customer name and phone must be text.", 400)
    if len(customer_name) > 120 or len(customer_phone) > 30:
        return None, _error("Customer details are too long.", 400)

    subtotal = sum(
        (menu_item.price * quantities[menu_item.pk] for menu_item in menu_items),
        Decimal("0.00"),
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    tax = (subtotal * table.restaurant.tax_rate / Decimal("100")).quantize(
        CENT,
        rounding=ROUND_HALF_UP,
    )
    total = subtotal + tax
    if total > Decimal("99999999.99"):
        return None, _error("Order total exceeds the supported amount.", 400)
    return {
        "quantities": quantities,
        "menu_items": menu_items,
        "customer_name": customer_name.strip(),
        "customer_phone": customer_phone.strip(),
        "subtotal": subtotal,
        "tax": tax,
        "total": total,
    }, None


@require_POST
def quote_public_order(request):
    payload = read_json_object(request)
    if not payload:
        return _error("A JSON order quote is required.", 400)
    table_token = payload.get("tableToken")
    if not isinstance(table_token, str):
        return _error("A valid tableToken is required.", 400)
    table = DiningTable.objects.select_related("restaurant").filter(
        public_token=table_token,
        is_active=True,
        restaurant__memberships__isnull=False,
    ).first()
    if table is None:
        return _error("Table not found.", 404)
    prepared, error = _prepare_order(table, payload)
    if error:
        return error
    return JsonResponse(
        {
            "items": [
                {
                    "itemId": menu_item.pk,
                    "name": menu_item.name,
                    "quantity": prepared["quantities"][menu_item.pk],
                    "unitPrice": str(menu_item.price),
                    "lineTotal": str(
                        menu_item.price * prepared["quantities"][menu_item.pk]
                    ),
                }
                for menu_item in prepared["menu_items"]
            ],
            "subtotal": str(prepared["subtotal"]),
            "tax": str(prepared["tax"]),
            "total": str(prepared["total"]),
            "currency": "INR",
            "taxRate": str(table.restaurant.tax_rate),
        }
    )


def _create_order(table, payload, idempotency_key):
    prepared, error = _prepare_order(table, payload)
    if error:
        return None, error
    try:
        with transaction.atomic():
            with transaction.atomic():
                order = Order.objects.create(
                    restaurant=table.restaurant,
                    table=table,
                    idempotency_key=idempotency_key,
                    customer_name=prepared["customer_name"],
                    customer_phone=prepared["customer_phone"],
                    subtotal=prepared["subtotal"],
                    tax=prepared["tax"],
                    total=prepared["total"],
                )
                OrderItem.objects.bulk_create(
                    [
                        OrderItem(
                            order=order,
                            menu_item=menu_item,
                            item_name=menu_item.name,
                            quantity=prepared["quantities"][menu_item.pk],
                            unit_price=menu_item.price,
                        )
                        for menu_item in prepared["menu_items"]
                    ]
                )
    except IntegrityError:
        existing = Order.objects.filter(
            restaurant=table.restaurant,
            idempotency_key=idempotency_key,
        ).first()
        if existing is None:
            raise
        if existing.table_id != table.pk:
            return None, _error("This Idempotency-Key belongs to another table order.", 409)
        return existing, None
    _notify_order(order, "created")
    return order, None


@require_POST
def create_public_order(request):
    payload = read_json_object(request)
    if not payload:
        return _error("A JSON order is required.", 400)
    table_token = payload.get("tableToken")
    if not isinstance(table_token, str):
        return _error("A valid tableToken is required.", 400)
    table = DiningTable.objects.select_related("restaurant").filter(
        public_token=table_token,
        is_active=True,
        restaurant__memberships__isnull=False,
    ).first()
    if table is None:
        return _error("Table not found.", 404)
    idempotency_key = request.headers.get("Idempotency-Key", "").strip()
    if not idempotency_key or len(idempotency_key) > 100 or not re.fullmatch(
        r"[A-Za-z0-9._:-]+", idempotency_key
    ):
        return _error("A valid Idempotency-Key header is required.", 400)
    existing = Order.objects.filter(
        restaurant=table.restaurant,
        idempotency_key=idempotency_key,
    ).first()
    if existing is not None:
        if existing.table_id != table.pk:
            return _error("This Idempotency-Key belongs to another table order.", 409)
        return JsonResponse(_order_json(existing), status=200)
    order, error = _create_order(table, payload, idempotency_key)
    if error:
        return error
    return JsonResponse(_order_json(order), status=201)


@require_GET
def track_public_order(request, tracking_token):
    order = get_object_or_404(
        Order.objects.select_related("table").prefetch_related("items"),
        tracking_token=tracking_token,
    )
    return JsonResponse(_order_json(order))


@require_GET
def list_restaurant_orders(request, restaurant_id):
    membership = _membership(request, restaurant_id)
    if membership is None:
        return _error("Restaurant not found.", 404)
    queryset = Order.objects.filter(restaurant=membership.restaurant).select_related(
        "table"
    ).prefetch_related("items")
    status = request.GET.get("status")
    if status:
        if status not in Order.Status.values:
            return _error("Invalid order status filter.", 400)
        queryset = queryset.filter(status=status)
    return JsonResponse(
        {
            "orders": [
                _order_json(order, include_customer=True)
                for order in queryset[:100]
            ]
        }
    )


ORDER_TRANSITIONS = {
    Order.Status.PENDING: {Order.Status.ACCEPTED, Order.Status.CANCELLED},
    Order.Status.ACCEPTED: {Order.Status.PREPARING, Order.Status.CANCELLED},
    Order.Status.PREPARING: {Order.Status.READY, Order.Status.CANCELLED},
    Order.Status.READY: {Order.Status.SERVED},
    Order.Status.SERVED: set(),
    Order.Status.CANCELLED: set(),
}


@require_POST
def update_order_status(request, restaurant_id, order_id):
    membership = _membership(request, restaurant_id)
    if membership is None:
        return _error("Restaurant not found.", 404)
    payload = read_json_object(request)
    target_status = payload.get("status") if payload else None
    if target_status not in Order.Status.values:
        return _error("A valid order status is required.", 400)
    if membership.role == Membership.Role.KITCHEN:
        permitted = {Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY}
    elif membership.role == Membership.Role.WAITER:
        permitted = {Order.Status.SERVED}
    else:
        permitted = set(Order.Status.values)
    if target_status not in permitted:
        return _error("Your restaurant role cannot make this order transition.", 403)

    with transaction.atomic():
        order = get_object_or_404(
            Order.objects.select_for_update().select_related("table"),
            pk=order_id,
            restaurant=membership.restaurant,
        )
        if target_status not in ORDER_TRANSITIONS[order.status]:
            return _error(f"Cannot move an order from {order.status} to {target_status}.", 409)
        order.status = target_status
        order.save(update_fields=("status", "updated_at"))
    _notify_order(order, "status_changed")
    return JsonResponse(_order_json(order, include_customer=True))


@require_GET
def restaurant_analytics(request, restaurant_id):
    membership = _membership(request, restaurant_id, roles=[Membership.Role.ADMIN])
    if membership is None and not request.user.is_superuser:
        return _error("Restaurant not found.", 404)
    restaurant = membership.restaurant if membership else get_object_or_404(Restaurant, pk=restaurant_id)
    paid_orders = Order.objects.filter(
        restaurant=restaurant,
        payment_status=Order.PaymentStatus.PAID,
    )
    daily = (
        paid_orders.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(sales=Sum("total"), orderCount=Count("id"))
        .order_by("day")
    )
    popular = (
        OrderItem.objects.filter(
            order__restaurant=restaurant,
            order__payment_status=Order.PaymentStatus.PAID,
        )
        .values("item_name")
        .annotate(quantity=Sum("quantity"))
        .order_by("-quantity", "item_name")[:10]
    )
    return JsonResponse(
        {
            "paidSales": str(paid_orders.aggregate(total=Sum("total"))["total"] or Decimal("0.00")),
            "paidOrderCount": paid_orders.count(),
            "pendingOrderCount": Order.objects.filter(
                restaurant=restaurant,
                status__in=(Order.Status.PENDING, Order.Status.ACCEPTED, Order.Status.PREPARING),
            ).count(),
            "dailySales": [
                {
                    "date": row["day"].isoformat(),
                    "sales": str(row["sales"]),
                    "orderCount": row["orderCount"],
                }
                for row in daily
            ],
            "popularItems": [
                {"name": row["item_name"], "quantity": row["quantity"]}
                for row in popular
            ],
        }
    )


@require_GET
def restaurant_subscription(request, restaurant_id):
    membership = _membership(request, restaurant_id, roles=[Membership.Role.ADMIN])
    if membership is None and not request.user.is_superuser:
        return _error("Restaurant not found.", 404)
    restaurant = membership.restaurant if membership else get_object_or_404(Restaurant, pk=restaurant_id)
    subscription, _ = Subscription.objects.get_or_create(restaurant=restaurant)
    return JsonResponse(
        {"plan": subscription.plan, "status": subscription.status, "updatedAt": subscription.updated_at.isoformat()}
    )


@require_GET
@superuser_required
def platform_overview(request):
    return JsonResponse(
        {
            "restaurantCount": Restaurant.objects.count(),
            "activeSubscriptions": Subscription.objects.filter(
                status=Subscription.Status.ACTIVE
            ).count(),
            "orderCount": Order.objects.count(),
            "paidSales": str(
                Order.objects.filter(payment_status=Order.PaymentStatus.PAID).aggregate(
                    total=Sum("total")
                )["total"]
                or Decimal("0.00")
            ),
        }
    )


@require_http_methods(["GET", "PATCH"])
@superuser_required
def platform_restaurants(request):
    if request.method == "GET":
        result = []
        for restaurant in Restaurant.objects.order_by("name"):
            subscription, _ = Subscription.objects.get_or_create(restaurant=restaurant)
            result.append(
                {
                    "id": restaurant.pk,
                    "name": restaurant.name,
                    "plan": subscription.plan,
                    "status": subscription.status,
                }
            )
        return JsonResponse({"restaurants": result})

    payload = read_json_object(request)
    if not payload:
        return _error("A JSON subscription update is required.", 400)
    restaurant_id = payload.get("restaurantId")
    try:
        restaurant_id = int(restaurant_id)
    except (ValueError, TypeError):
        return _error("A valid restaurantId is required.", 400)
    restaurant = get_object_or_404(Restaurant, pk=restaurant_id)
    subscription, _ = Subscription.objects.get_or_create(restaurant=restaurant)
    plan = payload.get("plan", subscription.plan)
    status = payload.get("status", subscription.status)
    if plan not in Subscription.Plan.values or status not in Subscription.Status.values:
        return _error("A valid subscription plan and status are required.", 400)
    subscription.plan = plan
    subscription.status = status
    subscription.save()
    return JsonResponse({"restaurantId": restaurant.pk, "plan": plan, "status": status})


def _mark_payment_paid(payment, provider_payment_id, signature, notify=True):
    try:
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=payment.order_id)
            payment = Payment.objects.select_for_update().get(pk=payment.pk)
            if payment.status == Payment.Status.PAID:
                if payment.provider_payment_id != provider_payment_id:
                    return _error("Order is already paid by a different payment.", 409)
                return None
            if Payment.objects.filter(provider_payment_id=provider_payment_id).exclude(
                pk=payment.pk
            ).exists():
                return _error("Payment ID is already associated with another order.", 409)
            payment.provider_payment_id = provider_payment_id
            payment.signature = signature
            payment.status = Payment.Status.PAID
            payment.save(
                update_fields=(
                    "provider_payment_id",
                    "signature",
                    "status",
                    "updated_at",
                )
            )
            order.payment_status = Order.PaymentStatus.PAID
            order.save(update_fields=("payment_status", "updated_at"))
    except IntegrityError:
        return _error("Payment ID is already associated with another order.", 409)
    if notify:
        _notify_order(order, "payment_captured")
    return None


@require_POST
def create_payment_order(request, tracking_token):
    try:
        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_for_update(),
                tracking_token=tracking_token,
            )
            if order.payment_status == Order.PaymentStatus.PAID:
                return _error("This order is already paid.", 409)
            payment = Payment.objects.filter(order=order).first()
            if payment is not None:
                return JsonResponse(
                    {
                        "keyId": payment_gateway.get_public_key_id(),
                        "providerOrderId": payment.provider_order_id,
                        "amount": payment.amount,
                        "currency": payment.currency,
                    }
                )
            amount_paise = int(order.total * 100)
            provider_order = payment_gateway.create_order(
                amount_paise,
                order.currency,
                f"restaurantos-{order.pk}",
                {"order_id": str(order.pk), "restaurant_id": str(order.restaurant_id)},
            )
            payment = Payment.objects.create(
                order=order,
                provider_order_id=provider_order["id"],
                amount=amount_paise,
                currency=order.currency,
                status=Payment.Status.PENDING,
            )
            order.payment_status = Order.PaymentStatus.PENDING
            order.save(update_fields=("payment_status", "updated_at"))
    except payment_gateway.PaymentConfigurationError as exc:
        return _error(str(exc), 503)
    except payment_gateway.PaymentProviderError as exc:
        logger.warning("Payment provider order creation failed: %s", exc)
        return _error(str(exc), 502)
    return JsonResponse(
        {
            "keyId": payment_gateway.get_public_key_id(),
            "providerOrderId": payment.provider_order_id,
            "amount": payment.amount,
            "currency": payment.currency,
        },
        status=201,
    )


@require_POST
def verify_payment(request):
    payload = read_json_object(request)
    if not payload:
        return _error("A JSON payment verification request is required.", 400)
    token = payload.get("trackingToken")
    payment_id = payload.get("paymentId")
    signature = payload.get("signature")
    if not all(isinstance(value, str) and value for value in (token, payment_id, signature)):
        return _error("trackingToken, paymentId, and signature are required.", 400)
    order = Order.objects.filter(tracking_token=token).first()
    if order is None:
        return _error("Order not found.", 404)
    payment = Payment.objects.filter(order=order).first()
    if payment is None:
        return _error("Payment has not been initialized for this order.", 409)
    try:
        signature_valid = payment_gateway.verify_checkout_signature(
            payment.provider_order_id,
            payment_id,
            signature,
        )
        if not signature_valid:
            return _error("Payment signature is invalid.", 400)
        provider_payment = payment_gateway.fetch_payment(payment_id)
    except payment_gateway.PaymentConfigurationError as exc:
        return _error(str(exc), 503)
    except payment_gateway.PaymentProviderError as exc:
        logger.warning("Payment verification request failed: %s", exc)
        return _error(str(exc), 502)
    if (
        not isinstance(provider_payment, dict)
        or provider_payment.get("id") != payment_id
        or provider_payment.get("order_id") != payment.provider_order_id
        or provider_payment.get("amount") != payment.amount
        or provider_payment.get("currency") != payment.currency
        or provider_payment.get("status") != "captured"
    ):
        return _error("Razorpay has not confirmed a captured payment for this order.", 409)
    error = _mark_payment_paid(payment, payment_id, signature)
    if error:
        return error
    return JsonResponse({"paymentStatus": Order.PaymentStatus.PAID})


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not signature:
        return _error("Razorpay signature is required.", 400)
    try:
        if not payment_gateway.verify_webhook_signature(request.body, signature):
            return _error("Razorpay signature is invalid.", 400)
    except payment_gateway.PaymentConfigurationError as exc:
        return _error(str(exc), 503)
    try:
        payload = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _error("Webhook body must be valid JSON.", 400)
    if not isinstance(payload, dict):
        return _error("Webhook body must be a JSON object.", 400)
    digest = hashlib.sha256(request.body).hexdigest()
    event_id = request.headers.get("X-Razorpay-Event-Id") or f"sha256:{digest}"
    if len(event_id) > 150:
        return _error("Razorpay event ID is too long.", 400)
    event_type = payload.get("event")
    entity = (
        payload.get("payload", {})
        .get("payment", {})
        .get("entity", {})
    )
    if not isinstance(entity, dict):
        return _error("Webhook payment payload is invalid.", 400)
    provider_order_id = entity.get("order_id")
    payment_id = entity.get("id")
    if event_type in {"payment.captured", "payment.failed"} and not (
        isinstance(provider_order_id, str) and isinstance(payment_id, str)
    ):
        return _error("Webhook payment identifiers are missing.", 400)

    changed_payment = None
    try:
        with transaction.atomic():
            webhook_event, created = PaymentWebhookEvent.objects.get_or_create(
                event_id=event_id,
                defaults={"payload_hash": digest},
            )
            if not created:
                if webhook_event.payload_hash != digest:
                    return _error("Webhook event ID was reused with a different payload.", 409)
                return JsonResponse({"received": True, "duplicate": True})
            if event_type == "payment.captured":
                payment = Payment.objects.filter(
                    provider_order_id=provider_order_id
                ).first()
                if (
                    payment is None
                    or entity.get("amount") != payment.amount
                    or entity.get("currency") != payment.currency
                    or entity.get("status") != "captured"
                ):
                    raise WebhookRejected(
                        _error("Captured payment does not match an initialized order.", 409)
                    )
                error = _mark_payment_paid(payment, payment_id, "", notify=False)
                if error:
                    raise WebhookRejected(error)
                changed_payment = payment
            elif event_type == "payment.failed":
                payment_info = Payment.objects.filter(
                    provider_order_id=provider_order_id
                ).values("id", "order_id").first()
                payment = None
                if payment_info is not None:
                    order = Order.objects.select_for_update().get(
                        pk=payment_info["order_id"]
                    )
                    payment = Payment.objects.select_for_update().get(
                        pk=payment_info["id"]
                    )
                if (
                    payment is not None
                    and payment.status != Payment.Status.PAID
                    and entity.get("amount") == payment.amount
                    and entity.get("currency") == payment.currency
                ):
                    payment.status = Payment.Status.FAILED
                    payment.save(update_fields=("status", "updated_at"))
                    order.payment_status = Order.PaymentStatus.FAILED
                    order.save(update_fields=("payment_status", "updated_at"))
                    changed_payment = payment
    except WebhookRejected as exc:
        return exc.response
    if changed_payment:
        _notify_order(
            changed_payment.order,
            "payment_captured" if event_type == "payment.captured" else "payment_failed",
        )
    return JsonResponse({"received": True})
