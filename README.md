# URL Shortener Service

A FastAPI-based URL shortener microservice with JWT authentication, tiered user accounts, tagging, click analytics, a fully async data layer, Redis caching, Celery background jobs, structured JSON logging, a Prometheus + Grafana observability stack, and a separate **URL Preview** microservice that fetches each link's title, description and favicon.

## Features

**Core**
- Shorten long URLs into random 6-character codes, or a user-chosen `custom_alias`
- Redirect from short codes to original URLs, served from a Redis cache when possible, with click tracking done in the background (a Celery task records a `Click` with IP, user agent, referrer and geolocation, and increments `click_count` atomically)
- URL validation (rejects malformed/unsafe input)
- PostgreSQL storage via async SQLAlchemy (`asyncpg`), with Alembic migrations
- Automatic retry on short-code collisions, plus a creation-time check preventing a `custom_alias` from colliding with any existing `short_code` or `custom_alias`
- Link previews: the title, description and favicon of each destination page are fetched in the background by a separate Preview service and shown in URL details and the URL list (see [URL Previews](#url-previews))
- Fully containerized with Docker Compose (app, Preview service, PostgreSQL, Redis, Celery worker, Celery Beat, Prometheus, Grafana)

**Data model**
- `User`, `URL`, `Click`, `Tag`, `RefreshToken` models with real relationships: one-to-many (`User → URL`, `URL → Click`) and many-to-many (`URL ↔ Tag`), cascading deletes, indexes on `short_code` and `created_at`
- `URL.clicks` uses `cascade="all, delete-orphan"` with `passive_deletes=True`, so deleting a URL lets PostgreSQL's `ON DELETE CASCADE` remove its clicks in one statement instead of the ORM loading every click first
- Alembic migrations generated and applied for the full schema
- Custom query functions (managers): `active_urls()`, `expired_urls()`, `popular_urls()`, plus aggregation queries (`clicks_by_country()`, `clicks_over_time()`, `clicks_by_country_for_url()`, `count_active_urls_for_user()`)
- Eager loading (`selectinload`/`joinedload`) on every relationship that is read, which avoids N+1 queries (and is required in async SQLAlchemy, where lazy loading raises `MissingGreenlet`)
- An async pytest suite covering the query functions

**Authentication & Authorization**
- JWT-based authentication (`pyjwt`), with passwords hashed using `pwdlib` (Argon2)
- Password verification runs in a threadpool (`run_in_threadpool`), because Argon2 is deliberately slow CPU work and would otherwise block the event loop for every other request
- Register, login (returns access + refresh tokens), and refresh endpoints
- `get_current_user` dependency protects every URL/tag endpoint, so no request can act as another user
- **Refresh token rotation**: each call to `/api/v1/auth/refresh` issues a brand-new access + refresh token pair and immediately revokes the old refresh token (tracked in a `RefreshToken` table), so a reused/stolen refresh token is rejected on its next use
- Rate limiting on login (3 attempts/minute via `slowapi`) to slow brute-force attempts
- Ownership checks: list, get-details, update, and delete all verify the requesting user owns the URL, rejecting with 403 otherwise

**Tiered access**
- Free tier: capped at 10 active URLs, no custom aliases, no analytics access
- Premium tier: unlimited URLs, custom aliases allowed, full analytics access
- Tier is set server-side only (never client-controlled at registration); upgrading a user to Premium is currently a manual/admin action

**Analytics (Premium only)**
- `GET /api/v1/analytics/{short_code}` returns click time-series (clicks per day) and clicks-by-country for a URL
- Country/city data comes from a real IP geolocation lookup (`ip-api.com` via an async `httpx.AsyncClient`) performed on each click. It is fully implemented, but only returns real data for genuine public IPs. Local/Docker testing shows `null` country/city values, since local request IPs aren't publicly geolocatable. This is expected behavior, not a bug.

**Operations**
- Fully async data layer (`AsyncSession`, `asyncpg`)
- Prometheus metrics at `/metrics` and a Grafana dashboard (see [Monitoring](#monitoring))
- Redis cache for redirects (cache-aside, invalidated on update and delete) (see [How Redirects Work](#how-redirects-work))
- Background click tracking and a nightly cleanup job with Celery and Celery Beat (see [How Redirects Work](#how-redirects-work))
- Structured JSON logging with request IDs (see [How Redirects Work](#how-redirects-work))
- Health endpoints: `/live` (liveness), `/ready` (readiness) and `/health` (database + Redis status), plus a Kubernetes manifest (see [Deployment Notes](#deployment-notes))
- Versioned API under `/api/v1/` and CORS configured for browser frontends (see [Frontend Integration (CORS)](#frontend-integration-cors))

**Application structure**
- Application factory pattern with modular routers (`urls`, `users`, `tags`, `health`, `redirect`)
- Dependency-injected service layer (`UrlShortenerService`, `UserService`)
- Request logging middleware writing structured JSON, with a request ID per request (also returned in the `X-Request-ID` header)
- Global exception handler, environment-aware (shows real error detail in development, a generic message in production)
- Standardized success response shape (`status_code`, `status`, `message`, `data`, `timestamp`) on most endpoints
- Multi-stage Docker build; secrets are passed at runtime via `env_file` and never copied into the image (`.dockerignore` excludes `.env`)

## Tech Stack
- Python 3.14 + FastAPI (served by Uvicorn via `fastapi run`)
- SQLAlchemy 2.x (async) + `asyncpg` + Alembic (async env)
- PostgreSQL 16
- `pyjwt` (JWT), `pwdlib[argon2]` (password hashing), `slowapi` (rate limiting), `httpx` (async HTTP client for IP geolocation and inter-service calls)
- Preview service: FastAPI + `httpx` + `beautifulsoup4` (HTML parsing), own `requirements.txt` and Dockerfile
- Redis 7 (`redis` / `redis.asyncio`) for caching and as the Celery broker
- Celery 5 (worker + Beat) for background and scheduled jobs
- `python-json-logger` for structured JSON logs
- `prometheus-fastapi-instrumentator`, Prometheus, Grafana
- Poetry (dependency management)
- Docker + Docker Compose (multi-stage build)
- pytest + `pytest-asyncio`; `cProfile` + `snakeviz` for profiling
- Ruff, mypy, Black via pre-commit

## Setup

### Prerequisites
- Docker Desktop installed and running

### Run with Docker Compose
1. Clone this repository
2. Copy `.env.example` to `.env` and fill in values (including a real `SECRET_KEY`; generate one with `poetry run python -c "import secrets; print(secrets.token_hex(32))"`):
   ```
   cp .env.example .env
   ```
3. Start everything:
   ```
   docker compose up -d --build
   ```
4. Apply migrations (see [Database migrations](#database-migrations))
5. Services:
   - App: `http://localhost:8000` (interactive docs at `/docs`)
   - Prometheus: `http://localhost:9090`
   - Grafana: `http://localhost:3000` (default login `admin` / `admin`, you're asked to change it on first login)
   - The Preview service has **no published port**: only the app and worker can reach it, at `http://preview:8001` inside the Compose network
6. Follow the logs:
   ```
   docker compose logs -f app      # API requests (JSON)
   docker compose logs -f worker   # background tasks
   docker compose logs -f beat     # scheduled jobs
   docker compose logs -f preview  # preview service
   ```

### Run locally (without Docker)
1. Install dependencies: `poetry install`
2. Start Postgres and Redis only: `docker compose up -d postgres redis`
3. Point the app at the local port (environment variables override `.env`). In PowerShell:
   ```
   $env:POSTGRES_HOST="localhost"; $env:POSTGRES_PORT="5433"
   ```
4. Run the app: `poetry run fastapi dev`

### Database migrations
```
poetry run alembic upgrade head
```
Alembic and local scripts connect via `LOCAL_DATABASE_URL` (host `localhost`), while the app running inside Docker Compose connects via `DATABASE_URL` (host `postgres`, the Compose service name). Both are built from the same `.env` credentials. Both use the async `postgresql+asyncpg://` driver.

### Running tests
```
poetry run pytest
```
Tests are `async def` and run via `pytest-asyncio` (`asyncio_mode = "auto"`). They need the Postgres container running.

### Environment / Config
Set `ENVIRONMENT=development` in `.env` for verbose error detail in responses (useful while building). Use `ENVIRONMENT=production` to return a generic error message instead, hiding internal details from clients.

## API Endpoints

### Authentication

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/auth/register` | Register a user (email + password, server-assigns Free tier) |
| POST | `/api/v1/auth/login` | Login, returns access + refresh JWT (rate-limited, 3/minute) |
| POST | `/api/v1/auth/refresh` | Exchange a valid refresh token for a new access + refresh token pair (rotates and revokes the old refresh token) |

### URL Operations (require a valid access token)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/urls` | Create a short URL (`custom_alias` requires Premium; Free tier capped at 10 active URLs). Queues a background preview fetch |
| GET | `/api/v1/urls` | List the authenticated user's URLs, including preview `title`, `description`, `favicon` |
| GET | `/api/v1/urls/{short_code}` | Get details for one of the user's URLs, including preview fields |
| PUT | `/api/v1/urls/{short_code}` | Update a URL's destination (owner only). A new destination queues a new preview fetch |
| DELETE | `/api/v1/urls/{short_code}` | Delete a URL and its clicks (owner only) |
| POST | `/api/v1/tags` | Create a tag |
| POST | `/api/v1/urls/{short_code}/tags` | Attach an existing tag to one of the user's URLs (owner only) |

### Public Interface

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/{short_code}` | Redirects to the original URL (matches `short_code` or `custom_alias`). Looks up Redis first, falls back to Postgres; inactive or expired URLs return `404`. Click analytics are recorded in the background by a Celery task. Not versioned: short links must stay short and never change |

### Analytics (Premium only, requires a valid access token)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/analytics/{short_code}` | Time-series clicks + clicks-by-country for a URL |

### Operations

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/live` | Liveness: returns `200 {"status": "alive"}` while the process runs. Deliberately checks **no** dependencies |
| GET | `/ready` | Readiness: `200` if Postgres is reachable, `503` otherwise. Redis is reported but not critical (`"degraded"`), because the app still works without the cache |
| GET | `/health` | Checks Postgres and Redis and reports each one: `{"status": "healthy", "checks": {"database": "ok", "redis": "ok"}}`. `503` if either fails |
| GET | `/metrics` | Prometheus metrics (request counts, latency histograms, process stats) |

`/live`, `/ready`, `/health` and `/metrics` stay at the root (they're for infrastructure, not API clients). The redirect router is registered **last**, because its catch-all route `/{short_code}` would otherwise match them first.

### Example

**Login request:**
```
POST /api/v1/auth/login
{ "email": "someone@email.com", "password": "StrongPass1" }
```

**Response (200):**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

Subsequent requests attach the access token:
```
Authorization: Bearer eyJhbGciOiJIUzI1NiIs...
```

## Architecture

```
                         ┌──────────────────────────────────┐
┌──────────┐   HTTP      │   FastAPI app (async, Uvicorn)   │   SQL    ┌──────────────┐
│  Client  │ ──────────▶ │  middleware: CORS, JSON logging, │ ───────▶ │  PostgreSQL  │
│ (or SPA) │ ◀────────── │  request IDs, metrics, rate      │ ◀─────── │  (asyncpg)   │
└──────────┘  redirect   │  limit → routers → services      │          └──────▲───────┘
                         └──────┬─────────────────┬─────────┘                 │
                    cache get/  │                 │ enqueue track_click_task, │ insert click,
                    set/delete  │                 │ fetch_preview_task        │ click_count + 1,
                         ┌──────▼─────────────────▼─────────┐                 │ save preview,
                         │              Redis               │                 │ deactivate expired
                         │   redirect cache  |  task queue  │                 │
                         └──────────────────────────▲───┬───┘                 │
                                                    │   │ tasks               │
                                     schedules      │   ▼                     │
                         ┌──────────────┐  nightly  ┌──────────────┐          │
                         │ Celery Beat  │ ────────▶ │Celery worker │ ─────────┘
                         └──────────────┘ (via Redis)└──┬────────┬─┘
                                              geolocation │        │ POST /preview (httpx,
                                                ┌─────────▼──┐  ┌──▼─────────────────┐ retries + backoff)
                                                │ ip-api.com │  │  Preview service   │
                                                └────────────┘  │  (no public port,  │
                                                                │   SSRF-protected)  │
                                                                └──────────┬─────────┘
                                                                           │ GET page HTML
                                                                     ┌─────▼──────┐
                                                                     │  websites  │
                                                                     └────────────┘

  Prometheus scrapes the app's /metrics every 15s  ──▶  Grafana dashboards
```

**A redirect, step by step:** the app looks up `url:{short_code}` in Redis (on a miss, it reads Postgres and caches the result), enqueues `track_click_task` in Redis, and redirects the visitor immediately. A Celery worker then picks up the task, looks up the visitor's location, and saves the click in Postgres. Celery Beat triggers the nightly cleanup the same way.

**Creating a URL, step by step:** the app saves the URL, enqueues `fetch_preview_task` and returns `201` right away. The worker asks the Preview service for the page's metadata and saves it on the URL a moment later.

All services run in Docker Compose on a shared network and reach each other by service name (`postgres`, `redis`, `app`, `prometheus`, `preview`), not `localhost`: inside a container, `localhost` means that container itself.

The app is built with the **application factory pattern**: `create_app()` constructs the `FastAPI` instance, sets up Prometheus instrumentation, registers the routers, attaches the logging middleware and rate limiter, and installs the global exception handler. A **lifespan** function runs once at startup (configures logging, creates one shared Redis client on `app.state`) and once at shutdown (closes the client).

**Authentication flow**: a client registers, logs in to receive a short-lived access token and a longer-lived refresh token, and attaches the access token to every subsequent request. `get_current_user` decodes and verifies the token on each request and injects the real `User` into the endpoint, so no endpoint trusts a client-supplied identity. When the access token expires, the client exchanges the refresh token for a new pair via `/api/v1/auth/refresh`; the old refresh token is immediately revoked, so it cannot be reused even if intercepted.

Database access goes through SQLAlchemy models and is wrapped in service classes (`UrlShortenerService`, `UserService`), provided to endpoints via FastAPI's dependency injection (`Depends`), rather than importing database functions directly into each endpoint.

## Monitoring

`docker compose up` also starts Prometheus and Grafana:

- **Metrics:** the app exposes Prometheus metrics at `/metrics` (request counts, latency, process stats)
- **Prometheus:** `http://localhost:9090`, scrapes the app every 15 seconds (config in `prometheus.yml`)
- **Grafana:** `http://localhost:3000` (default login `admin` / `admin`)

To set up a dashboard in Grafana, add a Prometheus data source with the URL `http://prometheus:9090`, then create panels with these queries:

| Panel | PromQL |
|-------|--------|
| Requests per second | `sum by (handler) (rate(http_requests_total{handler!="/metrics"}[1m]))` |
| Latency (p95) | `histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{handler!="/metrics"}[5m])))` |

## How Redirects Work

- **Caching:** redirects are looked up in Redis first (`url:{short_code}`), and only read from Postgres on a cache miss. Cached entries expire after at most one hour and are deleted immediately when a URL is updated or deleted.
- **Background click tracking:** the redirect hands click analytics to a Celery worker through Redis and returns immediately, so visitors never wait for geolocation or database writes.
- **Nightly cleanup:** Celery Beat deactivates expired URLs every night at midnight (00:00 UTC).
- **Logging:** all app logs are JSON lines with a request ID, which is also returned in the `X-Request-ID` response header. Failed logins, rate-limit hits and permission denials are logged as warnings.

See [`docs/module-8-notes.md`](docs/module-8-notes.md) for the design reasoning behind these choices.

## URL Previews

When a URL is created (or its destination changes), the app enqueues `fetch_preview_task`. The Celery worker sends `POST /preview {"url": ...}` to the **Preview service**, a separate FastAPI app in `preview_service/`, which fetches the page and returns `{"title", "description", "favicon"}`. The worker saves these on the URL.

- **Why a separate service:** it talks to arbitrary, untrusted websites. If one is slow, broken or malicious, only the Preview service is affected, never redirects or the rest of the API. It has no database and no users, and can be scaled or restarted on its own.
- **Why in the background:** creating a link never waits for someone else's website. The preview appears a moment after creation.
- **Parsing:** `<title>`; `<meta name="description">` with `og:description` as a fallback; `<link rel="icon">` with `/favicon.ico` as a fallback. Relative favicon paths are made absolute. Missing fields are `null`.
- **Resiliency:** timeouts, connection errors and `5xx` responses are retried by Celery with exponential backoff and jitter (up to 3 retries, max 60 s wait). A `400` (unsafe or unresolvable URL) is not retried. If every retry fails, the task gives up and the preview fields stay `null`: the URL itself works normally.
- **SSRF protection:** the Preview service only fetches `http`/`https` URLs, resolves the hostname and rejects it if **any** IP is not public (loopback, private, link-local such as the cloud metadata address `169.254.169.254`), follows redirects manually (max 3) and re-checks every hop, and only parses `text/html`. Unsafe URLs get `400`; an unreachable site `502`; a timeout `504`.
- The preview container runs as a non-root user and publishes no port.

## Frontend Integration (CORS)

Browsers block a page on one origin (for example a React app on `http://localhost:5173`) from calling an API on another origin (`http://localhost:8000`) unless the API allows it. The app uses FastAPI's `CORSMiddleware`:

- **Allowed origins** come from the `CORS_ORIGINS` setting (default `["http://localhost:5173"]`, the Vite dev server). Add your frontend's real origin in production. There is no `*` wildcard, because credentials are allowed.
- **Allowed methods:** `GET`, `POST`, `PUT`, `DELETE`. **Allowed headers:** `Authorization`, `Content-Type`.
- For requests with JSON or an `Authorization` header, the browser first sends an `OPTIONS` **preflight**; the API answers with `Access-Control-Allow-Origin` and the real request follows.

Example call from a React app:
```js
const res = await fetch("http://localhost:8000/api/v1/urls", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    Authorization: `Bearer ${accessToken}`,
  },
  body: JSON.stringify({ url: "https://github.com" }),
});
```
(Adjust the body to match the create endpoint's parameters in `/docs`.)

Check it with curl:
```
curl -i -X OPTIONS http://localhost:8000/api/v1/urls -H "Origin: http://localhost:5173" -H "Access-Control-Request-Method: POST"
```
An allowed origin gets `access-control-allow-origin` back; any other origin doesn't. CORS is enforced by browsers only, so it protects users, not the server: authentication is still required for every protected endpoint.

## API Versioning

All API endpoints live under `/api/v1/`, so a future breaking change can ship as `/api/v2/` while existing clients keep working. The redirect `/{short_code}` and the operational endpoints (`/live`, `/ready`, `/health`, `/metrics`) are deliberately unversioned. FastAPI also redirects a trailing-slash path (for example `/api/v1/auth/register/`) to the version without it.

## Deployment Notes

**Server:** the container runs a single worker (`fastapi run --workers 1`). Rate limiting and metrics are kept in memory per process, so the app scales by adding containers rather than workers.

**Health checks:**
- `/live` (liveness): returns `200` while the process is running; it checks no dependencies, so a database or Redis outage never triggers restarts
- `/ready` (readiness): returns `200` if Postgres is reachable, `503` otherwise; a Redis outage is reported as `"degraded"` but keeps the pod ready, since redirects still work from Postgres
- `/health`: the same checks with a per-dependency report, for humans and monitoring

**Kubernetes:** `kubernetes/deployment.yaml` defines a Deployment that uses these endpoints for its startup, liveness and readiness probes, with configuration supplied through a Kubernetes Secret. It hasn't been tested on a cluster yet.

## Known Limitations
- **Access tokens can't be revoked before they expire.** Verification is stateless (signature + expiry only); only refresh tokens are revocable. Short access-token lifetimes are the mitigation
- **Geolocation only works for public IPs.** Local and Docker traffic shows `null` country/city
- **Rate limiting is in-memory and per process.** Fine for a single worker; multiple workers or replicas need a shared store. Redis is already running, so pointing slowapi's storage at it is the planned fix
- **Each click task opens its own database connection.** Celery tasks bridge into the async database layer with `asyncio.run()`, so the worker uses `NullPool` (a fresh connection per task). Fine at this scale; at high volume this causes connection churn, and the fix would be a persistent event loop with a pool per worker process, PgBouncer in front of Postgres, and eventually batching clicks
- **The Celery worker logs in Celery's own text format**, not JSON
- **The main app, worker and Beat containers run as root** (Celery prints a warning about this). The Preview service already runs as a non-root user; adding a `USER` to the main Dockerfile is a planned hardening step
- **Timestamps are naive UTC.** Columns are `DateTime` without time zone, and code uses `datetime.now(UTC).replace(tzinfo=None)`. Planned: migrate to `DateTime(timezone=True)`
- **The first migration assumes a pre-existing `url_table`** (created outside Alembic in an early version), so a brand-new database needs `CREATE TABLE url_table (id int);` before `alembic upgrade head`. Planned fix: `DROP TABLE IF EXISTS`
- **`User.urls` has no ORM cascade yet**, so deleting a user would hit the same `NULL` foreign-key problem fixed for `URL.clicks`. There's no delete-user endpoint today
- **Login timing can reveal registered emails** (password verification is skipped when the email doesn't exist). Planned fix: verify against a dummy hash
- **SSRF: DNS rebinding.** The Preview service resolves and checks a hostname, then httpx resolves it again when connecting. A hostile DNS server could answer differently the second time. The full fix is to connect to the exact IP that was validated
- **The 1 MB limit is applied after download.** The Preview service only parses the first 1 MB, but still downloads the full body; streaming the response and stopping at 1 MB is the planned fix
- **No circuit breaker yet.** A domain that keeps failing is retried for every new URL. Planned: count failures per domain in Redis and skip that domain for a few minutes after repeated failures
- **The Preview service has no automated tests yet** (parser and SSRF checks were tested manually). Planned: pytest with `httpx.MockTransport`
- **A slow `.delay()` can delay a response when Redis is down.** Enqueueing is a synchronous call; when Redis is unreachable, timeouts and DNS failures can hold the request for several seconds. Planned: enqueue off the event loop, plus a circuit breaker
- **The Grafana dashboard isn't provisioned from the repo.** It lives in the `grafana_data` volume; exporting it as JSON into the repo would make it reproducible

## Project Structure
```
src/url_shortener_service/
├── main.py            # lifespan + create_app(): instrumentation, routers, middleware, rate limiter, exception handler
├── settings.py        # Environment-based configuration (incl. ENVIRONMENT, SECRET_KEY)
├── database.py        # Async engine/session, Base, DATABASE_URL / LOCAL_DATABASE_URL, get_db
├── models.py          # User, URL, Click, Tag, RefreshToken: relationships, cascades, indexes
├── queries.py         # Custom async query functions (managers) and aggregation
├── auth.py            # Password hashing, JWT creation/verification, get_current_user
├── rate_limit.py      # slowapi Limiter instance
├── requests.py        # Request models (RegisterRequest, LoginRequest, RefreshRequest, etc.)
├── responses.py       # Response models (SuccessResponse, etc.)
├── redis_client.py    # get_redis dependency and cache invalidation helper
├── celery_app.py      # Celery app (Redis broker) and the Beat schedule
├── tasks.py           # track_click_task, fetch_preview_task (retries), deactivate_expired_urls_task
├── logging_config.py  # dictConfig, JSON formatter, request-ID filter
├── services/
│   ├── url_services.py    # UrlShortenerService (URL business logic, async geolocation)
│   ├── user_services.py   # UserService (register, login, refresh with token rotation)
│   └── tag_services.py    # Tag-related business logic
└── routers/
    ├── health.py          # /live, /ready, /health
    ├── urls.py            # /api/v1/urls..., /api/v1/analytics/{short_code}
    ├── users.py           # /api/v1/auth/register, /login, /refresh
    ├── tags.py            # /api/v1/tags
    └── redirect.py        # /{short_code} (registered last)

preview_service/           # Separate URL Preview microservice
├── app/
│   ├── main.py            # /health, POST /preview (manual redirects, size/content-type checks)
│   ├── parser.py          # BeautifulSoup: title, description, favicon
│   └── security.py        # SSRF checks (scheme, DNS resolution, public IPs only)
├── requirements.txt
└── Dockerfile             # python slim, non-root user, port 8001

alembic/
├── env.py                 # Async migration environment
└── versions/              # Migration history

kubernetes/
└── deployment.yaml        # Deployment with startup, liveness and readiness probes

scripts/
└── profile_list_urls.py   # cProfile target: 50 in-process calls to GET /api/v1/urls

docs/
├── module-8-notes.md      # Background on the async conversion, profiling, monitoring and probes
└── module-9-notes.md      # Preview service, SSRF, retries, versioning and CORS decisions

tests/
└── test_queries.py        # Async pytest coverage for query functions

prometheus.yml             # Prometheus scrape config (target app:8000)
docker-compose.yml         # app, preview, postgres, redis, worker, beat, prometheus, grafana
```

## Docker Build

The `Dockerfile` uses a **multi-stage build**:
- **Builder stage**: installs Poetry and project dependencies
- **Final stage**: copies only the installed packages and app code, leaving Poetry and build tooling out of the shipped image, for a smaller, leaner production image

`.dockerignore` keeps `.env`, virtual environments, caches and `.git` out of the build context, so secrets are never baked into an image layer. The app receives its configuration at runtime through `env_file: .env` in `docker-compose.yml`.

The Preview service has its own small single-stage `preview_service/Dockerfile`: `python:3.12-slim`, dependencies from `requirements.txt` (copied first so the install layer is cached), and a non-root `appuser`. Its Compose healthcheck calls `/health` with Python's `urllib`, since the slim image has no `curl`.