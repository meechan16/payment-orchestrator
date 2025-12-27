# Concord Orchestrator — Glossary

## Payment Intent
A logical representation of a payment request initiated by a merchant. It defines the amount, currency, and desired outcome but does not guarantee payment completion.

## Authorization
The process by which a payment method is validated and funds are reserved but not yet transferred.

## Capture
The action of finalizing a previously authorized payment, resulting in the transfer of funds.

## Payment Attempt
A single attempt to process a payment intent through a specific gateway.

## Gateway
An external payment service provider (e.g., Stripe, Razorpay) responsible for executing the actual payment.

## Idempotency Key
A unique key provided by the client to ensure that multiple identical requests result in a single, consistent outcome.

## Webhook
An asynchronous callback sent by a gateway to notify Concord of payment state changes.

## Settlement
The process by which captured funds are transferred from the gateway to the merchant’s account.

## Refund
The reversal of a previously captured payment, either partially or fully.

## State Machine
A model where payments transition through predefined states, ensuring correctness and predictability.
