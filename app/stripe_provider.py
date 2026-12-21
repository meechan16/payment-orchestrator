"""Stripe, in test mode only. Sorts Stripe's replies into the same four outcomes as every other provider.

A charge is one PaymentIntent created and confirmed in a single call, with our attempt id as Stripe's
Idempotency-Key. Stripe keeps a key for 24 hours and replays the first answer to any resend, which is exactly the
"ask the same provider again with the same key" rule the processor relies on after a timeout.
"""
import httpx

from . import config

# Stripe's own test tokens, so the demo's card tokens work against Stripe as well as against the mocks.
TEST_TOKENS = {"pm_card": "pm_card_visa", "pm_declined": "pm_card_chargeDeclined"}
API_VERSION = "2026-12-16.endive"

client = httpx.Client(base_url=config.STRIPE_API_BASE, timeout=config.PROVIDER_TIMEOUT,
                      auth=(config.STRIPE_SECRET_KEY, ""), headers={"Stripe-Version": API_VERSION})


def _post(path, key, form):
    """Returns (outcome, http_response_or_None, error). Transport problems are sorted here."""
    try:
        return None, client.post(path, data=form, headers={"Idempotency-Key": key}), None
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
        return "failed", None, f"unreachable: {type(e).__name__}"  # never reached Stripe, so no money moved
    except httpx.TransportError as e:
        return "unknown", None, type(e).__name__  # it may have reached Stripe


def _classify_error(res):
    """An HTTP error from Stripe. Only answers that prove nothing happened may count as failed."""
    try:
        err = res.json()["error"]
    except (ValueError, KeyError, TypeError):
        err = {}
    code = err.get("decline_code") or err.get("code") or f"HTTP {res.status_code}"
    if res.status_code == 402:
        return "declined", code
    if res.status_code in (400, 401, 403, 404) and err.get("type") != "idempotency_error":
        return "failed", f"rejected: {code}"  # Stripe refused the request before doing anything
    return "unknown", code  # 409 key in use, 429, 5xx, or anything new: ask again with the same key


def charge(key, amount, currency, payment_method):
    from .providers import Result
    outcome, res, error = _post("/v1/payment_intents", key, {
        "amount": amount,
        "currency": currency.lower(),
        "payment_method": TEST_TOKENS.get(payment_method, payment_method),
        "confirm": "true",
        "automatic_payment_methods[enabled]": "true",
        "automatic_payment_methods[allow_redirects]": "never",  # no customer is here to follow a redirect
        "error_on_requires_action": "true",                      # ...or to complete 3-D Secure
        "metadata[attempt]": key,
    })
    if res is None:
        return Result(outcome or "unknown", error=error)
    if not res.is_success:
        outcome, error = _classify_error(res)
        return Result(outcome, error=error)
    pi = res.json()
    if pi.get("status") == "succeeded":
        return Result("succeeded", ref=pi["id"])
    # "processing" and anything else: money may still move. Keep it open; after enough unanswered sends the
    # payment goes to requires_review, where a person can check it in the Stripe dashboard.
    return Result("unknown", ref=pi.get("id"), error=f"payment_intent {pi.get('status')}")


def refund(key, charge_ref, amount):
    from .providers import Result
    outcome, res, error = _post("/v1/refunds", key, {"payment_intent": charge_ref, "amount": amount})
    if res is None:
        return Result(outcome or "unknown", error=error)
    if not res.is_success:
        outcome, error = _classify_error(res)
        # A refund Stripe refused moved no money; record it as failed rather than retrying it forever.
        return Result("declined" if outcome in ("declined", "failed") else outcome, error=error)
    r = res.json()
    if r.get("status") == "succeeded":
        return Result("succeeded", ref=r["id"])
    if r.get("status") in ("failed", "canceled"):
        return Result("declined", ref=r["id"], error=r.get("failure_reason") or r["status"])
    return Result("unknown", ref=r.get("id"), error=f"refund {r.get('status')}")
