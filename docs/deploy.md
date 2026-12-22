# Deploying the free live demo

The live demo runs on three free plans, and none of them asks for a card:

| Piece | Service | Free plan limits that matter here |
|---|---|---|
| API, workers and mock providers, in one process | [Render](https://render.com) web service | 512 MB and 0.1 CPU. Sleeps after 15 minutes without traffic, then takes about a minute to wake. 750 hours a month. |
| Postgres | [Neon](https://neon.tech) | 100 compute-hours a month, 1 GB of storage. Suspends after 5 idle minutes. |
| Redis (optional) | [Upstash](https://upstash.com) | 500,000 commands a month, 250 MB |

Render's free plan allows one web service and no background workers or pre-deploy commands, so the demo runs in **one-process mode** (`python -m app.serve`):

- `EMBEDDED_WORKER=true` runs the job threads and the cleanup task inside the API process.
- `EMBEDDED_MOCKS=true` serves the pretend providers and the merchant's shop at `/_mocks`.
- `MIGRATE_ON_START=true` runs the migrations before the server starts. Several copies starting at once is still safe, because the migration takes an advisory lock.

The guarantees are unchanged. Jobs are still claimed from Postgres under a lease, so a payment in flight when Render puts the service to sleep is picked up again when it wakes. CI runs this mode on every pull request.

Measured in a container held to Render's limits (512 MB, 0.1 CPU): about 90 MB of memory, and 19 seconds from start to ready.

## Steps

1. **Neon.** Create a project in AWS Asia Pacific (Singapore), or whichever region you pick for Render. On the dashboard, open *Connect*, turn **off** *Connection pooling*, and copy the connection string. It looks like `postgresql://user:pass@ep-....ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
   - Use the direct string, not the `-pooler` one. Migrations and cleanup hold session-level advisory locks, which transaction pooling would break.
2. **Upstash** (optional). Create a Redis database in the same region and copy its `rediss://` URL.
   - You can skip this step. With `REDIS_URL` empty, the cache, rate limit and circuit breakers simply switch off, and payments carry on.
3. **Render.** Click the button below, or go to *New → Blueprint* and pick this repository. Render reads `render.yaml`.
   - Paste the two URLs when it asks for `DATABASE_URL` and `REDIS_URL`.
   - Render generates every other secret.

   [![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/meechan16/payment-orchestrator)

4. **Check it.** Open `https://<your-service>.onrender.com`. The first request after a sleep takes about a minute.
   - Press *Create 25* on the dashboard.
   - `/readyz` should say `{"status":"ok","postgres":"up","redis":"up"}`.
5. **Admin.** Copy `ADMIN_TOKEN` from the service's *Environment* tab in Render, then open `/admin`.

Render redeploys `main` by itself, once CI has passed (`autoDeployTrigger: checksPass`).

## What is public on the demo

| What | Who can use it |
|---|---|
| The dashboard, fault switches and demo API key | Anyone. That is the point of the demo. The key only reaches the mock providers and the demo merchant, and the demo merchant cannot change its webhook URL. |
| `/admin` | Only with the generated `ADMIN_TOKEN`. |
| `/metrics` | Only with the generated `METRICS_TOKEN`. |
| Stripe | Off. To turn it on, set `PROVIDERS=atlas,birch,stripe` and a **test** `STRIPE_SECRET_KEY`. The app refuses live keys. |

## Running it bigger

One process is a free-plan compromise. With more room, run the same image three ways, as `docker-compose.yml` does:
- `python -m app.migrate` once per deploy;
- the API (`python -m app.serve`) behind a load balancer;
- as many `python -m app.worker` processes as the queue needs.

The `queue_oldest_ready_job_age_seconds` metric tells you when to add workers.
