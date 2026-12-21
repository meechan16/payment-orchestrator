"""The Stripe adapter: how each kind of Stripe reply is sorted, and that the requests are ones Stripe accepts."""
import os

import httpx
import pytest

from app import stripe_provider


def fake(status, body=None, exc=None):
    seen = []

    def handle(request):
        seen.append(request)
        if exc:
            raise exc
        return httpx.Response(status, json=body or {})
    stripe_provider.client = httpx.Client(base_url="https://api.stripe.test", transport=httpx.MockTransport(handle))
    return seen


@pytest.fixture(autouse=True)
def restore():
    original = stripe_provider.client
    yield
    stripe_provider.client = original


def charge():
    return stripe_provider.charge("att_1", 4990, "USD", "pm_card")


def test_charge_request():
    seen = fake(200, {"id": "pi_1", "status": "succeeded"})
    assert charge().outcome == "succeeded"
    req = seen[0]
    assert req.url.path == "/v1/payment_intents" and req.headers["Idempotency-Key"] == "att_1"
    form = dict(httpx.QueryParams(req.content.decode()))
    assert form["currency"] == "usd" and form["payment_method"] == "pm_card_visa" and form["confirm"] == "true"
    assert form["error_on_requires_action"] == "true"


@pytest.mark.parametrize(("status", "body", "outcome"), [
    (200, {"id": "pi_1", "status": "succeeded"}, "succeeded"),
    (200, {"id": "pi_1", "status": "processing"}, "unknown"),
    (402, {"error": {"type": "card_error", "code": "card_declined", "decline_code": "insufficient_funds"}}, "declined"),
    (400, {"error": {"type": "invalid_request_error", "code": "parameter_invalid_integer"}}, "failed"),
    (401, {"error": {"type": "invalid_request_error"}}, "failed"),
    (400, {"error": {"type": "idempotency_error"}}, "unknown"),
    (409, {"error": {"type": "idempotency_error"}}, "unknown"),
    (429, {"error": {"type": "invalid_request_error", "code": "rate_limit"}}, "unknown"),
    (500, {"error": {"type": "api_error"}}, "unknown"),
    (503, {}, "unknown"),
])
def test_charge_outcomes(status, body, outcome):
    fake(status, body)
    assert charge().outcome == outcome


def test_decline_code_is_kept():
    fake(402, {"error": {"type": "card_error", "code": "card_declined", "decline_code": "insufficient_funds"}})
    assert charge().error == "insufficient_funds"


def test_timeout_is_unknown_but_refused_connection_is_failed():
    fake(0, exc=httpx.ReadTimeout("slow"))
    assert charge().outcome == "unknown"  # Stripe may have charged; never fail over
    fake(0, exc=httpx.ConnectError("refused"))
    assert charge().outcome == "failed"   # never reached Stripe


@pytest.mark.parametrize(("status", "body", "outcome"), [
    (200, {"id": "re_1", "status": "succeeded"}, "succeeded"),
    (200, {"id": "re_1", "status": "pending"}, "unknown"),
    (200, {"id": "re_1", "status": "failed", "failure_reason": "expired_or_canceled_card"}, "declined"),
    (400, {"error": {"type": "invalid_request_error", "code": "charge_already_refunded"}}, "declined"),
    (500, {}, "unknown"),
])
def test_refund_outcomes(status, body, outcome):
    fake(status, body)
    assert stripe_provider.refund("ref_1", "pi_1", 100).outcome == outcome


@pytest.mark.skipif(not os.getenv("STRIPE_MOCK_URL"), reason="needs stripe-mock (CI runs it)")
def test_requests_are_accepted_by_stripe_mock():
    """stripe-mock validates parameters against Stripe's OpenAPI spec; its replies are fixed fixtures."""
    stripe_provider.client = httpx.Client(base_url=os.environ["STRIPE_MOCK_URL"], auth=("sk_test_123", ""))
    assert "rejected" not in (charge().error or "")  # a parameter Stripe doesn't know would be a 400
    assert "rejected" not in (stripe_provider.refund("ref_1", "pi_123", 100).error or "")


@pytest.mark.skipif(not os.getenv("STRIPE_TEST_SECRET_KEY"), reason="needs a Stripe test-mode key")
def test_real_stripe_test_mode():
    stripe_provider.client = httpx.Client(base_url="https://api.stripe.com", timeout=20,
                                          auth=(os.environ["STRIPE_TEST_SECRET_KEY"], ""),
                                          headers={"Stripe-Version": stripe_provider.API_VERSION})
    key = f"att_test_{os.urandom(6).hex()}"
    first = stripe_provider.charge(key, 4990, "USD", "pm_card")
    assert first.outcome == "succeeded"
    assert stripe_provider.charge(key, 4990, "USD", "pm_card").ref == first.ref  # replayed, not charged twice
    assert stripe_provider.charge(key + "d", 4990, "USD", "pm_declined").outcome == "declined"
    assert stripe_provider.refund(f"ref_{key}", first.ref, 1000).outcome == "succeeded"
