# RestaurantOS

RestaurantOS is a Django application backed by PostgreSQL. This repository currently contains the development foundation; restaurant features and authentication are not implemented yet.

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

4. Open <http://localhost:8000/health/>. A healthy application returns `{"status":"ok"}`.

Stop the containers with `docker compose down`. Add `-v` only if you also intend to remove the local PostgreSQL data volume.

The Compose configuration is for local development and uses Django's development server and HTTP. Do not use it as a production deployment configuration. Keep `.env` private; production deployments must supply a unique secret key and production-appropriate host, database, and TLS settings through their environment.

## Run checks without Docker

Requirements: Python 3.12 or newer and a reachable PostgreSQL database.

```sh
python -m venv .venv
# Activate the virtual environment for your shell, then:
python -m pip install -r requirements.txt
python manage.py check
python manage.py test
```

Set `DJANGO_SECRET_KEY`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DB_HOST`, and `DB_PORT` in the environment. `DJANGO_DEBUG` accepts `1`/`true` or `0`/`false`; `DJANGO_ALLOWED_HOSTS` is a comma-separated list. Database variables default to local development values, but a secret key should always be supplied explicitly.

## Health check

`GET /health/` responds with HTTP 200 and `{"status":"ok"}`. It reports that the Django process is responding; it does not verify database connectivity.
