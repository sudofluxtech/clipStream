# ClipStream

A scalable, cloud-native short-video sharing application on Microsoft Azure, built for COM769 *Scalable
Advanced Software Solutions*.

**Stack:** React · FastAPI · Azure Web App for Containers · Azure Cosmos DB for NoSQL · Blob and Queue Storage ·
Azure Container Apps · Azure AI · Docker · Bicep · GitHub Actions

## How it works

```
Browser ──► Azure Web App (React files served by Nginx)
   ├─ HTTPS + JWT ─► Azure Web App: stateless FastAPI (1–N instances) ─► Cosmos DB for NoSQL
   │                        │ sends job
   │                        ▼
   │                 Queue Storage ─► worker on Container Apps (0–3, scaled by queue length)
   │                                    ├─ FFmpeg: validation and thumbnail
   │                                    └─ Azure AI: tags, moderation, comment sentiment
   └─ signed URL ──► Blob Storage (private; the API never handles video bytes)
```

1. The API gives the browser a signed link that can create one file, for 15 minutes.
2. The browser uploads the video directly to Blob Storage.
3. The API checks the stored file, saves the video as `processing` and queues a job (`202 Accepted`).
4. A worker validates the file, makes the thumbnail, runs AI analysis and marks it `ready`.

## Scalability and resilience patterns

| Pattern | Where |
|---|---|
| Valet key: media bypasses the API | `backend/app/storage.py` |
| Stateless service, horizontal scale-out | JWTs in `backend/app/security.py`; no sessions or local files |
| Queue-based load levelling, competing consumers | `backend/app/jobqueue.py`, `worker.py`; queue rule in `infra/apps.bicep` |
| Asynchronous request-reply | `202 Accepted`, then polling in `frontend/src/pages/VideoPage.jsx` |
| Idempotent jobs, retry with back-off, poison queue | `backend/app/jobs.py`, `worker.py` |
| Reconciliation of lost jobs and orphaned files | `backend/app/reconcile.py`, hourly |
| Atomic counters through transactional batch | `set_like`, `add_comment` in `backend/app/store.py` |
| Optimistic concurrency (ETag) | `update_user` in `backend/app/store.py` |
| Keyset pagination, point reads, denormalised authors | `backend/app/store.py` |
| Health endpoint monitoring | `/api/health/` (alive), `/api/health/ready/` (database reachable) |
| Graceful degradation | `backend/app/ai.py`: the app works without Azure AI |

## Cosmos DB design

| Container | Partition key | Items | Reason |
|---|---|---|---|
| `users` | `/id` (username) | user; email reservation | Sign-in is one point read; uniqueness needs no query |
| `videos` | `/videoId` | video, its likes, its comments | A like and its counter change in one transaction; comments come from one partition |

**Trade-offs.** The global feed must query across partitions, which costs more RUs as data grows. One extremely
popular video is a potential hot partition, because all its likes update one item. Partitioning by author would make
profile pages cheaper, but every lookup by video ID would then also need the author.

Every API response reports its measured database cost in `X-Request-Charge`, and the replica that answered in
`X-Instance`.

## Run it

```bash
docker compose up -d --build --scale api=2       # then open http://localhost:8080
```
This uses Microsoft's local emulators, so it needs no Azure account.

## Tests

GitHub Actions runs all of these on every push:
- API tests against a **real Cosmos DB emulator**, plus unit tests for the worker, security and AI code
- Frontend tests and production build, and Bicep validation
- The full stack in Docker: a real video from upload to playback with two API replicas, and (in a parallel job)
  recovery after stopping the worker and killing a replica

`scripts/smoke_test.py` runs the same end-to-end check against any deployment. Load tests are in `loadtests/`.

## API

Interactive documentation: `/api/docs`.

| Method | Path (prefix `/api`) | Login | Purpose |
|---|---|---|---|
| POST | `/auth/register/`, `/auth/token/`, `/auth/token/refresh/` | – | Account and tokens |
| GET, PATCH | `/auth/me/` | ✔ | Own account |
| GET | `/users/<username>/` | – | Public profile and totals |
| POST | `/videos/upload-url/` | ✔ | Signed upload link |
| GET, POST | `/videos/` | POST | Feed (`?author=`, `?cursor=`); register an upload |
| GET, PATCH, DELETE | `/videos/<id>/` | owner to change | One video |
| POST, DELETE | `/videos/<id>/like/` | ✔ | Like or unlike (idempotent) |
| GET, POST | `/videos/<id>/comments/` | POST | Comments |
| DELETE | `/comments/<id>/` | ✔ | By its author or the video's owner |

## Repository

```
backend/app/     API, worker and shared code (one Dockerfile, two images)
backend/tests/   automated tests
frontend/        React site
infra/           foundation.bicep (run once), apps.bicep (run by the pipeline)
loadtests/       Locust scenarios
scripts/         end-to-end smoke test
k8s/             optional Kubernetes manifests, kept for comparison; not deployed or tested by the pipeline
docs/            deployment guide
```

Settings are environment variables, listed in `backend/app/config.py`. Deployment: **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)**.

## Known limitations

- One quality level: no transcoding, adaptive streaming or CDN.
- Rate limits are counted per process, not across replicas.
- Tokens cannot be revoked before they expire, and email addresses are not verified.
- The website and API share one Web App plan, so they scale together. Static Web Apps would separate them, but it is not
  available in the regions this student subscription allows.
- One region: replicas survive an instance failure, not the loss of the region.
