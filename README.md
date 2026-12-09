# ClipStream

A scalable, cloud-native short-video sharing web application (TikTok-style) built for
COM769 *Scalable Advanced Software Solutions*. React frontend, Django REST API, PostgreSQL,
Azure Blob Storage and Azure AI services, packaged with Docker, delivered by GitHub Actions to
Azure Container Apps / Static Web Apps, and additionally orchestrated with Kubernetes.

## Features
- Registration, JWT login (access + refresh tokens), editable profile with statistics
- Video upload **directly from the browser to Azure Blob Storage** (short-lived SAS, Valet Key pattern)
  with progress bar and client-side thumbnail capture
- Vertical feed with autoplay-on-scroll and cursor pagination, video page, likes, comments
- Owner-only edit/delete of videos; comment deletion by comment author or video owner
- **Azure AI Language** – sentiment analysis of every comment
- **Azure AI Vision** – automatic tags, caption and adult/gore moderation of each upload (flagged videos are hidden from other users)
- Health endpoints (`/api/health/`, `/api/health/ready/`) and `X-Instance` header to observe load balancing
- Application Insights telemetry (requests, SQL, outbound calls) when configured

## Architecture

```
Browser ──► Static Web Apps (React SPA)
   ├──► Container Apps: Django REST API (stateless, 0..N replicas, HTTP autoscaling)
   │       ├──► Azure Database for PostgreSQL (metadata, users, likes, comments)
   │       ├──► Azure AI Language / Azure AI Vision
   │       └──► signs SAS URLs
   └──► Azure Blob Storage (video + thumbnail bytes, private container)
GitHub Actions ──(OIDC)──► Azure Container Registry ──► Container Apps
Alternative topology: k3s/AKS — Ingress → Nginx (frontend + reverse proxy) → backend Deployment + HPA
```

### Scalability patterns used
| Pattern / technique | Where |
|---|---|
| Valet Key (SAS) – media bypasses the API tier | `backend/videos/storage.py`, `frontend/src/pages/UploadPage.jsx` |
| Stateless services + horizontal scaling | JWT auth (no server sessions); Container Apps scale rule; Kubernetes HPA |
| Static content hosting / CDN | React build on Static Web Apps; immutable cached assets |
| Keyset (cursor) pagination | `FeedPagination` in `backend/videos/views.py` |
| Denormalised counters with atomic `F()` updates | `like_count`, `comment_count` on `Video` |
| Avoiding N+1 queries | `select_related`, `Exists()` annotation for `liked_by_me` |
| Cache-friendly signed URLs | hour-aligned read SAS in `storage.py` |
| Health Endpoint Monitoring | `backend/config/middleware.py`, probes in `k8s/20-backend.yaml` |
| Graceful degradation | AI calls time out and fall back without breaking uploads/comments |
| Rate limiting | DRF throttles (anon/user/uploads) |
| Persistent DB connections | `DB_CONN_MAX_AGE` |

## REST API (prefix `/api`)
| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/auth/register/` | – | Create account |
| POST | `/auth/token/` · `/auth/token/refresh/` | – | Obtain / refresh JWT |
| GET, PATCH | `/auth/me/` | ✔ | Own account (email, bio) |
| GET | `/users/<username>/` | – | Public profile + video/like totals |
| POST | `/videos/upload-url/` | ✔ | Validate file, return SAS upload URLs |
| GET, POST | `/videos/` | POST ✔ | Feed (`?author=`, cursor pagination) / register uploaded video |
| GET, PATCH, DELETE | `/videos/<id>/` | owner for changes | Video detail / edit / delete |
| POST, DELETE | `/videos/<id>/like/` | ✔ | Like / unlike (idempotent) |
| GET, POST | `/videos/<id>/comments/` | POST ✔ | List / add comment (with sentiment) |
| DELETE | `/comments/<id>/` | ✔ | Delete comment |
| GET | `/health/` · `/health/ready/` | – | Liveness / readiness |

## Repository structure
```
backend/            Django project (config/, accounts/, videos/, tests/), Dockerfile
frontend/           React (Vite) SPA, Nginx config, Dockerfile
k8s/                Kubernetes manifests (namespace, config, deployments, services, HPA, ingress)
loadtests/          Locust load-test scenarios
docs/DEPLOYMENT.md  Step-by-step Azure, CI/CD and Kubernetes deployment guide
.github/workflows/  CI/CD pipeline
docker-compose.yml  Full local stack (Postgres, Azurite, API, frontend)
```

## Run it (any machine with Docker)
```bash
cp .env.example .env               # set PUBLIC_HOST and passwords
docker compose up -d --build
# open http://<PUBLIC_HOST>:8080
docker compose up -d --scale backend=3
```

## Tests
Run automatically by GitHub Actions on every push and pull request. To run them in containers:
```bash
docker run --rm -v "$PWD/backend:/app" -w /app python:3.12-slim \
  sh -c "pip install -q -r requirements-dev.txt && ruff check . && pytest"
docker run --rm -v "$PWD/frontend:/app" -w /app node:22-alpine sh -c "npm install && npm test"
```

## Configuration (environment variables)
| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS` | Core Django settings |
| `DATABASE_URL` | e.g. `postgres://user:pass@host:5432/db?sslmode=require` |
| `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` | Allowed browser origins |
| `AZURE_STORAGE_CONNECTION_STRING` *or* `AZURE_STORAGE_ACCOUNT_NAME` | Blob Storage (key or Managed Identity) |
| `AZURE_STORAGE_CONTAINER`, `AZURE_STORAGE_PUBLIC_URL` | Container name; browser-facing base URL (Azurite) |
| `AZURE_LANGUAGE_ENDPOINT/KEY`, `AZURE_VISION_ENDPOINT/KEY` | Optional AI services |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Optional telemetry |
| `GUNICORN_WORKERS`, `GUNICORN_THREADS`, `DB_CONN_MAX_AGE` | Performance tuning |
| `THROTTLE_ANON`, `THROTTLE_USER`, `THROTTLE_UPLOADS`, `NUM_PROXIES` | Rate limiting |
| `MAX_VIDEO_BYTES`, `MAX_VIDEO_SECONDS` | Upload limits (default 100 MB, 180 s) |

Secrets are supplied by the hosting platform (Container Apps secrets, Kubernetes Secrets,
GitHub Actions secrets) and are never committed.

## Deployment
See **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**.
