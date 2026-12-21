"""Signed webhooks, delivered at least once. Receivers should drop event ids they have already seen."""
import hashlib
import hmac
import json
import time

import httpx

from . import config
from .db import new_id, tx
from .jobs import Retry, backoff, enqueue
from .merchants import UnsafeWebhookUrl, check_webhook_url
from .observability import WEBHOOKS

client = httpx.Client(timeout=config.WEBHOOK_TIMEOUT, follow_redirects=False)


def sign(secret, timestamp, body):
    return hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()


def verify(secret, header, body, tolerance=300):
    """What a merchant runs on receipt. Rejects bad signatures and old (replayed) messages."""
    try:
        parts = dict(x.split("=", 1) for x in header.split(","))
        fresh = abs(time.time() - int(parts["t"])) <= tolerance
        return fresh and hmac.compare_digest(sign(secret, parts["t"], body), parts["v1"])
    except (KeyError, ValueError):
        return False


def queue_webhook(c, event_id, type_, payment):
    from .states import view
    body = json.dumps({"id": event_id, "type": type_, "data": view(payment)})
    delivery_id = new_id("whd")
    c.execute("INSERT INTO webhook_deliveries (id, event_id, merchant_id, body) VALUES (%s,%s,%s,%s)",
              (delivery_id, event_id, payment["merchant_id"], body))
    enqueue(c, "webhook", delivery_id)


def deliver(delivery_id):
    with tx() as c:
        d = c.execute("""UPDATE webhook_deliveries d SET attempts=attempts+1 FROM merchants m
                         WHERE d.id=%s AND d.status='pending' AND m.id=d.merchant_id
                         RETURNING d.*, m.webhook_url, m.webhook_secret""", (delivery_id,)).fetchone()
    if not d:
        return
    error = None
    if d["webhook_url"]:
        t = int(time.time())
        try:
            check_webhook_url(d["webhook_url"])  # again at send time: the host's DNS may have changed
            res = client.post(d["webhook_url"], content=d["body"], headers={
                "Content-Type": "application/json",
                "Webhook-Signature": f"t={t},v1={sign(d['webhook_secret'], t, d['body'])}"})
            if not res.is_success:
                error = f"HTTP {res.status_code}"
        except UnsafeWebhookUrl as e:
            error = f"unsafe URL: {e}"
        except httpx.HTTPError as e:
            error = type(e).__name__
    else:
        error = "merchant has no webhook URL"
    dead = bool(error) and d["attempts"] >= config.WEBHOOK_ATTEMPTS
    with tx() as c:
        c.execute("""UPDATE webhook_deliveries SET status=%s, last_error=%s,
                     delivered_at=CASE WHEN %s THEN now() END WHERE id=%s AND status='pending'""",
                  ("dead" if dead else "pending" if error else "delivered", error, not error, delivery_id))
    WEBHOOKS.labels("dead" if dead else "retry" if error else "delivered").inc()
    if error and not dead:
        raise Retry(f"webhook {delivery_id}: {error}", backoff(d["attempts"] - 1))
