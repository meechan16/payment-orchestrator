"""The payment state machine. Every status change goes through transition()."""
from psycopg.types.json import Json

from .db import new_id
from .jobs import enqueue
from .observability import TRANSITIONS

ALLOWED = {
    "created":            {"processing", "canceled", "failed"},
    "processing":         {"succeeded", "failed", "requires_review"},
    "requires_review":    {"succeeded", "failed"},
    "succeeded":          {"partially_refunded", "refunded"},
    "partially_refunded": {"partially_refunded", "refunded"},
    "failed": set(), "canceled": set(), "refunded": set(),
}
NOTIFY = {"succeeded", "failed", "canceled", "requires_review", "partially_refunded", "refunded"}
FIELDS = {"provider", "failure_code", "refunded_amount"}


class IllegalTransition(Exception):
    pass


def view(p):
    """The public shape of a payment."""
    keys = ("id", "amount", "currency", "payment_method", "description", "status", "provider",
            "failure_code", "refunded_amount", "version")
    return {**{k: p[k] for k in keys}, "merchant_id": p["merchant_id"], "created_at": p["created_at"].isoformat(),
            "updated_at": p["updated_at"].isoformat()}


def lock(c, payment_id):
    return c.execute("SELECT * FROM payments WHERE id=%s FOR UPDATE", (payment_id,)).fetchone()


def record(c, payment_id, type_, **data):
    event_id = new_id("evt")
    c.execute("INSERT INTO events (id, payment_id, type, data) VALUES (%s,%s,%s,%s)",
              (event_id, payment_id, type_, Json(data)))
    return event_id


def transition(c, payment, to, **changes):
    """Move a payment the caller has locked, and queue its webhook in the same transaction."""
    from .webhooks import queue_webhook
    if to not in ALLOWED[payment["status"]]:
        raise IllegalTransition(f"{payment['status']} -> {to}")
    assert changes.keys() <= FIELDS
    sets = "".join(f", {k}=%({k})s" for k in changes)
    row = c.execute(f"UPDATE payments SET status=%(to)s, version=version+1, updated_at=now(){sets} "
                    "WHERE id=%(id)s RETURNING *", {**changes, "to": to, "id": payment["id"]}).fetchone()
    TRANSITIONS.labels(to).inc()  # counted when written; a rare rollback overcounts by one
    event_id = record(c, payment["id"], f"payment.{to}", from_status=payment["status"], **changes)
    if to in NOTIFY:
        queue_webhook(c, event_id, f"payment.{to}", row)
    return row


__all__ = ["ALLOWED", "IllegalTransition", "enqueue", "lock", "record", "transition", "view"]
