"""Moves money. Each handler is: short transaction, network call, short transaction.

No database lock is held during a network call, and a crash at any line is safe to resume.
"""
from datetime import UTC, datetime, timedelta

from . import cache, config, providers
from .db import new_id, tx
from .jobs import Retry, backoff
from .observability import bind
from .states import lock, record, transition, view


def _post_ledger(c, txn, debit, credit, amount, currency):
    c.execute("INSERT INTO ledger_entries (txn, account, amount, currency) VALUES (%s,%s,%s,%s),(%s,%s,%s,%s)",
              (txn, debit, amount, currency, txn, credit, -amount, currency))


# ---- charges -------------------------------------------------------------------------------------

def _begin(payment_id):
    """Decide what to send next and write it down before sending it. Returns (payment, attempt)."""
    with tx() as c:
        p = lock(c, payment_id)
        if p["status"] not in ("created", "processing", "requires_review"):
            return p, None
        # An open attempt may already have taken money. Ask the same provider again with the same key:
        # it either replays its answer or processes the charge for the first time. Never fail over here.
        a = c.execute("""UPDATE attempts SET sends=sends+1, updated_at=now()
                         WHERE payment_id=%s AND status IN ('pending','unknown') RETURNING *""",
                      (payment_id,)).fetchone()
        if a:
            return p, a
        if datetime.now(UTC) - p["created_at"] > timedelta(seconds=config.PAYMENT_TTL):
            return transition(c, p, "failed", failure_code="expired"), None
        failures = {r["provider"]: r["n"] for r in c.execute(
            "SELECT provider, count(*) n FROM attempts WHERE payment_id=%s GROUP BY 1", (payment_id,))}
        provider = providers.choose(failures)
        if not provider:
            raise Retry("every provider's circuit breaker is open", config.BREAKER_OPEN / 2)
        a = c.execute("INSERT INTO attempts (id, payment_id, seq, provider) VALUES (%s,%s,%s,%s) RETURNING *",
                      (new_id("att"), payment_id, sum(failures.values()) + 1, provider)).fetchone()
        record(c, payment_id, "attempt.started", attempt=a["id"], provider=provider)
        if p["status"] == "created":
            p = transition(c, p, "processing")
        return p, a


def _apply(payment_id, attempt, res):
    """Save a provider's answer. Returns (payment, retry delay or None)."""
    outcome = res.outcome
    if outcome == "failed" and attempt["sends"] > 1:
        outcome = "unknown"  # "not processed" describes this send; an earlier one may still have gone through
    with tx() as c:
        p = lock(c, payment_id)
        a = c.execute("SELECT * FROM attempts WHERE id=%s", (attempt["id"],)).fetchone()
        if a["status"] not in ("pending", "unknown"):
            return p, None  # another worker got here first
        c.execute("UPDATE attempts SET status=%s, provider_ref=%s, error=%s, updated_at=now() WHERE id=%s",
                  (outcome, res.ref, res.error, a["id"]))
        record(c, payment_id, f"attempt.{outcome}", attempt=a["id"], provider=a["provider"],
               send=attempt["sends"], error=res.error)
        if outcome == "succeeded":
            _post_ledger(c, a["id"], f"provider:{a['provider']}", f"merchant:{p['merchant_id']}",
                         p["amount"], p["currency"])
            return transition(c, p, "succeeded", provider=a["provider"]), None
        if outcome == "declined":
            return transition(c, p, "failed", failure_code=res.error, provider=a["provider"]), None
        if outcome == "failed":
            if a["seq"] >= config.MAX_ATTEMPTS:
                return transition(c, p, "failed", failure_code="provider_unavailable"), None
            return p, backoff(a["seq"] - 1)
        if attempt["sends"] >= config.REVIEW_AFTER and p["status"] == "processing":
            p = transition(c, p, "requires_review")  # tell a human, and keep asking
        return p, backoff(attempt["sends"] - 1)


