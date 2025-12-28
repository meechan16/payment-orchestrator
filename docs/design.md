# Concord Orchestrator — System Design

## 1. Overview

Concord is a **payment orchestration system** that sits above multiple payment gateways
(e.g., Stripe, Razorpay) and provides merchants with a single, consistent, failure-safe
payments interface.

Gateways are responsible for **payment execution**.
Concord is responsible for **decision-making, coordination, and correctness**.

Concord does **not** move money, talk to banks, or handle compliance.
It orchestrates how gateways are used together.

---

## 2. Design Goals

### Primary Goals
- Single global source of truth for payment state
- Cross-gateway idempotency and retry safety
- Deterministic behavior under failures
- Gateway-agnostic orchestration
- Horizontal scalability

### Non-Goals
- Acting as a payment gateway or PSP
- Handling PCI / card storage
- Fraud detection or risk scoring
- End-user payment UI
- ML-based routing (v1)

---

## 3. High-Level Architecture

Merchant Backend
↓
Concord API (Spring Boot)
↓
Orchestration Layer
├─ State Machine
├─ Decision Engine
├─ Idempotency Manager
↓
Gateway Adapters
├─ Stripe Adapter
├─ Razorpay Adapter
↓
External Gateways

---

## 4. Infrastructure Layout

- Load Balancer (ALB / Nginx)
- EC2 / VM-based stateless Concord services
- PostgreSQL as the source of truth
- Redis for idempotency, locks, gateway health, webhook deduplication

---

## 5. Payment State Machine

States:
- CREATED
- ATTEMPTING
- AUTHORIZED
- CAPTURED (terminal)
- FAILED (terminal)
- UNKNOWN
- REFUNDED (terminal)

Allowed transitions:
- CREATED → ATTEMPTING
- ATTEMPTING → AUTHORIZED | FAILED | UNKNOWN
- AUTHORIZED → CAPTURED | FAILED
- UNKNOWN → ATTEMPTING | CAPTURED | FAILED
- CAPTURED → REFUNDED

Illegal transitions:
- CAPTURED → ATTEMPTING / FAILED
- FAILED → ATTEMPTING
- REFUNDED → any

---

## 6. Concurrency & Idempotency

- API-level idempotency keys
- Distributed locks per payment intent
- Database-enforced state transitions

Order of authority:
Memory < Redis < Database

---

## 7. Webhook Handling

- Webhooks treated as signals
- Deduplicated using event IDs
- State transitions validated before applying
- Late or duplicate events safely ignored

---

## 8. Failure Handling

- Timeouts lead to UNKNOWN state
- Late webhooks reconcile state
- First terminal success wins
- System remains correct under crashes

---

## 9. Summary

Concord is a **control plane for payments**.
Gateways execute payments.
Concord owns correctness.
