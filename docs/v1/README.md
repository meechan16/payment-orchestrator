# Concord Orchestrator

Concord Orchestrator is a production-grade payment orchestration system designed for
correctness-critical financial workflows. It accepts merchant payment requests, routes them
through configurable gateways, handles idempotency and retries, ingests asynchronous webhooks,
and preserves an append-only payment event trail for auditability and reconciliation.

## Why the architecture looks like this

### Control plane vs execution plane

- Control plane owns merchant onboarding, API keys, gateway routing policy, and operational
  configuration.
- Execution plane owns live payment processing, retries, webhooks, reconciliation, and audit
  evidence generation.

This split matters because merchant configuration changes should not contend with latency-sensitive
payment execution. Keeping them separate reduces blast radius and lets you scale execution services
independently.

### High-level system layout

1. Merchant sends `POST /v1/payments` with an idempotency key and API key.
2. FastAPI validates the request, persists a `payment_requests` aggregate in PostgreSQL, records an
   append-only `payment_events` entry, and stores an outbox message transactionally.
3. Outbox publisher sends durable execution messages to SQS after the database commit succeeds.
4. Worker consumes the queue, selects a gateway using merchant routing policy, performs the
   authorization/capture attempt, and persists a transactional state transition.
5. Gateway webhooks arrive asynchronously, are signature-verified and deduplicated, and then
   reconcile the authoritative gateway state back into Concord.
6. Scheduled reconciliation compares internal records with gateway exports and emits discrepancy
   reports plus audit logs to S3.

### AWS mapping

- EC2: runs FastAPI and background worker processes. If one instance fails, Auto Scaling or a
  replacement instance resumes consuming from SQS.
- RDS PostgreSQL: source of truth for payments, state transitions, idempotency fallback, and audit
  records. If RDS is unavailable, payment creation must fail closed to avoid untracked charges.
- ElastiCache Redis: low-latency idempotency coordination and short-lived distributed locks. If
  Redis fails, Concord degrades to the database path with lower throughput but preserved correctness.
- SQS: durable asynchronous execution and retry transport. If workers crash, messages reappear after
  visibility timeout.
- Transactional outbox: closes the crash window between database commit and queue publication.
- S3: immutable storage for audit bundles and reconciliation evidence. If S3 is degraded, execution
  continues but audit artifact upload should be retried and alerted on.
- CloudWatch: centralized logs, metrics, dashboards, and alerts.

### Correctness principles

- Never rely on request-response alone for payment finality. Gateway outcomes may arrive later by
  webhook or reconciliation.
- Treat PostgreSQL as the durable system of record.
- Use append-only events to explain every state transition.
- Design every external interaction as at-least-once and make internal handlers idempotent.
- Fail closed if you cannot safely determine whether a charge occurred.

## Payment state machine

Supported states:

- `CREATED`
- `AUTHORIZED`
- `CAPTURED`
- `FAILED`
- `RETRYING`
- `FAILED_FINAL`

Valid transitions:

- `CREATED -> AUTHORIZED`
- `CREATED -> CAPTURED`
- `CREATED -> FAILED`
- `CREATED -> RETRYING`
- `AUTHORIZED -> CAPTURED`
- `AUTHORIZED -> FAILED`
- `AUTHORIZED -> RETRYING`
- `FAILED -> RETRYING`
- `RETRYING -> AUTHORIZED`
- `RETRYING -> CAPTURED`
- `RETRYING -> FAILED`
- `RETRYING -> FAILED_FINAL`

Invalid transitions, like `CAPTURED -> CREATED` or `FAILED_FINAL -> RETRYING`, are blocked. This
prevents financially impossible histories such as double completion or rollback to a pre-charge
state.

## Idempotency strategy

Duplicate requests happen because merchants retry, networks flap, clients time out, or load
balancers resend traffic. Concord handles this in two layers:

1. Redis `SETNX` reserves the `(merchant_id, idempotency_key)` pair for fast first-writer wins.
2. PostgreSQL stores an `idempotency_records` row with a unique constraint for durability and Redis
   outage fallback.

The database is authoritative. Redis improves latency and reduces hot-key contention; it is not the
only safeguard.

## Retry and failure model

- Queue delivery is at least once.
- Gateway execution retries use bounded exponential backoff.
- Uncertain outcomes, like timeout after the gateway may have charged, move the payment into
  `RETRYING` with reason `UNKNOWN_GATEWAY_OUTCOME`.
- Exhausted retries move the payment to `FAILED_FINAL` and emit a dead-letter or audit record.
- Workers never assume a timeout means failure. They either query status, wait for webhook, or leave
  the payment in a reviewable retry state.

## Use-case walkthroughs

### 1. Normal successful payment

API writes `CREATED`, queues work, worker charges gateway, stores `CAPTURED`, and the merchant sees a
successful terminal state.

### 2. Duplicate request

Second request hits the same idempotency key. Concord returns the original payment record instead of
creating a new charge.

### 3. Gateway timeout after charge

Worker gets a timeout after sending the charge. Concord records a non-terminal event and moves to
`RETRYING`, then awaits status lookup or webhook before finalizing.

### 4. Retry eventually succeeds

A later worker attempt or webhook confirms the payment. Concord transitions from `RETRYING` to
`CAPTURED`.

### 5. Retry exhaustion

After the configured retry ceiling, Concord records `FAILED_FINAL`, publishes to DLQ, and raises an
alert for operations.

### 6. Duplicate webhook

Webhook payload hash or gateway event id is already stored. Concord acknowledges it without applying
the transition twice.

### 7. System crash during processing

If the worker crashes before updating PostgreSQL, SQS redelivers the message. Idempotent execution
guards prevent duplicate side effects.

## Local development

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
python -m concord_orchestrator.bootstrap
uvicorn concord_orchestrator.main:app --reload
```

## Next production steps

- Add Alembic migrations before first deployment.
- Replace mock gateways with provider-specific adapters.
- Add IAM, TLS termination, secrets management, and CloudWatch alarms in infrastructure as code.
