from django.contrib.auth import authenticate, login, logout
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from config.api import read_json_object


@require_GET
@ensure_csrf_cookie
def csrf_token(request):
    return JsonResponse({"csrfToken": get_token(request)})


@require_POST
def login_view(request):
    payload = read_json_object(request)
    if not payload:
        return JsonResponse({"detail": "A JSON email and password are required."}, status=400)

    email = payload.get("email")
    password = payload.get("password")
    if not isinstance(email, str) or not isinstance(password, str) or not email.strip():
        return JsonResponse({"detail": "A JSON email and password are required."}, status=400)

    user = authenticate(request, email=email.strip().lower(), password=password)
    if user is None:
        return JsonResponse({"detail": "Invalid email or password."}, status=401)

    login(request, user)
    return JsonResponse({"id": user.pk, "email": user.email})


@require_POST
def logout_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=401)

    logout(request)
    return JsonResponse({"detail": "Logged out."})


@require_GET
def me(request):
    if not request.user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=401)

    memberships = request.user.memberships.select_related("restaurant").order_by("restaurant__name")
    return JsonResponse(
        {
            "id": request.user.pk,
            "email": request.user.email,
            "restaurants": [
                {
                    "id": membership.restaurant_id,
                    "name": membership.restaurant.name,
                    "role": membership.role,
                }
                for membership in memberships
            ],
        }
    )
