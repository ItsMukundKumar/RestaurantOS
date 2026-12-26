# RestaurantOS

RestaurantOS is a tenant-aware Django application for restaurant ordering and operations. It provides a responsive customer ordering panel, session-authenticated staff APIs, public QR/table ordering and tracking, Razorpay payments, live staff order events, sales analytics, and platform-level subscription controls.

## Local development

Requirements: Docker Desktop with Docker Compose, or Python 3.12+ with PostgreSQL 17 and Redis 7.

1. Copy `.env.example` to `.env`. Replace `DJANGO_SECRET_KEY` with a random development secret:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(50))"
   ```

2. Start the local app, PostgreSQL, and Redis:

   ```sh
   docker compose up --build
   ```

3. In another terminal, apply database migrations and create the initial platform administrator:

   ```sh
   docker compose exec web python manage.py migrate
   docker compose exec web python manage.py createsuperuser
   ```

4. Open <http://localhost:8000/health/>. Django admin is at <http://localhost:8000/admin/>.

Stop with `docker compose down`. Add `-v` only when intentionally deleting the local PostgreSQL data volume.

For local checks without Docker, install `requirements.txt`, set `DJANGO_SECRET_KEY`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DB_HOST`, `DB_PORT`, and `REDIS_URL`, then run:

```sh
python manage.py check
python manage.py migrate
python manage.py createsuperuser
python manage.py test accounts restaurants config --settings=config.test_settings
```

The test settings use an in-memory SQLite database and in-memory Channels layer; they do not need PostgreSQL, Redis, or Razorpay credentials. The normal application settings use PostgreSQL and Redis.

## Authentication and restaurant roles

Create staff users in Django admin. A signed-in user can create a restaurant and becomes its `admin` member. Restaurant admins can add existing users with `admin`, `kitchen`, or `waiter` roles. Restaurant membership never grants platform-superuser access.

The JSON API uses Django session authentication. Before login or any unsafe request, fetch `GET /api/auth/csrf/` and send its `csrfToken` as `X-CSRFToken` with the session cookie.

- `POST /api/auth/login/` accepts `{"email":"...","password":"..."}`.
- `POST /api/auth/logout/` ends the current session; `GET /api/auth/me/` returns the signed-in user and restaurant memberships.
- `GET` and `POST /api/restaurants/` list only the user's restaurants or create one.
- Restaurant detail, member, menu, table, order, analytics, and subscription endpoints are scoped to the user's restaurant membership. Unauthorized tenant lookups return 404.

## Menus, tables, and customer ordering

Use the restaurant ID from `/api/restaurants/`.

- `GET /api/restaurants/<restaurantId>/menu/` returns the member-visible menu, including unavailable items.
- Restaurant admins use `POST /api/restaurants/<restaurantId>/menu/` to create a category (`{"type":"category","name":"Mains"}`) or an item (`{"type":"item","categoryId":1,"name":"Dal","description":"...","price":"100.00"}`). `PATCH /api/restaurants/<restaurantId>/menu/items/<itemId>/` updates an item's name, description, price, or availability.
- `POST /api/restaurants/<restaurantId>/tables/` creates a table and returns a `qrUrl`; that URL is the stable QR destination for the table. It opens the customer ordering page at `/order/<tableToken>/`. `GET` lists a member's tables, and admins can `PATCH /api/restaurants/<restaurantId>/tables/<tableId>/` to rename or deactivate a table.
- Public `GET /api/qr/<tableToken>/` returns the active table's restaurant menu and tax rate as JSON. The customer page uses it to show available dishes; menu images are not currently supported by the menu API.
- Public `POST /api/orders/quote/` accepts a `tableToken` and item quantities and returns item prices, subtotal, tax, tax rate, and total calculated from current server-side menu prices. It does not create an order. Order submission recalculates and snapshots these amounts again.
- Public `POST /api/orders/` submits the customer's cart with an `Idempotency-Key` header and a JSON body such as:

  ```json
  {
    "tableToken": "the-uuid-from-the-qr-url",
    "customerName": "Guest",
    "customerPhone": "",
    "items": [{"itemId": 1, "quantity": 2}]
  }
  ```

  The server validates current item availability and prices, snapshots item names/prices, and calculates tax and total. Replaying a key for the same table returns the original order; reusing it for another table is rejected.
- Public `GET /api/orders/<trackingToken>/` returns customer-facing order progress and payment status. The unpredictable tracking token is returned at checkout and is the authorization for this public read endpoint. The customer tracking page is `/track/<trackingToken>/`.

Restaurant admins set the tax percentage using `PATCH /api/restaurants/<restaurantId>/settings/` with `{"taxRate":"10.00"}`. Totals use INR and two-decimal rounding.

### Previewing the customer panel

