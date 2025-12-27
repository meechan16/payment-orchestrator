# Concord Orchestrator — Product Requirements Document (PRD)

## 1. Problem Statement
Merchants integrating online payments face fragmentation across multiple payment gateways, inconsistent APIs, unreliable failure handling, and complex reconciliation logic. Each gateway behaves differently under retries, failures, and partial success, leading to fragile systems and incorrect payment states.

Concord Orchestrator provides a unified, gateway-agnostic payment interface that enforces idempotency, guarantees state consistency, and safely handles failures through deterministic retries and transparent error handling.

---

## 2. Target Users
### Primary Users
- Backend engineers at:
    - E-commerce platforms
    - SaaS products
    - Subscription-based services

### Non-Users (Explicit)
- End customers
- No-code or low-code users
- Data analysts seeking dashboards without correctness guarantees

---

## 3. Core Guarantees
Concord must always provide the following guarantees:

1. **Idempotency**
    - Duplicate requests with the same idempotency key must yield the same outcome.
2. **State Consistency**
    - A payment must never exist in an ambiguous or contradictory state.
3. **Gateway Agnosticism**
    - Business logic must remain independent of any specific payment gateway.
4. **Failure Transparency**
    - All failures must be explicit, traceable, and observable.
5. **Deterministic Retries**
    - Retries must be controlled, bounded, and predictable.

---

## 4. Functional Requirements (v1)
- Create and manage payment intents
- Route payments to configured gateways
- Track payment attempts and gateway responses
- Handle retries and gateway failures safely
- Process asynchronous webhooks
- Support refunds (basic)

---

## 5. Non-Goals (v1)
- Fraud detection or risk scoring
- Storage of sensitive card data
- Advanced analytics dashboards
- ML-based routing or optimization
- End-user payment UI

---

## 6. Success Criteria
- No duplicate charges under retries
- Clear, auditable payment state transitions
- Ability to swap gateways without modifying core logic
- Local and cloud deployability
