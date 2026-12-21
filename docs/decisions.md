# Decisions

Short records of the choices that shape Concord, newest last. Each says what was decided, why, and what it costs.

### 1. A timeout is not a failure
**Decided:** sort every provider reply into succeeded, declined, failed (provably no money moved) or unknown. Unknown stays with the same provider and the same idempotency key until it answers.
**Why:** a provider that went quiet may already have the money. Failing over at that point is how customers get charged twice. The chaos test flips this one rule and immediately finds double charges.
**Cost:** a provider that never answers again leaves the payment in `requires_review` until a person settles it (decision 8).

### 2. The queue is a Postgres table
**Decided:** jobs live in Postgres and commit in the same transaction as the state change that needs them. Workers claim them with `FOR UPDATE SKIP LOCKED` under a lease. (v1 used an outbox to SQS.)
**Why:** there is never a payment without its job, or a job without its payment. One fewer system to run.
**Cost:** throughput is bounded by Postgres. The load test peaked at 174 payments a second on one small VM, far more than this project needs.

### 3. Idempotency keys commit with the work
**Decided:** the key, the work and the saved response go in one transaction. Duplicates wait on the primary key and replay the saved response.
**Why:** there is no window where the key exists but the work doesn't, or the reverse. Redis is never involved (v1's mistake).
**Cost:** keys expire after 24 hours (decision 6). After that, a reused key counts as a new request, as with most payment APIs.

### 4. Redis is optional
**Decided:** the cache, rate limits and circuit breakers degrade to "off" when Redis fails or is not configured.
**Why:** an accelerator must not be able to stop payments.
**Cost:** without Redis there is no rate limiting and no circuit breaking. The `RedisDegraded` alert says so.

### 5. Migrations run as their own step
**Decided:** Alembic, run by `python -m app.migrate` before the API and workers start. Those processes refuse to run against an older schema.
**Why:** several replicas booting at once must not race to change the schema, and a forgotten migration should fail loudly at start-up, not halfway through a payment.
**Cost:** one more step per deploy. The free demo folds it into start-up (`MIGRATE_ON_START`), still under an advisory lock.

### 6. Delete only what isn't the record
**Decided:** a cleanup task removes finished jobs after 7 days and idempotency keys after 24 hours. Payments, attempts, refunds, events, webhooks and the ledger are kept forever.
**Why:** queues and keys grow without bound, but the money trail is the product.
**Cost:** old job error messages disappear after a week. The payment's events keep what matters.

### 7. Stripe in test mode only
**Decided:** the Stripe adapter refuses live keys. Each attempt is one PaymentIntent, created and confirmed in one call, with the attempt id as Stripe's idempotency key.
**Why:** it shows a real provider integration without the legal and safety weight of real money. Stripe's 24-hour idempotency matches decision 1 exactly.
**Cost:** payments that need 3-D Secure are declined, because no customer is there to complete it.

### 8. People settle what machines can't
**Decided:** a review screen where an operator marks a stuck payment succeeded or failed, with a note. The decision then flows through the same ledger and webhook path as a provider's answer.
**Why:** after a timeout, only the provider knows the truth. Automating a guess would break decision 1.
**Cost:** the review screen uses one shared admin token, with no per-person accounts.

### 9. Webhook URLs must be public
**Decided:** merchant webhook URLs must be https and resolve to public addresses. This is checked when a URL is saved and again before every delivery.
**Why:** otherwise a merchant could make Concord call its own internal services or the cloud metadata endpoint (SSRF).
**Cost:** a short window between the DNS check and the connection remains. Closing it fully needs connecting to the checked IP while keeping TLS hostname checks.

### 10. The free demo runs in one process
**Decided:** on Render's free plan, the API, the worker threads and the mock providers share one process. Neon provides Postgres and Upstash provides Redis.
**Why:** it needs no card and no server upkeep. None of the guarantees depend on process boundaries: leases, idempotency keys and database constraints work the same.
**Cost:** it sleeps after 15 idle minutes and wakes in about a minute, and there is no public Grafana. Grafana runs locally with `docker compose --profile observability up`.
