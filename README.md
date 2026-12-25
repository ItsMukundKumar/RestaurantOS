# RestaurantOS

RestaurantOS is a Django application backed by PostgreSQL. It includes email-based session authentication and tenant-scoped restaurant membership with admin, kitchen, and waiter roles. Ordering, payments, subscriptions, and dashboards are not included.

## Run locally with Docker Compose

Requirements: Docker Desktop with Docker Compose.

1. Copy `.env.example` to `.env`.
2. Replace `DJANGO_SECRET_KEY` with a randomly generated development key. For example:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(50))"
   ```

3. Start the application and database:

   ```sh
   docker compose up --build
   ```

4. In another terminal, apply migrations and create the initial site administrator:

   ```sh
   docker compose exec web python manage.py migrate
   docker compose exec web python manage.py createsuperuser
   ```

5. Open <http://localhost:8000/health/>. A healthy application returns `{"status":"ok"}`. The Django admin is at <http://localhost:8000/admin/>.

Stop the containers with `docker compose down`. Add `-v` only if you also intend to remove the local PostgreSQL data volume.

The Compose configuration is for local development and uses Django's development server and HTTP. Do not use it as a production deployment configuration. Keep `.env` private; production deployments must supply a unique secret key and production-appropriate host, database, and TLS settings through their environment.
When `DJANGO_DEBUG` is disabled, session and CSRF cookies are marked secure and the application should be served over HTTPS.

## Accounts and tenant access

Site administrators can create users in Django admin. A signed-in user can create a restaurant and becomes its `admin` member. Restaurant admins can add existing users to that restaurant with the `admin`, `kitchen`, or `waiter` role; restaurant memberships do not grant Django site-admin access. Public sign-up and password-reset flows are not included.

The JSON API uses Django session authentication. Before a login or other unsafe request, fetch `GET /api/auth/csrf/` and send its `csrfToken` value in the `X-CSRFToken` header along with the session cookie.

- `POST /api/auth/login/` accepts `{"email":"...","password":"..."}`.
- `POST /api/auth/logout/` ends the current session; `GET /api/auth/me/` returns the signed-in user and their memberships.
- `GET` and `POST /api/restaurants/` list only the user's restaurants or create one.
- `GET /api/restaurants/<id>/` returns a restaurant only to its members.
- `GET` and `POST /api/restaurants/<id>/members/` are restricted to that restaurant's admins. POST accepts an existing user's email and one of the defined roles.

Restaurant detail and membership lookups are scoped to the current tenant and return 404 when the user has no required membership. The `Restaurant.objects.for_user(user)` queryset method is the shared pattern for scoping future restaurant-owned data.

## Menu and table management

Restaurant admins can manage categories, menu items, and tables. Other restaurant members can read the menu and table data, but cannot create or update them.

- `GET` and `POST /api/restaurants/<id>/categories/`
- `GET`, `PATCH`, `PUT`, and `DELETE /api/restaurants/<id>/categories/<category_id>/`
- `GET` and `POST /api/restaurants/<id>/items/`
- `GET`, `PATCH`, `PUT`, and `DELETE /api/restaurants/<id>/items/<item_id>/`
- `GET` and `POST /api/restaurants/<id>/tables/`
- `GET`, `PATCH`, `PUT`, and `DELETE /api/restaurants/<id>/tables/<table_id>/`
- `GET /api/restaurants/<id>/tables/<table_id>/qr/` returns a PNG QR code for restaurant admins.

Categories and tables are unique within a restaurant. Menu item names are unique within a restaurant category, and items must reference a category from the same restaurant. Public customer menu links use stable table identifiers: `GET /api/menu/<restaurant_id>/tables/<table_identifier>/` returns the restaurant name, table name, and currently active/available menu. The QR payload contains the absolute URL for this public customer menu endpoint.

## Run checks without Docker

Requirements: Python 3.12 or newer. A reachable PostgreSQL database is required to run the application.

```sh
python -m venv .venv
# Activate the virtual environment for your shell, then:
python -m pip install -r requirements.txt
python manage.py check
python manage.py migrate
python manage.py createsuperuser
```

Set `DJANGO_SECRET_KEY`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DB_HOST`, and `DB_PORT` in the environment. `DJANGO_DEBUG` accepts `1`/`true` or `0`/`false`; `DJANGO_ALLOWED_HOSTS` is a comma-separated list. Database variables default to local development values, but a secret key should always be supplied explicitly.

Run the focused checks against SQLite with the test-only settings module (no PostgreSQL server required):

```sh
python manage.py check --settings=config.test_settings
python manage.py test accounts restaurants config --settings=config.test_settings
```

## Health check

`GET /health/` responds with HTTP 200 and `{"status":"ok"}`. It reports that the Django process is responding; it does not verify database connectivity.