def process_payment(payment_id):
    bind(payment_id=payment_id)
    p, attempt = _begin(payment_id)
    delay = None
    if attempt:
        res = providers.charge(attempt["provider"], attempt["id"], p["amount"], p["currency"], p["payment_method"])
        p, delay = _apply(payment_id, attempt, res)
    cache.put_payment(view(p))
    if delay is not None:
        raise Retry(f"attempt {attempt['id']}: {res.error}", delay)


# ---- refunds -------------------------------------------------------------------------------------

def process_refund(refund_id):
    """A refund always goes to the provider that took the money, with one key for its whole life."""
    with tx() as c:
        r = c.execute("UPDATE refunds SET sends=sends+1 WHERE id=%s AND status='pending' RETURNING *",
                      (refund_id,)).fetchone()
        if not r:
            return
        bind(payment_id=r["payment_id"])
        a = c.execute("SELECT * FROM attempts WHERE payment_id=%s AND status='succeeded'",
                      (r["payment_id"],)).fetchone()
    res = providers.refund(a["provider"], r["id"], a["provider_ref"], r["amount"])
    if res.outcome in ("failed", "unknown"):
        raise Retry(f"refund {refund_id}: {res.error}", backoff(r["sends"] - 1))
    with tx() as c:
        p = lock(c, r["payment_id"])
        if not c.execute("UPDATE refunds SET status=%s, provider_ref=%s, error=%s WHERE id=%s AND status='pending'",
                         ("succeeded" if res.outcome == "succeeded" else "failed", res.ref, res.error,
                          refund_id)).rowcount:
            return
        if res.outcome == "succeeded":
            _post_ledger(c, r["id"], f"merchant:{p['merchant_id']}", f"provider:{a['provider']}",
                         r["amount"], p["currency"])
            total = p["refunded_amount"] + r["amount"]
            p = transition(c, p, "refunded" if total == p["amount"] else "partially_refunded", refunded_amount=total)
        else:
            record(c, p["id"], "refund.failed", refund=refund_id, error=res.error)
    cache.put_payment(view(p))


# ---- settling by hand ----------------------------------------------------------------------------

class CannotResolve(Exception):
    pass


def resolve_by_hand(payment_id, outcome, note, provider_ref=None):
    """A person checked the provider's own dashboard and says what happened to a payment stuck in review.

    The open attempt is closed with that answer, so workers stop asking the provider, and the ledger and webhooks
    follow exactly as if the provider had answered. The note and the operator's answer stay in the event trail.
    """
    assert outcome in ("succeeded", "failed")
    with tx() as c:
        p = lock(c, payment_id)
        if not p:
            raise CannotResolve("No such payment")
        if p["status"] != "requires_review":
            raise CannotResolve(f"Only payments in requires_review can be settled by hand, not {p['status']}")
        a = c.execute("SELECT * FROM attempts WHERE payment_id=%s AND status IN ('pending','unknown')",
                      (payment_id,)).fetchone()
        if not a:
            raise CannotResolve("No open attempt to settle")
        c.execute("""UPDATE attempts SET status=%s, provider_ref=coalesce(%s, provider_ref), error=%s, updated_at=now()
                     WHERE id=%s""", (outcome, provider_ref, f"settled by hand: {note}", a["id"]))
        record(c, payment_id, "attempt.resolved_by_hand", attempt=a["id"], provider=a["provider"], outcome=outcome,
               note=note, provider_ref=provider_ref)
        if outcome == "succeeded":
            _post_ledger(c, a["id"], f"provider:{a['provider']}", f"merchant:{p['merchant_id']}",
                         p["amount"], p["currency"])
            p = transition(c, p, "succeeded", provider=a["provider"])
        else:
            p = transition(c, p, "failed", failure_code="settled_by_hand", provider=a["provider"])
    cache.put_payment(view(p))
    return p