Start the app using the local development steps above, apply migrations, and create a restaurant admin. Sign in through the session-authenticated API, create a table with `POST /api/restaurants/<restaurantId>/tables/`, and open the returned `qrUrl` in a browser. The URL format is `http://localhost:8000/order/<table-public-token>/`; use the actual host and token returned by the API. The page loads its menu from `/api/qr/<table-public-token>/`, gets a server-priced quote as the cart changes, and tracks submitted orders at `/track/<tracking-token>/`. Payment is optional and requires Razorpay test credentials in the server environment; without them, the API reports checkout as unavailable rather than simulating a payment.

## Payments

Payments use the Razorpay Python SDK. Keep `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET` in the deployment environment only. The default `RAZORPAY_MODE=test` requires an `rzp_test_` key ID; explicitly set `RAZORPAY_MODE=live` with a matching live key only in a production deployment after its operator approves that change. Never use live credentials in local or CI environments.

1. `POST /api/orders/<trackingToken>/payment/` creates or returns the order's Razorpay payment order. The response includes the public `keyId`, provider order ID, paise amount, and currency for the client checkout.
2. After Razorpay Checkout returns, `POST /api/payments/verify/` with `{"trackingToken":"...","paymentId":"...","signature":"..."}` verifies the checkout HMAC and fetches the payment from Razorpay. The order is marked paid only if Razorpay confirms the matching payment is `captured`, with the expected amount and currency.
3. Configure the Razorpay webhook destination as `https://<host>/api/payments/razorpay/webhook/`, use the same secret in `RAZORPAY_WEBHOOK_SECRET`, and enable `payment.captured` and `payment.failed`. Webhook HMAC and event IDs are validated; duplicate events are idempotent.

Without provider credentials, payment creation and verification return an explicit configuration error. Tests mock provider responses and do not contact Razorpay. A browser/client-provided success signal alone never marks an order paid.

## Staff operations and analytics

- Staff `GET /api/restaurants/<restaurantId>/orders/` lists that tenant's orders (optionally filter by a valid `status`).
- `POST /api/restaurants/<restaurantId>/orders/<orderId>/status/` with `{"status":"accepted"}`, `"preparing"`, `"ready"`, or `"served"` advances the order through the lifecycle. Kitchen can accept and prepare orders; waiters can mark ready orders served; restaurant admins can perform any valid transition. Invalid jumps and cross-tenant order IDs are rejected.
- Authenticated restaurant staff can subscribe to `wss://<host>/ws/restaurants/<restaurantId>/orders/` using their Django session. Channels publishes order creation, status, and payment updates through Redis. The REST order list remains available as a fallback.
- Restaurant admins can read `GET /api/restaurants/<restaurantId>/analytics/` for paid sales, paid and pending order counts, daily totals, and popular items. Unpaid orders are not counted as sales.
- Restaurant admins can read `GET /api/restaurants/<restaurantId>/subscription/`. Platform superusers can use `GET /api/platform/overview/` and `GET`/`PATCH /api/platform/restaurants/` to inspect restaurant usage and manage subscription plan/status. These platform endpoints reject non-superusers.

## Production deployment and operations

The Compose file is for local development; it does not configure production TLS, secret storage, monitoring, or high availability. For deployment, build the image from the repository and run `daphne -b 0.0.0.0 -p 8000 config.asgi:application` behind a TLS-terminating reverse proxy. Use managed PostgreSQL and Redis (or separately operated services), a durable database volume, and a deployment secret manager. Set `DJANGO_DEBUG=0`, a strong unique `DJANGO_SECRET_KEY`, exact `DJANGO_ALLOWED_HOSTS`, database credentials, `REDIS_URL`, and a production TLS policy. Set `DJANGO_SECURE_SSL_REDIRECT=1` only when proxy/TLS forwarding is configured; `SECURE_PROXY_SSL_HEADER` expects `X-Forwarded-Proto: https`. Set HSTS duration only after HTTPS is confirmed for the whole host; enable subdomains/preload only when every affected hostname is HTTPS-ready.

Apply migrations as a release step before routing traffic:

```sh
python manage.py migrate
python manage.py check --deploy
```

Schedule and monitor PostgreSQL backups; test restore procedures regularly. For a Compose development backup, write a custom-format dump outside the container:

```sh
docker compose exec -T db pg_dump -Fc -U restaurantos restaurantos > restaurantos.dump
```

Restore only into an intentionally selected database using `pg_restore`; a restore replaces database contents. In production, prefer the database provider's encrypted, access-controlled snapshots and point-in-time recovery. Redis carries ephemeral Channels events, not order or payment records; PostgreSQL is the source of truth. Monitor HTTP/ASGI errors, database and Redis health, failed payment verification, webhook delivery/retries, migration results, backup age, and restore drills. Keep webhook secrets and database dumps out of application logs and source control.

## Health and security notes

`GET /health/` confirms that the Django process is responding; it does not test database or Redis connectivity. Session and CSRF cookies are HTTP-only and secure when `DJANGO_DEBUG=0`; CSRF protection applies to session-authenticated unsafe requests. The Razorpay webhook is the only CSRF-exempt API endpoint and relies on its provider signature. The JSON endpoints intentionally return no public tenant directory.
