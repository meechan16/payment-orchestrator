# Concord Orchestrator — Design Notes

## Design Philosophy
Concord treats payments as state machines, not API calls. Each payment progresses through explicit, well-defined states, ensuring correctness under retries, failures, and partial system outages.

Correctness and reliability are prioritized over feature velocity.

---

## Why Java?
- Strong typing for state-heavy systems
- Mature ecosystem for concurrency and transactions
- Excellent tooling (IntelliJ, Spring)
- Industry-standard for backend infrastructure

---

## State Management
Payment-related entities will use explicit state transitions rather than boolean flags. Invalid transitions must be prevented at both the application and database levels.

---

## Failure Handling
Failures are considered first-class events:
- Network timeouts
- Gateway partial success
- Duplicate webhook delivery
- Database commit failures

Each failure must be:
- Observable
- Recoverable where possible
- Logged with sufficient context

---

## Idempotency Strategy
Idempotency keys will be enforced at the API boundary and persisted to ensure consistency across restarts and retries.

---

## Gateway Abstraction
All gateway-specific logic will live behind adapter interfaces. The core orchestration logic must remain unaware of gateway-specific implementation details.

---

## Open Questions / Future Considerations
- Retry backoff strategies
- Multi-region deployment
- Exactly-once webhook processing
- Event-driven architecture (Kafka/SQS)
