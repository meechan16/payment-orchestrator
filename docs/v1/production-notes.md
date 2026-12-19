# Concord Production Notes

## Reliability decisions

- PostgreSQL is the source of truth. If the database is unavailable, payment creation should fail
  rather than accept a request that cannot be durably tracked.
- Redis is an accelerator, not a correctness dependency. The system must continue safely when Redis
  is degraded by falling back to the database uniqueness path.
- SQS is used because payment execution should be decoupled from merchant request latency and should
  survive worker crashes.
- Webhooks are treated as advisory-but-important. They can finalize uncertain outcomes, but every
  handler must be deduplicated because providers deliver them at least once.

## Common mistakes to avoid

- Treating a gateway timeout as a definitive failure.
- Updating payment state in-place without writing an immutable event record.
- Letting idempotency live only in Redis.
- Assuming webhooks arrive once or in order.
- Coupling merchant-facing latency to gateway round-trips.

## What to harden next

- Add Alembic migrations and bootstrap seed data for merchants and API keys.
- Move worker startup into a separate process image or entrypoint.
- Add CloudWatch metrics for `payment_attempt_total`, `payment_transition_total`,
  `webhook_duplicate_total`, and `reconciliation_mismatch_total`.
- Add alerting on queue age, retry exhaustion, webhook signature failures, and reconciliation
  mismatches.
