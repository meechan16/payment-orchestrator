# Payment orchestrator

[![CI](https://github.com/meechan16/payment-orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/meechan16/payment-orchestrator/actions/workflows/ci.yml)

This is version 2 of **Concord**, a payment orchestration system I started designing in December 2025.

Takes a payment request, gets it through one of several payment providers, and never charges the customer twice, even when providers time out, workers die, or the client sends the same request again.

Python, FastAPI, PostgreSQL, Redis, Docker, with Stripe in test mode. The other providers and the merchant are mocks that you can break on purpose; no real money is involved.

**Live demo: [concord-gely.onrender.com](https://concord-gely.onrender.com)** (runs free on Render, Neon and Upstash in Singapore; [deploy your own in a few minutes](docs/deploy.md)). It sleeps when idle, so the first visit takes about a minute. [`/readyz`](https://concord-gely.onrender.com/readyz) shows Postgres and Redis status.

### Two-minute demo (with voiceover)

[![Demo: breaking providers on purpose while Concord keeps every payment correct. Click to watch with sound.](docs/demo/demo-preview.gif)](docs/demo/concord-demo.mp4)

**[▶ Watch the full demo with narration](docs/demo/concord-demo.mp4)** (2 min, MP4). It shows double-clicked payments, a provider that takes the money and loses the reply, a provider outage with failover, failing merchant webhooks, and a payment settled by hand on the review screen. The voice is AI-generated ([Kokoro](https://github.com/hexgrad/kokoro)); how it was made is in [docs/demo](docs/demo/README.md).

![Dashboard](dashboard.png)

## Run it

```bash
docker compose up --build
```

Open http://localhost:8000. Press **Send 25**, then set provider atlas to "Takes the money, loses the reply" and send more. Click a payment to see every step it took. API docs are at http://localhost:8000/docs.

```bash
curl -X POST localhost:8000/v1/payments \
  -H "Authorization: Bearer sk_demo" -H "Idempotency-Key: order-1" -H "Content-Type: application/json" \
  -d '{"amount": 49900, "currency": "INR", "payment_method": "pm_card"}'
```

Run it twice: the second reply is the same payment, with an `Idempotent-Replayed: true` header.

## How a payment moves

```mermaid
flowchart LR
    M[Merchant] -- "POST /v1/payments<br/>Idempotency-Key" --> API
    API -- "one transaction:<br/>payment + key + job" --> PG[(Postgres<br/>source of truth)]
    API -. "cache, rate limit,<br/>breakers (optional)" .-> R[(Redis)]
    W[Workers] -- "claim job under a lease<br/>(FOR UPDATE SKIP LOCKED)" --> PG
    W -- "attempt id as the<br/>provider's idempotency key" --> P1[atlas / birch mocks]
    W --> S[Stripe test mode]
    W -- "signed webhooks,<br/>at least once" --> M
    O[Operator] -- "/admin: keys,<br/>review screen" --> API
    PG -. "/metrics" .-> PR[Prometheus + Grafana]
```

```
client ── POST /v1/payments ──> API ── one transaction ──> Postgres: payment + idempotency key + job
                                 └── 202 right away

worker ── claims the job ──> writes down the attempt ──> calls the provider ──> saves the answer
                                                                                 + ledger + webhook job
```

```
created ──> processing ──> succeeded ──> partially_refunded ──> refunded
   │            ├──────> failed
   ├─> canceled └──────> requires_review ──> succeeded or failed
   └─> failed (expired before any provider was available)
```

## The decisions that matter

**A timeout is not a failure.** If a provider goes silent, it may already have the money. Trying another provider at that point is how double charges happen. So every reply is sorted into four outcomes (`app/providers.py`):

| Outcome | Example | What happens |
|---|---|---|
| succeeded, declined | 200, 402 | Final |
| failed | Connection refused, "not processed" | No money moved, so fail over to another provider |
| unknown | Timeout, dropped connection, 5xx | Ask the **same** provider again with the **same** key until it answers |

Once a send is unknown, a later "not processed" does not clear it, because it only describes the later send.

**The attempt is written before the call.** Its id is the provider's idempotency key. If a worker dies mid-call, the next one finds the open attempt and repeats it safely.

**The database is the last line of defence.** A partial unique index allows one attempt per payment that is pending, unknown or succeeded. A bug in the code cannot open a second one.

**The queue is a Postgres table.** The job commits in the same transaction as the payment, so there is never a payment without a job or a job without a payment. Workers claim with `FOR UPDATE SKIP LOCKED` under a lease. When a worker dies, the lease runs out and another takes over.

**Idempotency keys commit with the work.** Fifty simultaneous copies of a request all insert the same key. One wins; the rest wait on the primary key and replay its response. The same key with a different body gets a 422.

**Redis can disappear.** It holds the payment cache, rate limits and circuit breakers. If it goes down, all three switch off and payments continue. Cached payments carry a version, so a slow reader cannot overwrite a newer one.

**Webhooks arrive at least once.** They are signed with HMAC-SHA256 and a timestamp, and retried with backoff. The merchant drops repeated event ids. Order is not guaranteed; use `data.version`.

**Money is kept in a double-entry ledger.** Each charge or refund writes two rows, and a database trigger rejects any transaction that does not sum to zero. Amounts are integers in minor units.

## Tests

Needs Postgres and Redis on localhost, a user `pay` with password `pay`, and a database `pay_test` it owns. The tests and the chaos run wipe `pay_test`.

```bash
pip install -c requirements.lock -r requirements-dev.txt
python -m pytest                      # 92 tests (2 more run with stripe-mock or a Stripe test key)
python scripts/chaos.py 1000 60       # 1,000 orders over 60 seconds of chaos
ruff check . && mypy                  # lint and type check
```

CI (`.github/workflows/ci.yml`) runs all of this on every pull request: lint and types, migrations up, down and up again, the tests, a 300-order chaos run, and a `docker compose` smoke test that pushes a payment through the built image.

The chaos run starts real API, worker and provider processes. It sends every order twice, breaks providers at random and kills workers with SIGKILL. Then it compares the providers' own books with ours. One recorded run:

```
1000 orders, each sent twice. 59 workers killed. Final: {'succeeded': 949, 'failed': 51}
1150 provider attempts, 2399 sends. Webhooks: 1062 events, 1218 deliveries
PASS  no customer charged twice
PASS  every charge taken is recorded as succeeded
(and 5 more checks, all passing)
```

Most failures there are cards that were meant to be declined (1 in 20). Change `unknown` to `failed` in `app/providers.py` and the run fails with double charges.

## Running it for real

One image, three commands. Run the migration once per deploy, then start as many API and worker processes as you like.

| Role | Command |
|---|---|
| Migrate | `python -m app.migrate` |
| API | `python -m app.serve` (the image's default; listens on `$PORT`) |
| Worker | `python -m app.worker` |

The API and workers refuse to start against a database that is behind the code, and point you at the migrate command. Schema changes are Alembic revisions in `migrations/versions/`. A database created before Alembic is adopted automatically on its first migrate.

The free live demo can't run separate processes, so it runs all three in one: see [docs/deploy.md](docs/deploy.md).

Settings come from the environment (`app/config.py`). With `APP_ENV=production` the processes refuse to start with the placeholder passwords from `docker-compose.yml`, and `DEMO_MODE` needs its own `DEMO_API_KEY` and `DEMO_WEBHOOK_SECRET`. Whenever `DEMO_MODE` is off, the demo merchant is switched off, so its well-known key stops working even on a database that was once used for a demo. Dependencies are pinned in `requirements.lock`.

## Operating it

```bash
docker compose --profile observability up --build   # adds Prometheus on :9090 and Grafana on :3000
```

![Grafana dashboard during the load test](docs/img/grafana.png)

**Logs** are one JSON object per line (`LOG_FORMAT=text` for a terminal). Every line written while handling a request carries its `request_id` (taken from `X-Request-Id` or generated, and sent back in the response). Every line from a worker carries the job and the `payment_id`. So `grep pay_…` follows one payment from the API through every provider call and webhook.

**Metrics.** The API serves `/metrics` (set `METRICS_TOKEN` to require a bearer token); each worker serves its own on port 9200. Besides request rates and latencies by route, they count payment status changes, provider calls by outcome and latency, jobs by result, webhook deliveries and Redis fallbacks. The API also reads the queue depth, the oldest waiting job, payments in `requires_review` and dead webhooks straight from Postgres at scrape time.

**Alerts** (`ops/prometheus/alerts.yml`, checked by `promtool` in CI): a worker or the API down, jobs waiting over a minute, payments stuck in review, over 20% unknown outcomes from one provider, dead webhooks, over 5% API errors, and Redis failing.

**Health.** `/livez` only says the process is up. `/readyz` (also `/health`) returns 503 when Postgres is unreachable and reports Redis as `degraded` rather than failing, because everything falls back without it. Workers touch a heartbeat file on every loop, which the compose health check watches.

**Cleanup.** Every 5 minutes one worker (by advisory lock) deletes finished jobs older than 7 days and idempotency keys older than 24 hours, in small batches. After 24 hours a reused key counts as a new request, as with most payment APIs. Payments, attempts, refunds, events, webhooks and the ledger are never deleted. All three numbers are settings.

### Load test

```bash
RATE_LIMIT=100000 docker compose up --build -d
locust -f loadtest/locustfile.py --host http://localhost:8000 --headless -u 50 -r 10 -t 90s
```

50 simulated merchants for 90 seconds against the compose stack (one API process, two workers, everything on one 4-core VM):

| | Requests | Failures | Median | p95 | p99 |
|---|---|---|---|---|---|
| `POST /v1/payments` | 18,163 | 0 | 39 ms | 110 ms | 160 ms |
| `GET /v1/payments/{id}` | 7,894 | 0 | 25 ms | 81 ms | 120 ms |

About 290 requests a second in total. One in seven creates repeated an earlier key, so 15,580 distinct payments were made, and all 15,580 succeeded. The workers kept up at a peak of 174 payments a second, and no job waited longer than 1.3 seconds. The default `RATE_LIMIT` of 100 requests a second per merchant would otherwise answer most of this with 429.

## Stripe

Besides the two mock providers, Concord can route payments to Stripe in test mode (`app/stripe_provider.py`). Each attempt is one PaymentIntent, created and confirmed in a single call, with the attempt id as Stripe's `Idempotency-Key`. Stripe replays its first answer to any resend with the same key for 24 hours, which is the same "ask the same provider again with the same key" rule the mocks follow, so a timeout still never turns into a second charge.

Stripe's replies sort into the same four outcomes: `succeeded`; a 402 card error is `declined` (keeping Stripe's decline code); a 400, 401, 403 or 404 that isn't an idempotency error proves nothing happened, so it is `failed` and fails over; a timeout, a 409, a 429, a 5xx or a PaymentIntent still `processing` is `unknown` and stays with Stripe. Payments that would need 3-D Secure or a redirect are declined, because no customer is there to complete them.

```bash
PROVIDERS=atlas,birch,stripe STRIPE_SECRET_KEY=sk_test_... docker compose up --build
```

The demo tokens `pm_card` and `pm_declined` map to Stripe's test cards. The app refuses to start with a live key. CI checks every request against [stripe-mock](https://github.com/stripe/stripe-mock), and runs a real test-mode charge, replay, decline and refund when the repository has a `STRIPE_TEST_SECRET_KEY` secret.

## Merchants, keys and the review screen

Set `ADMIN_TOKEN` to turn on the operator API under `/admin` (it answers 404 otherwise):

```bash
curl -X POST localhost:8000/admin/merchants -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" -d '{"name": "Acme", "webhook_url": "https://acme.example/hooks"}'
python -m app.manage create-merchant Acme --webhook-url https://acme.example/hooks    # the same, without the API
```

API keys are 256 random bits, shown once, stored only as a SHA-256 hash, and a merchant can hold several. To rotate, create a new key (`POST /admin/merchants/{id}/api-keys`), move the client over, then revoke the old one (`POST /admin/api-keys/{id}/revoke`). Each key records when it was last used. A disabled merchant's keys all stop at once.

![The review screen](docs/img/review.png)

`/admin` in a browser is the review screen for payments stuck in `requires_review`. An operator checks the provider's own dashboard, then marks the payment as succeeded or failed with a note. That closes the open attempt so workers stop asking, posts the ledger entries and sends the merchant's webhook exactly as a provider's answer would, and records the note in the payment's events. "Ask the provider again now" skips the remaining backoff.

## Security

- **Webhook URLs (SSRF).** A merchant sets its own with `PUT /v1/webhook-endpoint`. URLs must be https and resolve only to public addresses: loopback, private ranges, link-local (including cloud metadata at 169.254.169.254) and IPv4-mapped IPv6 forms of those are refused. The check runs again before every delivery, because DNS can change after a URL is saved. `ALLOW_PRIVATE_WEBHOOKS` (on only in development, refused in production) lets everything run on one machine. The demo merchant's key is public, so it cannot move its webhook.
- **Requests.** Bodies over 64 KB get a 413, including chunked bodies that never state a length. Every response carries `nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`; API responses are `no-store`; production adds HSTS. The admin page has a strict Content-Security-Policy.
- **Secrets.** API keys and the admin token are compared in constant time or by hash. Production refuses placeholder passwords, a short `ADMIN_TOKEN`, a live Stripe key and private webhooks. See `.env.example`.

## API

| | |
|---|---|
| `POST /v1/payments` | Create. Needs `Idempotency-Key` |
| `GET /v1/payments`, `GET /v1/payments/{id}` | List, read |
| `GET /v1/payments/{id}/events` | Full timeline |
| `POST /v1/payments/{id}/cancel` | Only before the first attempt |
| `POST /v1/payments/{id}/refunds` | Full or partial. Needs `Idempotency-Key` |
| `GET /v1/refunds/{id}` | Read a refund |
| `GET /v1/webhook-deliveries` | Filter by `status` |
| `POST /v1/webhook-deliveries/{id}/redeliver` | Send again |
| `PUT /v1/webhook-endpoint` | Set or clear this merchant's webhook URL |
| `POST /admin/merchants`, `GET /admin/merchants` | Create (returns the first key once), list with keys |
| `POST /admin/merchants/{id}/api-keys`, `POST /admin/api-keys/{id}/revoke` | Rotate keys |
| `POST /admin/merchants/{id}/disable`, `.../enable` | Switch a merchant off or on |
| `GET /admin/payments?status=requires_review` | Payments waiting for a person |
| `POST /admin/payments/{id}/resolve`, `.../recheck` | Settle by hand, or ask the provider again now |

## Where to look

| File | What it does |
|---|---|
| `app/main.py` | API, auth, idempotency |
| `app/processor.py` | Charging and refunding. Start here |
| `app/providers.py` | Provider calls, outcomes, routing |
| `app/states.py` | State machine |
| `app/jobs.py`, `app/worker.py` | Queue and workers |
| `app/webhooks.py` | Signing and delivery |
| `app/cache.py` | Cache, rate limit, circuit breaker |
| `app/stripe_provider.py` | Stripe test-mode adapter |
| `app/merchants.py`, `app/admin.py` | Merchants, API keys, webhook URL checks, operator API |
| `migrations/versions/` | Schema and database guards, as Alembic revisions |
| `app/config.py` | Settings and the startup safety checks |
| `app/observability.py` | JSON logs and metrics |
| `app/maintenance.py` | Cleanup of old jobs and idempotency keys |
| `ops/` | Prometheus config, alert rules and the Grafana dashboard |

## History

| When | What | Where |
|---|---|---|
| Dec 2025 | Problem statement, guarantees and first design (planned in Java and Spring Boot) | `docs/prd.md`, `docs/design.md`, `docs/design-notes.md` |
| Mar 2026 | v1 in Python: FastAPI, SQLAlchemy, a transactional outbox to SQS, mock gateways | commit `8614707`, notes in `docs/v1/` |
| Dec 2026 | v2: a rewrite that fixes v1's correctness bugs and adds failover, refunds, webhooks, a ledger and a chaos test | commit `3bd89a5` |
| Dec 2026 | Production work: Alembic, CI, logs, metrics, alerts, cleanup, load test, Stripe, API keys, review screen, SSRF guard, free deployment | pull requests #1, #5, #7 and the deployment one; why in `docs/decisions.md` |

v1 got the big ideas right: Postgres as the source of truth, an outbox, never treating a timeout as a failure. Running it showed four places where it broke those rules:

- **A second timeout crashed the worker.** The state machine had no move from `RETRYING` back to `RETRYING`, so the second unclear answer raised an error and the queue message was never deleted.
- **A redelivered message charged again.** The worker never checked whether a payment was already finished before calling the gateway.
- **A late webhook was refused.** A "captured" webhook for an already captured payment raised an error, so the gateway would keep resending it.
- **Redis was a hard dependency.** The idempotency check called Redis with no fallback, although the design said it would fall back to the database.

v2 swaps SQS for a Postgres job table, so the job and the state change commit together, and adds the chaos test that would have caught all four.

## What it does not do

- **Live money.** Stripe runs in test mode only. Another provider needs an adapter like `app/stripe_provider.py`, and it must support idempotency keys, or the timeout guarantee does not hold.
- **3-D Secure and redirects.** Payments that need a customer present are declined.
- **Cards.** It only handles provider tokens. Storing card numbers brings PCI DSS rules.
- **Operator accounts.** `/admin` has one shared token, not per-person logins or an audit of who clicked what beyond the note.
- **Demo mode.** `DEMO_MODE` exposes fault switches and the demo API key by design.
